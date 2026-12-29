import http.client
import importlib.util
import io
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import client  # noqa: E402


HOST = "127.0.0.1"
BODY = b'{"text":"ok"}'


def provider(check_read):
    # Load the real provider with just the SDK registration surface stubbed.
    source = Path(client.__file__).with_name("__init__.py")
    spec = importlib.util.spec_from_file_location("_tinyasr_test", source)
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {
        spec.name: module,
        spec.name + ".client": client,
        "hermes_sdk": SimpleNamespace(Plugin=Mock),
        "hermes_sdk.providers": SimpleNamespace(TranscriptionProvider=object),
    }):
        spec.loader.exec_module(module)
    policy = SimpleNamespace(check_read=check_read)
    return module.TinyASR(SimpleNamespace(settings={"host": HOST}, policy=policy))


def reply(status=200, headers=b"", body=BODY):
    # Exercise HTTPResponse's actual framing and bounded read, without a socket.
    wire = f"HTTP/1.1 {status} Test\r\n".encode() + headers + b"\r\n" + body
    sock = Mock()
    sock.makefile.return_value = io.BytesIO(wire)
    response = http.client.HTTPResponse(sock)
    response.begin()
    return response


class FailureTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "inbox" / "audio"
        self.path.parent.mkdir()
        self.path.write_bytes(b"sample audio")
        connection = patch.object(http.client, "HTTPConnection")
        self.connect = connection.start()
        self.addCleanup(connection.stop)
        self.conn = self.connect.return_value

    def test_server_decides_which_codes_it_supports(self):
        self.conn.getresponse.return_value = reply()
        result = provider(lambda _: None).transcribe(self.path, language="QAA-001")
        self.assertTrue(result["success"])
        self.assertIn(b'name="language"\r\n\r\nqaa\r\n', self.conn.send.call_args.args[0])

    def test_missing_hint_uses_server_default(self):
        self.conn.getresponse.side_effect = reply
        for hint in (None, ""):
            with self.subTest(hint=hint):
                result = provider(lambda _: None).transcribe(self.path, language=hint)
                self.assertTrue(result["success"])
                form = self.conn.send.call_args.args[0]
                self.assertNotIn(b'name="language"', form)
                self.assertIn(b'name="file"', form)

    def test_policy_denial_prevents_upload(self):
        deny = Mock(return_value=False)  # Only None means allowed.
        result = provider(deny).transcribe(self.path)
        deny.assert_called_once_with(self.path.resolve())
        self.assertFalse(result["success"])
        self.connect.assert_not_called()

    def test_policy_allows_resolved_file(self):
        alias = self.path.with_name("alias")
        alias.symlink_to(self.path)
        allow = Mock(return_value=None)
        self.conn.getresponse.return_value = reply()
        result = provider(allow).transcribe(alias)
        allow.assert_called_once_with(self.path.resolve())
        self.assertTrue(result["success"])
        self.assertIn(b"sample audio", self.conn.send.call_args.args[0])

    def test_policy_file_replacement_fails_closed(self):
        def swap(path):
            other = path.with_name("other")
            other.write_bytes(b"replacement")
            other.replace(path)

        self.conn.getresponse.side_effect = reply
        result = provider(swap).transcribe(self.path)
        self.assertEqual(self.path.read_bytes(), b"replacement")
        self.assertFalse(result["success"])
        self.connect.assert_not_called()

    def test_policy_symlink_swap_fails_even_for_same_inode(self):
        def swap(path):
            target = entry.rename(entry.with_name("moved"))
            entry.symlink_to(target, target_is_directory=target.is_dir())

        self.conn.getresponse.side_effect = reply
        for entry in (self.path, self.path.parent):
            with self.subTest(entry=entry.name):
                result = provider(swap).transcribe(self.path)
                self.assertTrue(entry.is_symlink())
                entry.unlink()
                entry.with_name("moved").rename(entry)
                self.assertFalse(result["success"])
                self.connect.assert_not_called()

    def test_broken_pipe_cannot_succeed_on_200(self):
        self.conn.send.side_effect = BrokenPipeError
        self.conn.getresponse.return_value = reply()
        with self.assertRaises(BrokenPipeError):
            client.transcribe(HOST, self.path)
        self.connect.assert_called_once()
        self.conn.close.assert_called_once()

    def test_broken_pipe_with_429_retries_upload(self):
        self.conn.send.side_effect = [BrokenPipeError, None]
        self.conn.getresponse.side_effect = [reply(429, b"Retry-After: 2\r\n", b""), reply()]
        with patch.object(client.time, "sleep") as sleep:
            self.assertEqual(client.transcribe(HOST, self.path), "ok")
        sleep.assert_called_once_with(2)
        self.assertEqual(self.connect.call_count, 2)
        first, second = self.conn.send.call_args_list
        self.assertEqual(first, second)

    def test_short_200_rejects_even_valid_json(self):
        length = len(BODY) + 1
        self.conn.getresponse.return_value = reply(headers=f"Content-Length: {length}\r\n".encode())
        with self.assertRaises((ValueError, http.client.IncompleteRead)):
            client.transcribe(HOST, self.path)
        self.connect.assert_called_once()

    def test_complete_200_with_and_without_length(self):
        for headers in (b"", f"Content-Length: {len(BODY)}\r\n".encode()):
            with self.subTest(headers=headers):
                self.conn.getresponse.return_value = reply(headers=headers)
                self.assertEqual(client.transcribe(HOST, self.path, "qaa"), "ok")
