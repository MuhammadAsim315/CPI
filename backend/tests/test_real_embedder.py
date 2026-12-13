"""Real sentence-transformers model (FR-11). Marked ``model``: downloads bge-small on first run."""

from __future__ import annotations

import math

import pytest

pytestmark = pytest.mark.model


def test_bge_small_embeddings_are_normalised_and_semantic() -> None:
    pytest.importorskip("sentence_transformers")
    from app.ingestion.embeddings import BGE_QUERY_INSTRUCTION, SentenceTransformerEmbedder

    emb = SentenceTransformerEmbedder("BAAI/bge-small-en-v1.5", 384)
    leave, remote, query = emb.embed(
        [
            "Leave Policy > Annual Leave\n\nEmployees are entitled to 20 working days of paid annual leave.",
            "Remote Work Policy > Equipment\n\nThe company provides a laptop and a VPN token.",
            BGE_QUERY_INSTRUCTION + "How many vacation days do I get per year?",
        ]
    )
    assert len(leave) == 384
    assert math.isclose(sum(v * v for v in leave), 1.0, rel_tol=1e-3)
    dot = lambda a, b: sum(x * y for x, y in zip(a, b, strict=True))  # noqa: E731
    # "vacation days" has no word overlap with "annual leave", yet must be closer to it.
    assert dot(query, leave) > dot(query, remote) + 0.1
    # The chunker's token counter is the model's own WordPiece tokenizer.
    assert 10 <= emb.count_tokens("Employees are entitled to 20 working days of paid annual leave.") <= 16
