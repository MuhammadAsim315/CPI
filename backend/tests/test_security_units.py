"""Upload validation, encryption at rest, PII redaction, JWT handling, sparse encoding."""

from __future__ import annotations

import time

import jwt
import pytest
from cryptography.fernet import Fernet

from app.core.config import Settings
from app.core.errors import InvalidDocumentError, UnauthorizedError
from app.core.security import create_access_token, decode_access_token
from app.ingestion.redaction import RegexRedactor
from app.ingestion.sparse import encode_document, encode_query, tokenize
from app.ingestion.storage import FileStore, StorageError
from app.ingestion.validation import sanitize_filename, validate_pdf
from tests.pdf_factory import build_encrypted_pdf, build_pdf, leave_policy_sections


# --------------------------------------------------------------- validation
def test_valid_pdf_accepted(settings: Settings) -> None:
    data = build_pdf(leave_policy_sections())
    v = validate_pdf(data, "Leave Policy.pdf", "application/pdf", settings)
    assert v.page_count >= 1 and len(v.sha256) == 64 and v.size == len(data)


@pytest.mark.parametrize(
    "data,ctype,code",
    [
        (b"", "application/pdf", "empty_file"),
        (b"MZ\x90\x00 this is a windows executable", "application/pdf", "not_pdf"),
        (b"<html><script>alert(1)</script></html>", "application/pdf", "not_pdf"),
        (b"%PDF-1.7\n garbage that is not a pdf structure", "application/pdf", "corrupt_pdf"),
        (b"%PDF-1.7", "text/html", "unsupported_type"),
    ],
)
def test_malicious_or_invalid_uploads_rejected(settings: Settings, data: bytes, ctype: str, code: str) -> None:
    with pytest.raises(InvalidDocumentError) as exc:
        validate_pdf(data, "x.pdf", ctype, settings)
    assert exc.value.code == code


def test_encrypted_pdf_rejected(settings: Settings) -> None:
    with pytest.raises(InvalidDocumentError) as exc:
        validate_pdf(build_encrypted_pdf(), "x.pdf", "application/pdf", settings)
    assert exc.value.code == "encrypted_pdf"


def test_page_limit(settings: Settings) -> None:
    settings.max_pdf_pages = 1
    with pytest.raises(InvalidDocumentError) as exc:
        validate_pdf(build_pdf(leave_policy_sections() * 4), "x.pdf", "application/pdf", settings)
    assert exc.value.code == "too_many_pages"


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("../../etc/passwd", "passwd.pdf"),
        ("..\\..\\windows\\system32\\evil.pdf", "evil.pdf"),
        ("policy\x00.pdf.exe", "policy.pdf.exe.pdf"),
        ("<script>.pdf", "_script_.pdf"),
        (None, "document.pdf"),
    ],
)
def test_filename_sanitised(raw: str | None, expected: str) -> None:
    assert sanitize_filename(raw) == expected


# ------------------------------------------------------- encryption at rest
def test_files_encrypted_at_rest_and_tamper_detected(tmp_path) -> None:  # type: ignore[no-untyped-def]
    store = FileStore(tmp_path, Fernet.generate_key().decode())
    data = build_pdf(leave_policy_sections())
    key = store.save(7, data)
    on_disk = next((tmp_path / "7").rglob(key)).read_bytes()
    assert b"%PDF" not in on_disk and b"annual leave" not in on_disk.lower()
    assert store.load(7, key) == data
    # Tampering is detected (authenticated encryption)
    path = next((tmp_path / "7").rglob(key))
    corrupted = bytearray(on_disk)
    corrupted[-5] ^= 0xFF
    path.write_bytes(bytes(corrupted))
    with pytest.raises(StorageError):
        store.load(7, key)


def test_storage_rejects_path_injection(tmp_path) -> None:  # type: ignore[no-untyped-def]
    store = FileStore(tmp_path, None)
    for bad in ("../../secret", "abc", "0" * 31 + "/"):
        with pytest.raises(StorageError):
            store.load(1, bad)


def test_wrong_key_cannot_decrypt(tmp_path) -> None:  # type: ignore[no-untyped-def]
    key = FileStore(tmp_path, Fernet.generate_key().decode()).save(1, b"%PDF-secret")
    with pytest.raises(StorageError):
        FileStore(tmp_path, Fernet.generate_key().decode()).load(1, key)


# ------------------------------------------------------------- redaction
def test_regex_redactor_removes_pii_but_keeps_policy_facts() -> None:
    text = (
        "Contact Ms. Ayesha Khan at ayesha.khan@acme-corp.com or +92 300 1234567 / 0300-7654321 / 051-2345678. "
        "CNIC 35202-1234567-1, card 4111 1111 1111 1111, IBAN GB82 WEST 1234 5698 7654 32, server 10.0.0.12. "
        "Employees get 20 working days of leave from 1 July 2025 under Section 4.2 (Islamabad office)."
    )
    res = RegexRedactor().redact_many([text])
    out = res.texts[0]
    for secret in ("Ayesha", "ayesha.khan@", "300 1234567", "0300-7654321", "051-2345678", "35202-1234567-1",
                   "4111 1111", "GB82", "10.0.0.12"):
        assert secret not in out, secret
    for kept in ("20 working days", "1 July 2025", "Section 4.2", "Islamabad"):
        assert kept in out, kept
    assert res.counts["PK_CNIC"] == 1 and res.counts["EMAIL_ADDRESS"] == 1 and res.counts["PHONE_NUMBER"] == 3
    assert "[CNIC]" in out and "[EMAIL]" in out and "[PERSON]" in out


def test_regex_redactor_validates_card_and_iban_checksums() -> None:
    out = RegexRedactor().redact_many(["Ref 1234 5678 9012 3456 and code GB00 ABCD 1234 5678 9012 34"]).texts[0]
    assert "1234 5678 9012 3456" in out  # fails Luhn -> not a card
    assert "GB00" in out  # fails mod-97 -> not an IBAN


@pytest.mark.nlp
def test_presidio_redactor_detects_names_without_honorific() -> None:
    pytest.importorskip("presidio_analyzer")
    from app.ingestion.redaction import PresidioRedactor

    r = PresidioRedactor()
    res = r.redact_many(
        [
            "Please send the signed form to John Smith in the finance team.",
            "Employees are entitled to 20 working days of annual leave from 1 January.",
            "Reach HR on +92 321 9876543 or hr.desk@acme-corp.com, CNIC 61101-7654321-3.",
        ]
    )
    assert "John Smith" not in res.texts[0]
    assert res.texts[1] == "Employees are entitled to 20 working days of annual leave from 1 January."
    assert "9876543" not in res.texts[2] and "hr.desk@" not in res.texts[2] and "61101" not in res.texts[2]


@pytest.mark.nlp
def test_presidio_does_not_redact_policy_phrases_as_people() -> None:
    """Regression: spaCy tagged 'Sick Leave' and 'Finance Controller' as PERSON in a real run."""
    pytest.importorskip("presidio_analyzer")
    from app.ingestion.redaction import PresidioRedactor

    res = PresidioRedactor().redact_many(
        [
            "3. Sick Leave",
            "Claims must be approved by Mr. Bilal Ahmed (Finance Controller) within 15 days.",
            "Questions go to the HR Officer, Ayesha Khan.",
        ]
    )
    assert res.texts[0] == "3. Sick Leave"
    assert "Finance Controller" in res.texts[1] and "Bilal" not in res.texts[1]
    assert "HR Officer" in res.texts[2] and "Ayesha" not in res.texts[2]


# ------------------------------------------------------------------- JWT
def test_jwt_roundtrip(settings: Settings) -> None:
    tok = create_access_token(settings, user_id=5, company_id=2, role_id=3, department_id=4, clearance=1, is_admin=False)
    claims = decode_access_token(tok, settings)
    assert claims["sub"] == "5" and claims["company_id"] == 2


def _forge(settings: Settings, **overrides) -> str:  # type: ignore[no-untyped-def]
    now = int(time.time())
    payload = {"sub": "1", "company_id": 1, "iss": settings.jwt_issuer, "aud": settings.jwt_audience,
               "iat": now, "exp": now + 600, "type": "access"}
    payload.update(overrides)
    return jwt.encode(payload, settings.jwt_secret.get_secret_value(), algorithm="HS256")


@pytest.mark.parametrize(
    "overrides",
    [
        {"exp": int(time.time()) - 3600},  # expired
        {"aud": "another-service"},  # wrong audience
        {"iss": "evil-issuer"},  # wrong issuer
        {"type": "refresh"},  # refresh token used as access token
        {"company_id": None},  # tenant claim null
        {"company_id": "1 OR 1=1"},  # tenant claim of wrong type
        {"sub": "admin"},  # non-numeric subject
    ],
)
def test_jwt_rejections(settings: Settings, overrides: dict) -> None:
    tok = _forge(settings, **overrides)
    with pytest.raises(UnauthorizedError):
        decode_access_token(tok, settings)


def test_jwt_wrong_secret_and_alg_none_rejected(settings: Settings) -> None:
    now = int(time.time())
    base = {"sub": "1", "company_id": 1, "iss": settings.jwt_issuer, "aud": settings.jwt_audience,
            "iat": now, "exp": now + 600, "type": "access"}
    forged = jwt.encode(base, "attacker-secret-attacker-secret-1234", algorithm="HS256")
    unsigned = jwt.encode(base, None, algorithm="none")  # type: ignore[arg-type]
    for tok in (forged, unsigned):
        with pytest.raises(UnauthorizedError):
            decode_access_token(tok, settings)


def test_production_refuses_insecure_settings() -> None:
    with pytest.raises(ValueError):
        Settings(_env_file=None, environment="production")  # type: ignore[call-arg]


# ------------------------------------------------------------- sparse BM25
def test_sparse_encoding_deterministic_and_keeps_numbers() -> None:
    a = encode_document("Employees get 20 days of leave; 20 days is the maximum.")
    b = encode_document("Employees get 20 days of leave; 20 days is the maximum.")
    assert a == b and len(a.indices) == len(set(a.indices))
    assert "20" in tokenize("Employees get 20 days") and "the" not in tokenize("the policy")
    q = encode_query("how many leave days")
    assert set(q.indices) & set(a.indices)  # "leave", "days" overlap
    assert all(v == 1.0 for v in q.values)
