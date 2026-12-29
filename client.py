"""TinyASR file client. HTTP to an explicit IPv4 address, no system proxy."""
from contextlib import contextmanager
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import stat
import time

LIMIT = 25 * 1024 * 1024
MAX_REPLY = 1024 * 1024
PRIVATE = tuple(
    ipaddress.IPv4Network(cidr)
    for cidr in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
)


def local_address(host):
    if not isinstance(host, str):
        raise ValueError("Set the TinyASR host IPv4 address")
    ip = ipaddress.IPv4Address(host)
    if host != "127.0.0.1" and not any(ip in net for net in PRIVATE):
        raise ValueError("TinyASR requires a private IPv4 address or localhost")
    return str(ip)


def transcript(body):
    if len(body) > MAX_REPLY:
        raise ValueError("Oversize response")
    obj = json.loads(body)
    if not isinstance(obj, dict) or not isinstance(obj.get("text"), str):
        raise ValueError("Malformed response")
    return obj["text"].strip()


def retry_delay(status, after, attempt):
    if status != 429 or attempt >= 10:
        return None
    if after is None:
        return 3
    if after.isdecimal() and len(after) <= 2 and int(after) <= 5:
        return max(1, int(after))
    return None


@contextmanager
def _parent_fd(path):
    # O_NOFOLLOW only protects the last component of each open.
    flags = getattr(os, "O_PATH", os.O_RDONLY) | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(path.anchor, flags)
    try:
        for part in path.parts[1:-1]:
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def _verify_identity(path, opened):
    # Re-walk from the root, not from a possibly renamed parent.
    with _parent_fd(path) as parent:
        named = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
    if not os.path.samestat(opened, named):
        raise PermissionError("Audio path changed")


def _read_audio(path, check_read):
    path = Path(path).resolve(strict=True)
    with _parent_fd(path) as parent:
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        fd = os.open(path.name, flags, dir_fd=parent)
    try:
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode):
            raise PermissionError("Not a regular file")
        _verify_identity(path, opened)
        if check_read(path) is not None:
            raise PermissionError("Audio read denied")
        _verify_identity(path, opened)
        with os.fdopen(fd, "rb", closefd=False) as stream:
            return stream.read(LIMIT + 1)
    finally:
        os.close(fd)


def transcribe(host, path, language=None, *, check_read=lambda _: None):
    host = local_address(host)
    boundary = secrets.token_hex(24)
    hint = ""
    if language not in (None, ""):
        if (
            not isinstance(language, str) or len(language) > 63
            or not re.fullmatch(r"[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*", language)
        ):
            raise ValueError("Invalid language hint")
        lang = language.partition("-")[0].lower()
        hint = f'--{boundary}\r\nContent-Disposition: form-data; name="language"\r\n\r\n{lang}\r\n'
    audio = _read_audio(path, check_read)
    if not 0 < len(audio) <= LIMIT:
        raise ValueError("Invalid audio size")
    form = (
        f'{hint}--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="audio"\r\n'
        "Content-Type: application/octet-stream\r\n\r\n"
    ).encode()
    body = form + audio + f"\r\n--{boundary}--\r\n".encode()
    deadline = time.monotonic() + 165
    for attempt in range(11):
        budget = deadline - time.monotonic()
        if budget < 1:
            break
        conn = http.client.HTTPConnection(host, 8090, timeout=min(budget, 5))
        try:
            conn.connect()
            conn.sock.settimeout(min(budget, 120))
            # Send the headers first so an early 429 is readable even for large files.
            conn.putrequest("POST", "/v1/audio/transcriptions")
            conn.putheader("Content-Type", "multipart/form-data; boundary=" + boundary)
            conn.putheader("Content-Length", str(len(body)))
            conn.endheaders()
            upload_error = None
            try:
                conn.send(body)
            except BrokenPipeError as exc:
                upload_error = exc  # Still check for an early 429.
            with conn.getresponse() as response:
                if response.status == 200:
                    if upload_error is not None:
                        raise upload_error
                    # A bounded read can return short and decrements response.length.
                    expected = response.length
                    data = response.read(MAX_REPLY + 1)
                    if expected is not None and len(data) != expected:
                        raise ValueError("Incomplete response")
                    return transcript(data)
                delay = retry_delay(response.status, response.getheader("Retry-After"), attempt)
                if delay is None:
                    raise ValueError(f"HTTP {response.status}")
        finally:
            conn.close()
        if time.monotonic() + delay >= deadline:
            break
        time.sleep(delay)
    raise TimeoutError("TinyASR busy")
