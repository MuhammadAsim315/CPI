"""PII redaction during ingestion (FR-08, SR-05).

Two interchangeable engines implement the same ``Redactor`` protocol:

* ``PresidioRedactor`` (default, as specified in the SRDS) - Microsoft Presidio
  with spaCy NER plus custom recognisers for Pakistani CNIC and phone formats.
* ``RegexRedactor`` - dependency-free pattern redactor. Used in unit tests and
  as an explicit fallback; it does NOT detect free-text person names except
  after an honorific (Mr/Ms/Dr ...).

ENTITY SELECTION (important design decision)
--------------------------------------------
Only identifiers that point to a *person* are redacted. Presidio's DATE_TIME,
LOCATION, NRP and URL entities are intentionally NOT redacted: policy text is
full of dates, durations and places ("20 working days", "effective 1 July",
"Islamabad office") and removing them would destroy the information that the
RAG assistant answers from and that the Conflict Detection engine (Module iv)
compares, e.g. 20 vs 25 leave days.

Redacted spans are replaced with typed placeholders such as ``[EMAIL]`` so the
text stays readable and the redaction is auditable.
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Protocol

log = logging.getLogger(__name__)

PLACEHOLDERS = {
    "PERSON": "[PERSON]",
    "EMAIL_ADDRESS": "[EMAIL]",
    "PHONE_NUMBER": "[PHONE]",
    "PK_CNIC": "[CNIC]",
    "CREDIT_CARD": "[CARD_NUMBER]",
    "IBAN_CODE": "[IBAN]",
    "IP_ADDRESS": "[IP_ADDRESS]",
    "US_SSN": "[SSN]",
}
REDACTED_ENTITIES = list(PLACEHOLDERS)

# Joins many small blocks into one NLP call (big speed-up for spaCy); chosen so
# it cannot be part of any PII pattern.
_BATCH_SEPARATOR = "\n\n␂␃\n\n"
_BATCH_MAX_CHARS = 20_000

# PERSON false-positive filter. spaCy NER (especially the small model) tags
# title-cased policy phrases as people: "Sick Leave", "Finance Controller",
# "Annual Leave". Found during real-model testing. A PERSON span containing any
# of these organisational / policy words is NOT a person name and is kept.
POLICY_VOCABULARY = frozenset(
    """leave policy policies procedure procedures annual sick casual maternity paternity compassionate
    unpaid paid holiday holidays allowance allowances overtime travel expense expenses claim claims
    finance financial controller officer manager managers head director directors department departments
    team committee board hr human resources admin administration administrator payroll compliance
    security it legal audit employee employees staff section clause article chapter appendix annex
    schedule form purpose scope eligibility contact approval approvals approver remote work working
    office carry forward probation salary benefits insurance medical health safety training
    code conduct handbook manual guideline guidelines standard standards operating sop ceo cfo cto coo""".split()
)
_WORD = re.compile(r"[A-Za-z]+")


def is_policy_phrase(span: str) -> bool:
    return any(w.lower() in POLICY_VOCABULARY for w in _WORD.findall(span))


@dataclass(slots=True)
class RedactionResult:
    texts: list[str]
    counts: Counter[str] = field(default_factory=Counter)

    @property
    def total(self) -> int:
        return sum(self.counts.values())


class Redactor(Protocol):
    name: str

    def redact_many(self, texts: list[str]) -> RedactionResult: ...


# ---------------------------------------------------------------- regex engine
def _luhn_ok(digits: str) -> bool:
    nums = [int(d) for d in digits if d.isdigit()]
    if not 13 <= len(nums) <= 19:
        return False
    total = 0
    for i, n in enumerate(reversed(nums)):
        if i % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def _iban_ok(candidate: str) -> bool:
    s = candidate.replace(" ", "").upper()
    if not 15 <= len(s) <= 34:
        return False
    rearranged = s[4:] + s[:4]
    try:
        return int("".join(str(int(ch, 36)) for ch in rearranged)) % 97 == 1
    except ValueError:
        return False


# (entity, pattern, validator). Order = priority: specific formats first so a
# CNIC is not mis-labelled as a phone number.
_REGEX_RULES: list[tuple[str, re.Pattern[str], object]] = [
    ("EMAIL_ADDRESS", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), None),
    ("PK_CNIC", re.compile(r"\b\d{5}-\d{7}-\d\b"), None),
    ("US_SSN", re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), None),
    ("IBAN_CODE", re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,4})?\b"), _iban_ok),
    ("CREDIT_CARD", re.compile(r"\b(?:\d[ -]?){12,18}\d\b"), _luhn_ok),
    (
        "PHONE_NUMBER",
        re.compile(
            r"(?:(?<!\w)(?:\+|00)92[\s-]?|\b0)3\d{2}[\s-]?\d{7}\b"  # PK mobile
            r"|(?<!\w)(?:\+|00)\d{1,3}[\s-]?\(?\d{1,4}\)?[\s-]?\d{3,4}[\s-]?\d{3,4}\b"  # international
            r"|\b0\d{2,3}[\s-]\d{6,8}\b"  # PK landline 051-1234567
            r"|\(\d{3}\)\s?\d{3}[\s.-]\d{4}\b|\b\d{3}[.-]\d{3}[.-]\d{4}\b"  # US
        ),
        None,
    ),
    (
        "IP_ADDRESS",
        re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b"),
        None,
    ),
    ("PERSON", re.compile(r"\b(?:Mr|Mrs|Ms|Miss|Dr|Prof)\.?\s+[A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2}\b"), None),
]


class RegexRedactor:
    name = "regex"

    def _redact_one(self, text: str, counts: Counter[str]) -> str:
        for entity, pattern, validator in _REGEX_RULES:
            placeholder = PLACEHOLDERS[entity]

            def _sub(m: re.Match[str], entity: str = entity, placeholder: str = placeholder,
                     validator: object = validator) -> str:
                if validator is not None and not validator(m.group(0)):  # type: ignore[operator]
                    return m.group(0)
                counts[entity] += 1
                return placeholder

            text = pattern.sub(_sub, text)
        return text

    def redact_many(self, texts: list[str]) -> RedactionResult:
        counts: Counter[str] = Counter()
        return RedactionResult([self._redact_one(t, counts) for t in texts], counts)


# ------------------------------------------------------------- presidio engine
class PresidioRedactor:
    name = "presidio"

    def __init__(self, spacy_model: str = "en_core_web_sm", score_threshold: float = 0.6) -> None:
        from presidio_analyzer import AnalyzerEngine, Pattern, PatternRecognizer
        from presidio_analyzer.nlp_engine import NlpEngineProvider
        from presidio_analyzer.predefined_recognizers import PhoneRecognizer
        from presidio_anonymizer import AnonymizerEngine
        from presidio_anonymizer.entities import OperatorConfig

        provider = NlpEngineProvider(
            nlp_configuration={
                "nlp_engine_name": "spacy",
                "models": [{"lang_code": "en", "model_name": spacy_model}],
            }
        )
        self._analyzer = AnalyzerEngine(nlp_engine=provider.create_engine(), supported_languages=["en"])
        registry = self._analyzer.registry
        # Default phone recogniser has no Pakistan region -> replace it.
        registry.remove_recognizer("PhoneRecognizer")
        registry.add_recognizer(PhoneRecognizer(supported_regions=("PK", "US", "GB", "IN", "AE", "SA", "CA")))
        registry.add_recognizer(
            PatternRecognizer(
                supported_entity="PK_CNIC",
                name="PkCnicRecognizer",
                patterns=[Pattern("pk_cnic", r"\b\d{5}-\d{7}-\d\b", 0.95)],
                context=["cnic", "nic", "identity", "id card"],
            )
        )
        self._anonymizer = AnonymizerEngine()
        self._operators = {
            entity: OperatorConfig("replace", {"new_value": placeholder}) for entity, placeholder in PLACEHOLDERS.items()
        }
        self._operators["DEFAULT"] = OperatorConfig("replace", {"new_value": "[REDACTED]"})
        self._threshold = score_threshold
        self._regex = RegexRedactor()  # catches formats Presidio's NER may miss (honorific names etc.)

    def _redact_text(self, text: str, counts: Counter[str]) -> str:
        if not text.strip():
            return text
        results = [
            r
            for r in self._analyzer.analyze(
                text=text, language="en", entities=REDACTED_ENTITIES, score_threshold=self._threshold
            )
            if not (r.entity_type == "PERSON" and is_policy_phrase(text[r.start : r.end]))
        ]
        if results:
            anonymized = self._anonymizer.anonymize(text=text, analyzer_results=results, operators=self._operators)
            for item in anonymized.items:
                counts[item.entity_type] += 1
            text = anonymized.text
        # Second pass: deterministic patterns (cheap, defence in depth).
        return self._regex._redact_one(text, counts)

    def redact_many(self, texts: list[str]) -> RedactionResult:
        counts: Counter[str] = Counter()
        out: list[str] = []
        batch: list[str] = []
        size = 0

        def flush() -> None:
            nonlocal size
            if not batch:
                return
            batch_counts: Counter[str] = Counter()
            joined = _BATCH_SEPARATOR.join(batch)
            redacted = self._redact_text(joined, batch_counts).split(_BATCH_SEPARATOR)
            if len(redacted) != len(batch):  # an entity swallowed a separator: redo one by one
                log.warning("redaction_batch_fallback", extra={"batch_size": len(batch)})
                batch_counts = Counter()
                redacted = [self._redact_text(t, batch_counts) for t in batch]
            counts.update(batch_counts)
            out.extend(redacted)
            batch.clear()
            size = 0

        for t in texts:
            if size + len(t) > _BATCH_MAX_CHARS:
                flush()
            batch.append(t)
            size += len(t) + len(_BATCH_SEPARATOR)
        flush()
        return RedactionResult(out, counts)


def build_redactor(engine: str, spacy_model: str, score_threshold: float) -> Redactor:
    if engine == "regex":
        return RegexRedactor()
    return PresidioRedactor(spacy_model=spacy_model, score_threshold=score_threshold)
