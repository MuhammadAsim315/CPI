# Ingestion service image (used for both the API and the worker container).
FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HF_HOME=/models/hf \
    SENTENCE_TRANSFORMERS_HOME=/models/st

WORKDIR /app

# CPU-only PyTorch keeps the image ~2 GB smaller (no CUDA libraries).
COPY requirements.txt .
RUN pip install --index-url https://download.pytorch.org/whl/cpu torch \
 && pip install -r requirements.txt \
 && python -m spacy download en_core_web_sm

# Bake the embedding model into the image: no internet access needed at runtime
# inside the company network (SR-04: nothing leaves the private network).
ARG EMBEDDING_MODEL=BAAI/bge-small-en-v1.5
RUN python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('${EMBEDDING_MODEL}')"

COPY app ./app
COPY scripts ./scripts
COPY alembic ./alembic
COPY alembic.ini .

# Run as an unprivileged user.
RUN useradd --create-home --uid 10001 appuser \
 && mkdir -p /data/storage \
 && chown -R appuser:appuser /data /models
USER appuser

ENV STORAGE_DIR=/data/storage \
    HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health').status==200 else 1)"

CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--workers", "2"]
