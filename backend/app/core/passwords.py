"""Password hashing (Argon2id, OWASP-recommended) and password policy."""

from __future__ import annotations

import re

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

# argon2-cffi defaults follow RFC 9106 "low memory" profile (t=3, m=64 MiB, p=4).
_hasher = PasswordHasher()
# Verified when the email does not exist, so response time does not reveal which emails are registered.
_DUMMY_HASH = _hasher.hash("timing-equaliser-not-a-real-password")

_COMMON = {"password", "password1", "password123", "qwerty123", "1234567890", "letmein123", "welcome123", "admin12345"}


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    try:
        return _hasher.check_needs_rehash(password_hash)
    except InvalidHashError:
        return False


def password_problems(password: str, *, min_length: int, email: str = "", name: str = "") -> list[str]:
    problems: list[str] = []
    if len(password) < min_length:
        problems.append(f"at least {min_length} characters")
    if len(password) > 128:
        problems.append("at most 128 characters")
    if not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        problems.append("at least one letter and one digit")
    lowered = password.lower()
    if lowered in _COMMON:
        problems.append("not a commonly used password")
    local = email.split("@")[0].lower()
    if (len(local) >= 4 and local in lowered) or (len(name) >= 4 and name.lower().replace(" ", "") in lowered):
        problems.append("must not contain your name or email")
    return problems
