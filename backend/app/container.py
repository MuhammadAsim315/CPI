"""Composition root: builds the long-lived service objects once per process."""

from __future__ import annotations

from dataclasses import dataclass

from app.core.config import Settings
from app.db.session import get_sessionmaker, init_engine
from app.ingestion.embeddings import Embedder, build_embedder
from app.ingestion.pipeline import IngestionPipeline
from app.ingestion.redaction import Redactor, build_redactor
from app.ingestion.storage import FileStore
from app.ingestion.vector_store import VectorStore


@dataclass(slots=True)
class Container:
    settings: Settings
    file_store: FileStore
    vector_store: VectorStore
    redactor: Redactor
    embedder: Embedder
    pipeline: IngestionPipeline


def build_container(
    settings: Settings,
    *,
    vector_store: VectorStore | None = None,
    redactor: Redactor | None = None,
    embedder: Embedder | None = None,
) -> Container:
    init_engine(settings)
    file_store = FileStore(
        settings.storage_dir,
        settings.file_encryption_key.get_secret_value() if settings.file_encryption_key else None,
    )
    vector_store = vector_store or VectorStore.from_settings(settings)
    redactor = redactor or build_redactor(
        settings.redaction_engine, settings.redaction_spacy_model, settings.redaction_score_threshold
    )
    embedder = embedder or build_embedder(
        settings.embedding_backend,
        settings.embedding_model,
        settings.embedding_dim,
        settings.embedding_batch_size,
        settings.embedding_device,
    )
    pipeline = IngestionPipeline(
        settings=settings,
        sessionmaker=get_sessionmaker(),
        file_store=file_store,
        vector_store=vector_store,
        redactor=redactor,
        embedder=embedder,
    )
    return Container(settings, file_store, vector_store, redactor, embedder, pipeline)
