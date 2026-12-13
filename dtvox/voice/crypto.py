"""Authenticated encryption for the private voice store.

AES-256-GCM from the `cryptography` package. The key is a file kept apart from
the store, readable only by its owner. Each blob is bound to its role and
location through associated data, so a file copied between faculties or
versions fails to open.
"""
import base64
import hashlib
import os
import stat

from .errors import STORE_ERROR, VoiceError

MAGIC = b"DTVX1"
KEY_BYTES = 32


def _aesgcm(key):
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError:
        raise VoiceError(STORE_ERROR, "The 'cryptography' package is required. "
                         "See docs/LOCAL_SETUP.md.") from None
    return AESGCM(key)


def create_key_file(path):
    """Create a new random key. Never overwrites an existing key."""
    path = os.fspath(path)
    os.makedirs(os.path.dirname(path) or ".", mode=0o700, exist_ok=True)
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise VoiceError(STORE_ERROR, "Key file already exists. It was not replaced.") from None
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(base64.b64encode(os.urandom(KEY_BYTES)) + b"\n")
    return path


def load_key(path):
    path = os.fspath(path)
    try:
        mode = os.stat(path).st_mode
    except FileNotFoundError:
        raise VoiceError(STORE_ERROR, "Key file not found. Run init first.") from None
    if os.name == "posix" and mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise VoiceError(STORE_ERROR, "Key file must be readable by its owner only (chmod 600).")
    with open(path, "rb") as handle:
        try:
            key = base64.b64decode(handle.read().strip(), validate=True)
        except ValueError:
            key = b""
    if len(key) != KEY_BYTES:
        raise VoiceError(STORE_ERROR, "Key file is not a valid store key.")
    return key


def key_id(key):
    """Short public fingerprint, safe to store beside the data."""
    return hashlib.sha256(b"dtvox-key-id" + key).hexdigest()[:16]


def seal(key, plaintext, context):
    nonce = os.urandom(12)
    return MAGIC + nonce + _aesgcm(key).encrypt(nonce, plaintext, context.encode())


def unseal(key, blob, context):
    if blob[:len(MAGIC)] != MAGIC:
        raise VoiceError(STORE_ERROR, "Not an encrypted store file.")
    from cryptography.exceptions import InvalidTag
    try:
        return _aesgcm(key).decrypt(blob[5:17], blob[17:], context.encode())
    except InvalidTag:
        raise VoiceError(STORE_ERROR, "Store file failed authentication: wrong key, "
                         "moved file or tampering.") from None
