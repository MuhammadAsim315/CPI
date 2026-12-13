"""Encrypted storage for original uploaded files (SR-07: encryption at rest).

* Files are stored under a random key (UUID4) - the user-supplied filename is
  never used as a path, which removes path-traversal risks entirely.
* Content is encrypted with Fernet (AES-128-CBC + HMAC-SHA256, authenticated):
  tampering with a stored file is detected on read.
* Writes are atomic (temp file + rename) so a crash never leaves a half file.
* Files are partitioned per tenant directory (``<company_id>/<ab>/<key>``).
"""

from __future__ import annotations

import logging
import os
import re
import uuid
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from app.core.errors import AppError

log = logging.getLogger(__name__)

_KEY_RE = re.compile(r"^[0-9a-f]{32}$")
_MAGIC_ENCRYPTED = b"CPIENC1\n"  # marks encrypted files; lets plain dev files coexist


class StorageError(AppError):
    status_code = 500
    code = "storage_error"


class FileStore:
    def __init__(self, root: Path, encryption_key: str | None) -> None:
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self._fernet = Fernet(encryption_key.encode()) if encryption_key else None
        if self._fernet is None:
            log.warning("file_encryption_disabled", extra={"hint": "set FILE_ENCRYPTION_KEY"})

    @property
    def encrypted(self) -> bool:
        return self._fernet is not None

    def _path(self, company_id: int, key: str) -> Path:
        if not _KEY_RE.match(key):
            raise StorageError("Invalid storage key")
        p = (self.root / str(int(company_id)) / key[:2] / key).resolve()
        if self.root not in p.parents:  # defence in depth
            raise StorageError("Invalid storage path")
        return p

    def save(self, company_id: int, data: bytes) -> str:
        key = uuid.uuid4().hex
        path = self._path(company_id, key)
        path.parent.mkdir(parents=True, exist_ok=True)
        blob = _MAGIC_ENCRYPTED + self._fernet.encrypt(data) if self._fernet else data
        tmp = path.with_suffix(".tmp")
        with open(tmp, "wb") as fh:
            fh.write(blob)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
        return key

    def load(self, company_id: int, key: str) -> bytes:
        path = self._path(company_id, key)
        try:
            blob = path.read_bytes()
        except FileNotFoundError as exc:
            raise StorageError("Stored file not found") from exc
        if blob.startswith(_MAGIC_ENCRYPTED):
            if self._fernet is None:
                raise StorageError("File is encrypted but no FILE_ENCRYPTION_KEY is configured")
            try:
                return self._fernet.decrypt(blob[len(_MAGIC_ENCRYPTED) :])
            except InvalidToken as exc:
                raise StorageError("Stored file failed integrity check") from exc
        return blob

    def delete(self, company_id: int, key: str) -> None:
        try:
            self._path(company_id, key).unlink(missing_ok=True)
        except OSError:
            log.warning("file_delete_failed", extra={"storage_key": key})
