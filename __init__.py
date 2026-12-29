"""Hermes speech input provider; one configuration per active profile."""
from hermes_sdk import Plugin
from hermes_sdk.providers import TranscriptionProvider

from .client import local_address, transcribe


class TinyASR(TranscriptionProvider):
    name = "tinyasr"
    display_name = "TinyASR (LAN)"

    def __init__(self, services):
        self.services = services

    def _address(self):
        return local_address(self.services.settings.get("host"))

    def is_available(self):
        try:
            self._address()
            return True
        except Exception:
            return False

    def transcribe(self, file_path, *, model=None, language=None, **extra):
        result = {"provider": self.name, "success": False, "transcript": ""}
        try:
            text = transcribe(
                self._address(), file_path, language,
                check_read=self.services.policy.check_read,
            )
            return dict(result, success=True, transcript=text)
        except PermissionError:
            return dict(result, error="TinyASR: audio is not readable")
        except Exception as exc:
            # Never include paths, raw provider responses or user text in the error.
            return dict(result, error=f"TinyASR: transcription failed ({type(exc).__name__})")


plugin = Plugin()
plugin.speech(TinyASR)
