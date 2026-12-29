import os
import sys
import tempfile
import unittest
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import client  # noqa: E402


class ClientTests(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("TINYASR_SAMPLE"), "needs a speech sample")
    def test_real_speech(self):
        text = client.transcribe(
            "127.0.0.1", os.environ["TINYASR_SAMPLE"], os.environ.get("TINYASR_LANGUAGE")
        )
        self.assertTrue(text)
        if expected := os.environ.get("TINYASR_EXPECTED"):
            self.assertIn(expected.casefold(), text.casefold())

    def test_only_explicit_local_ipv4(self):
        for host in ("127.0.0.1", "192.168.42.7", "10.20.30.40", "172.20.9.4"):
            with self.subTest(host=host):
                self.assertEqual(client.local_address(host), host)
        for host in (
            None, 1, "", "192.0.2.1", "127.0.0.2", "0.0.0.0", "example.org",
            "172.15.255.1", "172.32.0.1", "192.169.0.1", "100.64.0.1",
            "192.168.42.7:8090", "http://10.0.0.1", "::1", "169.254.169.254",
        ):
            with self.subTest(host=host), self.assertRaises(ValueError):
                client.local_address(host)

    def test_malformed_hint_never_opens_file(self):
        for hint in ("qaa\r\n", "qaa-", "qaa--001", "qaa/001", "a" * 64, 42):
            with self.subTest(hint=hint), self.assertRaises(ValueError):
                client.transcribe("127.0.0.1", "no-such-recording", hint)

    def test_file_limits(self):
        with tempfile.TemporaryDirectory() as tmp:
            sample = Path(tmp) / "notes"
            for size in (0, client.LIMIT + 1):
                with sample.open("wb") as f:
                    f.truncate(size)
                with self.assertRaisesRegex(ValueError, "size"):
                    client.transcribe("127.0.0.1", sample)

    def test_bad_reply(self):
        for body in (b'{"text": 1}', b'{}', b'null', b'{"text":"x"} junk', b'x' * 1048577):
            with self.assertRaises(ValueError):
                client.transcript(body)
        self.assertEqual(client.transcript(b'{"text":""}'), "")

    def test_backpressure_and_error_policy(self):
        self.assertEqual(client.retry_delay(429, "3", 0), 3)
        self.assertEqual(client.retry_delay(429, None, 0), 3)
        self.assertIsNone(client.retry_delay(429, "3", 10))
        self.assertIsNone(client.retry_delay(429, "1000", 0))
        for status in (301, 400, 403, 413, 422, 500):
            self.assertIsNone(client.retry_delay(status, None, 0))

    @unittest.skipUnless(os.environ.get("TINYASR_SAMPLE"), "needs a running TinyASR")
    def test_silence(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test silence.wav"
            with wave.open(str(path), "wb") as writer:
                writer.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
                writer.writeframes(bytes(32000))
            text = client.transcribe("127.0.0.1", path, os.environ.get("TINYASR_LANGUAGE"))
            self.assertEqual(text, "")
