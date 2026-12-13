"""Dense embeddings (FR-11: bge-small / MiniLM via Sentence-Transformers).

* The model is loaded once per process (lazy singleton) - loading takes seconds.
* Embeddings are L2-normalised so cosine similarity == dot product (Qdrant COSINE).
* Encoding runs in batches; callers run it in a worker thread so the asyncio
  event loop is never blocked by CPU-bound inference.
* The tokenizer of the same model is exposed as the chunker's token counter so
  "400 tokens" means 400 tokens *of the model that embeds the chunk*.

NOTE for Module (iii): bge models expect queries (not passages) to be prefixed
with ``BGE_QUERY_INSTRUCTION``. Passages are embedded without a prefix.
"""

from __future__ import annotations

import hashlib
import logging
import math
import re
import threading
from typing import Protocol

from app.ingestion.chunking import approx_token_count

log = logging.getLogger(__name__)

BGE_QUERY_INSTRUCTION = "Represent this sentence for searching relevant passages: "


class Embedder(Protocol):
    model_name: str
    dim: int

    def embed(self, texts: list[str]) -> list[list[float]]: ...

    def count_tokens(self, text: str) -> int: ...

    def warmup(self) -> None: ...


class SentenceTransformerEmbedder:
    def __init__(self, model_name: str, dim: int, batch_size: int = 32, device: str = "cpu") -> None:
        self.model_name = model_name
        self.dim = dim
        self.batch_size = batch_size
        self.device = device
        self._model = None
        self._lock = threading.Lock()

    def _load(self):  # noqa: ANN202
        if self._model is None:
            with self._lock:
                if self._model is None:
                    from sentence_transformers import SentenceTransformer

                    log.info("embedding_model_loading", extra={"model": self.model_name})
                    model = SentenceTransformer(self.model_name, device=self.device)
                    actual = model.get_sentence_embedding_dimension()
                    if actual != self.dim:
                        raise RuntimeError(
                            f"EMBEDDING_DIM={self.dim} but model {self.model_name} produces {actual}-d vectors"
                        )
                    self._model = model
        return self._model

    def warmup(self) -> None:
        """Load the model at worker start-up instead of during the first admin upload."""
        self.embed(["warm-up"])

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        model = self._load()
        vectors = model.encode(
            texts,
            batch_size=self.batch_size,
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=False,
        )
        return vectors.tolist()

    def count_tokens(self, text: str) -> int:
        model = self._load()
        return len(model.tokenizer.encode(text, add_special_tokens=False))


class HashingEmbedder:
    """Deterministic, dependency-free stand-in used by unit tests.

    Feature-hashes word unigrams into ``dim`` buckets and L2-normalises, so texts
    that share words are still more similar than unrelated texts.
    """

    def __init__(self, dim: int = 384, model_name: str = "hashing-test-embedder") -> None:
        self.dim = dim
        self.model_name = model_name

    def embed(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for text in texts:
            vec = [0.0] * self.dim
            for tok in re.findall(r"\w+", text.lower()):
                h = int.from_bytes(hashlib.blake2b(tok.encode(), digest_size=8).digest(), "big")
                vec[h % self.dim] += 1.0 if (h >> 63) & 1 else -1.0
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            out.append([v / norm for v in vec])
        return out

    def count_tokens(self, text: str) -> int:
        return approx_token_count(text)

    def warmup(self) -> None:
        return None


def build_embedder(backend: str, model_name: str, dim: int, batch_size: int, device: str) -> Embedder:
    if backend == "hashing":
        return HashingEmbedder(dim=dim)
    return SentenceTransformerEmbedder(model_name, dim, batch_size=batch_size, device=device)
