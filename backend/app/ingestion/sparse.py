"""BM25-style sparse vectors for hybrid search (prepares FR-15 / PR-06).

Dense embeddings capture meaning; exact terms ("Form HR-12", "20 days",
"Section 4.3") are captured far better by lexical matching. Each chunk is
therefore stored with a sparse vector next to its dense vector.

Encoding: term index = stable 31-bit hash of the token; value = BM25 term-
frequency saturation ``tf*(k1+1) / (tf + k1*(1-b+b*len/avgdl))``. The Qdrant
sparse vector is configured with ``modifier=IDF`` so Qdrant multiplies in the
inverse-document-frequency computed over the live collection - i.e. the score
is full BM25 without having to maintain corpus statistics ourselves.

Module (iii) must encode queries with ``encode_query`` (same tokenizer + hash).
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from dataclasses import dataclass

_TOKEN_RE = re.compile(r"[a-z0-9]+(?:[-'][a-z0-9]+)*")
# Small English stop-word list. Numbers are kept: they matter in policies.
STOP_WORDS = frozenset(
    """a about above after again against all am an and any are as at be because been before being below
    between both but by can could did do does doing down during each few for from further had has have
    having he her here hers herself him himself his how i if in into is it its itself just me more most my
    myself no nor not now of off on once only or other our ours ourselves out over own same she should so
    some such than that the their theirs them themselves then there these they this those through to too
    under until up very was we were what when where which while who whom why will with you your yours
    yourself yourselves""".split()
)
# "shall", "must", "may", "not" carry obligation meaning -> deliberately NOT stop words.
STOP_WORDS = STOP_WORDS - {"not", "no", "nor"}


@dataclass(frozen=True, slots=True)
class SparseVector:
    indices: list[int]
    values: list[float]


def tokenize(text: str) -> list[str]:
    return [t for t in _TOKEN_RE.findall(text.lower()) if t not in STOP_WORDS and len(t) < 40]


def _term_id(token: str) -> int:
    return int.from_bytes(hashlib.blake2b(token.encode(), digest_size=4).digest(), "big") & 0x7FFFFFFF


def encode_document(text: str, *, k1: float = 1.2, b: float = 0.75, avgdl: float = 180.0) -> SparseVector:
    tokens = tokenize(text)
    if not tokens:
        return SparseVector([], [])
    tf = Counter(_term_id(t) for t in tokens)
    norm = k1 * (1 - b + b * len(tokens) / avgdl)
    items = sorted((idx, (f * (k1 + 1)) / (f + norm)) for idx, f in tf.items())
    return SparseVector([i for i, _ in items], [round(v, 6) for _, v in items])


def encode_query(text: str) -> SparseVector:
    ids = sorted({_term_id(t) for t in tokenize(text)})
    return SparseVector(ids, [1.0] * len(ids))
