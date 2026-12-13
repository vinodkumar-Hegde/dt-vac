"""Service settings, read from the environment once at start."""
import os
from dataclasses import dataclass, field

from ..voice.store import default_paths


@dataclass
class Settings:
    store: str
    key_file: str
    tokens_file: str
    adapter: str = "zonos3-mini"
    verifier: str = ""
    max_upload_bytes: int = 4 * 1024 ** 3
    max_text_chars: int = 2000
    adapter_idle_seconds: int = 300
    start_worker: bool = True
    extra: dict = field(default_factory=dict)

    @classmethod
    def from_env(cls, environ=os.environ):
        store, key_file = default_paths(environ)
        home = os.path.expanduser("~")
        return cls(
            store=store, key_file=key_file,
            tokens_file=environ.get("DTVOX_API_TOKENS_FILE")
            or os.path.join(home, ".dtvox-keys", "api-tokens.json"),
            adapter=environ.get("DTVOX_VOICE_ADAPTER") or "zonos3-mini",
            verifier=environ.get("DTVOX_SPEAKER_VERIFIER") or "",
            max_upload_bytes=int(environ.get("DTVOX_MAX_UPLOAD_BYTES") or 4 * 1024 ** 3),
            max_text_chars=int(environ.get("DTVOX_MAX_TEXT_CHARS") or 2000),
            adapter_idle_seconds=int(environ.get("DTVOX_ADAPTER_IDLE_SECONDS") or 300),
        )
