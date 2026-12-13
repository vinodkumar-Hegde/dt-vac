"""Bearer tokens with roles and a faculty scope.

Tokens live in a JSON file outside Git, stored as SHA-256 hashes, so the file
alone cannot be used to call the API. The file is re-read when it changes, so
disabling a token takes effect without a restart.

Roles
    admin     register faculty, enroll, add clips, suspend, revoke, read audit
    reviewer  approve, suspend, reinstate, preview
    operator  upload lectures, synthesize, read jobs and audio
    faculty   see, preview and revoke their own profile only

Every token also names the faculty ids it may touch, or "*" for all.
"""
import datetime
import hashlib
import hmac
import json
import os
import secrets
import stat
import threading

ROLES = ("admin", "reviewer", "operator", "faculty")
SCHEMA = "dtvox.api-tokens/1"


class AuthError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status, self.code = status, code


class Principal:
    def __init__(self, entry):
        self.subject = entry["subject"]
        self.roles = frozenset(entry["roles"])
        self.faculty = frozenset(entry["faculty"])
        self.token_id = entry["id"]

    def require_role(self, *roles):
        if not self.roles.intersection(roles):
            raise AuthError(403, "forbidden_role", "This token's role does not allow this action.")

    def can_access(self, faculty_id):
        return "*" in self.faculty or faculty_id in self.faculty

    def require_faculty(self, faculty_id):
        if not self.can_access(faculty_id):
            # Same answer for unknown and out-of-scope ids, so ids cannot be probed.
            raise AuthError(403, "forbidden_faculty", "This token cannot act on this faculty id.")


def _digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


class TokenStore:
    def __init__(self, path):
        self.path = os.fspath(path)
        self._lock = threading.Lock()
        self._mtime = None
        self._entries = {}

    def _load(self):
        try:
            info = os.stat(self.path)
        except FileNotFoundError:
            self._entries, self._mtime = {}, None
            return
        if os.name == "posix" and info.st_mode & (stat.S_IRWXG | stat.S_IRWXO):
            raise AuthError(500, "token_store_unsafe",
                            "The token file must be readable by its owner only.")
        if info.st_mtime_ns != self._mtime:
            with open(self.path, encoding="utf-8") as handle:
                data = json.load(handle)
            self._entries = {t["sha256"]: t for t in data.get("tokens", [])
                             if not t.get("disabled")}
            self._mtime = info.st_mtime_ns

    def authenticate(self, header):
        if not header or not header.lower().startswith("bearer "):
            raise AuthError(401, "unauthenticated", "A bearer token is required.")
        digest = _digest(header[7:].strip())
        with self._lock:
            self._load()
            for known, entry in self._entries.items():
                if hmac.compare_digest(known, digest):
                    return Principal(entry)
        raise AuthError(401, "unauthenticated", "The token is not valid.")

    # -- administration, used by the tokens command --------------------------
    def _read_all(self):
        try:
            with open(self.path, encoding="utf-8") as handle:
                return json.load(handle)
        except FileNotFoundError:
            return {"schema": SCHEMA, "tokens": []}

    def _write_all(self, data):
        os.makedirs(os.path.dirname(self.path) or ".", mode=0o700, exist_ok=True)
        temporary = self.path + ".tmp"
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2)
        os.replace(temporary, self.path)

    def add(self, subject, roles, faculty):
        roles, faculty = sorted(set(roles)), sorted(set(faculty))
        if not subject or not roles or any(r not in ROLES for r in roles):
            raise ValueError("roles must be from: " + ", ".join(ROLES))
        if not faculty:
            raise ValueError("give at least one faculty id, or * for all")
        if "faculty" in roles and "*" in faculty:
            raise ValueError("a faculty token must name its own faculty id")
        token = "dtvox_" + secrets.token_urlsafe(32)
        data = self._read_all()
        entry = {"id": secrets.token_hex(4), "sha256": _digest(token), "subject": subject,
                 "roles": roles, "faculty": faculty, "disabled": False,
                 "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat()}
        data["tokens"].append(entry)
        self._write_all(data)
        return token, entry["id"]

    def disable(self, token_id):
        data = self._read_all()
        found = False
        for entry in data["tokens"]:
            if entry["id"] == token_id:
                entry["disabled"], found = True, True
        if found:
            self._write_all(data)
        return found

    def listing(self):
        return [{k: v for k, v in t.items() if k != "sha256"} for t in self._read_all()["tokens"]]
