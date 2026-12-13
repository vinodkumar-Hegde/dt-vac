"""Encrypted files on local disk. Layout (everything except audit.jsonl sealed):

    <root>/store.json                  schema and key fingerprint, no private data
    <root>/audit.jsonl                 redacted action log, ids and codes only
    <root>/faculty/<id>/record.enc     profile record with all versions
    <root>/faculty/<id>/v<N>/<name>    reference audio and synthesized output
    <root>/jobs/<job_id>.enc           synthesis jobs

The root must be outside any Git checkout. Faculty ids are opaque identifiers,
never personal names, because they appear as directory names and in the log.
"""
import contextlib
import json
import os
import re
import shutil
import tempfile

from . import crypto
from .errors import INVALID_INPUT, STORE_ERROR, VoiceError

SCHEMA = "dtvox.voice-store/1"
ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{2,63}$")
NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")


def check_id(value, what="faculty id"):
    if not isinstance(value, str) or not ID_PATTERN.match(value):
        raise VoiceError(INVALID_INPUT, "Invalid %s. Use 3 to 64 letters, digits, - or _." % what)
    return value


def _inside_git_checkout(path):
    path = os.path.realpath(path)
    while True:
        if os.path.exists(os.path.join(path, ".git")):
            return True
        parent = os.path.dirname(path)
        if parent == path:
            return False
        path = parent


def default_paths(environ=os.environ):
    """Store and key locations. The key is deliberately not under the store."""
    home = os.path.expanduser("~")
    return (environ.get("DTVOX_VOICE_STORE") or os.path.join(home, ".dtvox", "voice-store"),
            environ.get("DTVOX_VOICE_KEY_FILE") or os.path.join(home, ".dtvox-keys", "voice-store.key"))


class Store:
    def __init__(self, root, key):
        self.root = os.path.realpath(os.fspath(root))
        self._key = key

    # -- lifecycle ---------------------------------------------------------
    @classmethod
    def initialise(cls, root, key_file):
        root, key_file = os.path.realpath(root), os.path.realpath(key_file)
        if _inside_git_checkout(root) or _inside_git_checkout(os.path.dirname(key_file)):
            raise VoiceError(STORE_ERROR, "The store and key must be outside any Git checkout.")
        if os.path.commonpath([root, key_file]) == root:
            raise VoiceError(STORE_ERROR, "Keep the key file outside the store directory.")
        if os.path.exists(os.path.join(root, "store.json")):
            raise VoiceError(STORE_ERROR, "Store already initialised.")
        crypto.create_key_file(key_file)
        key = crypto.load_key(key_file)
        os.makedirs(root, mode=0o700, exist_ok=True)
        os.chmod(root, 0o700)
        store = cls(root, key)
        store._write_plain("store.json", json.dumps(
            {"schema": SCHEMA, "key_id": crypto.key_id(key)}, indent=2).encode())
        return store

    @classmethod
    def open(cls, root, key_file):
        root = os.path.realpath(root)
        try:
            with open(os.path.join(root, "store.json"), "rb") as handle:
                meta = json.load(handle)
        except FileNotFoundError:
            raise VoiceError(STORE_ERROR, "Voice store not found. Run init first.") from None
        key = crypto.load_key(key_file)
        if meta.get("schema") != SCHEMA:
            raise VoiceError(STORE_ERROR, "Unsupported store schema.")
        if meta.get("key_id") != crypto.key_id(key):
            raise VoiceError(STORE_ERROR, "This key does not belong to this store.")
        return cls(root, key)

    @contextlib.contextmanager
    def lock(self):
        """Serialise writers across processes."""
        import fcntl
        with open(os.path.join(self.root, ".lock"), "a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)

    # -- low level ---------------------------------------------------------
    def _path(self, relative):
        path = os.path.realpath(os.path.join(self.root, relative))
        if os.path.commonpath([self.root, path]) != self.root:
            raise VoiceError(STORE_ERROR, "Path escapes the store.")
        return path

    def _write_plain(self, relative, data):
        path = self._path(relative)
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(dir=os.path.dirname(path))
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(temporary, 0o600)
            os.replace(temporary, path)
        except BaseException:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(temporary)
            raise

    def write(self, relative, data):
        self._write_plain(relative, crypto.seal(self._key, data, relative))

    def read(self, relative):
        try:
            with open(self._path(relative), "rb") as handle:
                blob = handle.read()
        except FileNotFoundError:
            return None
        return crypto.unseal(self._key, blob, relative)

    def exists(self, relative):
        return os.path.exists(self._path(relative))

    def remove_tree(self, relative):
        shutil.rmtree(self._path(relative), ignore_errors=True)

    def write_json(self, relative, value):
        self.write(relative, json.dumps(value, ensure_ascii=False).encode())

    def read_json(self, relative):
        data = self.read(relative)
        return None if data is None else json.loads(data)

    # -- named locations ---------------------------------------------------
    @staticmethod
    def record_path(faculty_id):
        return "faculty/%s/record.enc" % check_id(faculty_id)

    @staticmethod
    def version_dir(faculty_id, version):
        return "faculty/%s/v%d" % (check_id(faculty_id), int(version))

    @classmethod
    def blob_path(cls, faculty_id, version, name):
        if not NAME_PATTERN.match(name):
            raise VoiceError(INVALID_INPUT, "Invalid file name.")
        return "%s/%s" % (cls.version_dir(faculty_id, version), name)

    @staticmethod
    def job_path(job_id):
        return "jobs/%s.enc" % check_id(job_id, "job id")

    def faculty_ids(self):
        directory = self._path("faculty")
        if not os.path.isdir(directory):
            return []
        return sorted(n for n in os.listdir(directory) if ID_PATTERN.match(n)
                      and os.path.exists(os.path.join(directory, n, "record.enc")))

    def job_ids(self):
        directory = self._path("jobs")
        if not os.path.isdir(directory):
            return []
        return sorted(n[:-4] for n in os.listdir(directory) if n.endswith(".enc"))

    @contextlib.contextmanager
    def decrypted(self, relative, suffix=""):
        """Yield a temporary plaintext copy for tools that need a file path."""
        data = self.read(relative)
        if data is None:
            raise VoiceError(STORE_ERROR, "Stored file is missing.")
        directory = tempfile.mkdtemp(prefix="dtvox-")
        try:
            path = os.path.join(directory, "data" + suffix)
            with open(path, "wb") as handle:
                handle.write(data)
            yield path
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    # -- audit -------------------------------------------------------------
    def audit(self, entry):
        """Append one redacted line. Callers pass ids and codes, never names,
        transcripts or text."""
        path = self._path("audit.jsonl")
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, sort_keys=True) + "\n")
        os.chmod(path, 0o600)

    def audit_entries(self):
        try:
            with open(self._path("audit.jsonl"), encoding="utf-8") as handle:
                return [json.loads(line) for line in handle if line.strip()]
        except FileNotFoundError:
            return []
