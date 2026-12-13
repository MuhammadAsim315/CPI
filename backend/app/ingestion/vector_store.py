"""Qdrant vector store: collection schema, payload contract and batched writes.

Collection ``policy_chunks`` (one collection for all tenants, isolated by a
tenant-indexed payload field - the multitenancy layout Qdrant recommends):

* named dense vector ``dense``  - 384-d, cosine (bge-small-en-v1.5)
* named sparse vector ``sparse`` - BM25 term weights, ``modifier=IDF``

PAYLOAD CONTRACT (consumed by Module iii - permission filter inside the vector query, SR-01)::

    company_id      keyword (str)  tenant id, indexed with is_tenant=true
    document_id     int
    version_no      int
    chunk_id        int            PostgreSQL chunks.chunk_id (for citations)
    chunk_index     int
    department_id   int | null     null => company-wide
    company_wide    bool
    classification  int 0..3       retrieval requires classification <= user.clearance
    allowed_roles   int[]          retrieval requires user.role_id IN allowed_roles
    is_active       bool           only the current version's points are active
    title, heading_path, page_start, page_end, effective_date, text

Point ids are deterministic (UUIDv5 of tenant/document/content-hash), which
makes upserts idempotent and lets unchanged chunks keep their vectors across
versions (incremental re-indexing, FR-12).
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from qdrant_client import AsyncQdrantClient, models

from app.core.config import Settings
from app.ingestion.sparse import SparseVector

log = logging.getLogger(__name__)

DENSE = "dense"
SPARSE = "sparse"
_POINT_NAMESPACE = uuid.UUID("6f1c3c2e-8a1b-4c55-9a3e-2b7f1d0c9e41")

_PAYLOAD_INDEXES: dict[str, Any] = {
    "company_id": models.KeywordIndexParams(type=models.KeywordIndexType.KEYWORD, is_tenant=True),
    "document_id": models.PayloadSchemaType.INTEGER,
    "department_id": models.PayloadSchemaType.INTEGER,
    "company_wide": models.PayloadSchemaType.BOOL,
    "classification": models.PayloadSchemaType.INTEGER,
    "allowed_roles": models.PayloadSchemaType.INTEGER,
    "is_active": models.PayloadSchemaType.BOOL,
}


def point_id(company_id: int, document_id: int, content_hash: str, occurrence: int = 0) -> str:
    return str(uuid.uuid5(_POINT_NAMESPACE, f"{company_id}:{document_id}:{content_hash}:{occurrence}"))


@dataclass(slots=True)
class VectorPoint:
    id: str
    dense: list[float]
    sparse: SparseVector
    payload: dict[str, Any]


def _batched(items: Sequence[Any], size: int) -> Iterable[Sequence[Any]]:
    for i in range(0, len(items), size):
        yield items[i : i + size]


class VectorStore:
    def __init__(self, client: AsyncQdrantClient, collection: str, dim: int, batch_size: int = 128) -> None:
        self.client = client
        self.collection = collection
        self.dim = dim
        self.batch_size = batch_size

    @classmethod
    def from_settings(cls, settings: Settings) -> "VectorStore":
        if settings.qdrant_location:
            client = AsyncQdrantClient(location=settings.qdrant_location)
        elif settings.qdrant_path:
            client = AsyncQdrantClient(path=settings.qdrant_path)
        else:
            client = AsyncQdrantClient(
                url=settings.qdrant_url,
                api_key=settings.qdrant_api_key.get_secret_value() if settings.qdrant_api_key else None,
                timeout=30,
            )
        return cls(client, settings.qdrant_collection, settings.embedding_dim, settings.qdrant_upsert_batch)

    # --------------------------------------------------------------- schema
    async def ensure_collection(self) -> None:
        if await self.client.collection_exists(self.collection):
            info = await self.client.get_collection(self.collection)
            vectors = info.config.params.vectors
            size = vectors[DENSE].size if isinstance(vectors, dict) and DENSE in vectors else None
            if size != self.dim:
                raise RuntimeError(
                    f"Qdrant collection '{self.collection}' has dense size {size}, expected {self.dim}. "
                    "The embedding model changed: create a new collection and re-index."
                )
        else:
            await self.client.create_collection(
                collection_name=self.collection,
                vectors_config={DENSE: models.VectorParams(size=self.dim, distance=models.Distance.COSINE)},
                sparse_vectors_config={SPARSE: models.SparseVectorParams(modifier=models.Modifier.IDF)},
                hnsw_config=models.HnswConfigDiff(m=16, ef_construct=128),
            )
            log.info("qdrant_collection_created", extra={"collection": self.collection, "dim": self.dim})
        for field, schema in _PAYLOAD_INDEXES.items():
            # Idempotent; ignored by the in-memory test backend.
            await self.client.create_payload_index(self.collection, field_name=field, field_schema=schema, wait=True)

    async def healthy(self) -> bool:
        try:
            await self.client.get_collections()
            return True
        except Exception:
            return False

    # --------------------------------------------------------------- writes
    async def upsert(self, points: Sequence[VectorPoint]) -> None:
        for batch in _batched(points, self.batch_size):
            await self.client.upsert(
                collection_name=self.collection,
                wait=True,
                points=[
                    models.PointStruct(
                        id=p.id,
                        vector={
                            DENSE: p.dense,
                            SPARSE: models.SparseVector(indices=p.sparse.indices, values=p.sparse.values),
                        },
                        payload=p.payload,
                    )
                    for p in batch
                ],
            )

    async def set_payloads(self, payloads: dict[str, dict[str, Any]]) -> None:
        """Different payload per point, sent as batched update operations (1 request per batch)."""
        items = list(payloads.items())
        for batch in _batched(items, self.batch_size):
            await self.client.batch_update_points(
                collection_name=self.collection,
                wait=True,
                update_operations=[
                    models.SetPayloadOperation(set_payload=models.SetPayload(payload=payload, points=[pid]))
                    for pid, payload in batch
                ],
            )

    async def set_document_payload(self, company_id: int, document_id: int, payload: dict[str, Any]) -> None:
        """Same payload for every point of a document (e.g. permission change, no re-embedding)."""
        await self.client.set_payload(
            collection_name=self.collection,
            payload=payload,
            points=models.FilterSelector(filter=document_filter(company_id, document_id)),
            wait=True,
        )

    async def delete_points(self, ids: Sequence[str]) -> None:
        for batch in _batched(list(ids), self.batch_size):
            await self.client.delete(
                collection_name=self.collection, points_selector=models.PointIdsList(points=list(batch)), wait=True
            )

    async def delete_document(self, company_id: int, document_id: int) -> None:
        await self.client.delete(
            collection_name=self.collection,
            points_selector=models.FilterSelector(filter=document_filter(company_id, document_id)),
            wait=True,
        )

    # ---------------------------------------------------------------- reads
    async def existing_ids(self, ids: Sequence[str]) -> set[str]:
        found: set[str] = set()
        for batch in _batched(list(ids), 256):
            records = await self.client.retrieve(
                self.collection, ids=list(batch), with_payload=False, with_vectors=False
            )
            found.update(str(r.id) for r in records)
        return found

    async def count(self, flt: models.Filter | None = None) -> int:
        result = await self.client.count(self.collection, count_filter=flt, exact=True)
        return result.count

    async def close(self) -> None:
        await self.client.close()


def document_filter(company_id: int, document_id: int) -> models.Filter:
    return models.Filter(
        must=[
            models.FieldCondition(key="company_id", match=models.MatchValue(value=str(company_id))),
            models.FieldCondition(key="document_id", match=models.MatchValue(value=document_id)),
        ]
    )
