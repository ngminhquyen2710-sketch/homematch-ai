"""
Embedding van ban bang Gemini (goi REST truc tiep, giong ly do trong ai/gemini_client.py).

Tach 2 loai task theo khuyen nghi cua Gemini:
  - RETRIEVAL_DOCUMENT : embed tai lieu mo ta can ho (luc tao index)
  - RETRIEVAL_QUERY    : embed nhu cau cua khach (luc tim kiem)
"""

import hashlib
import math

import requests
from config import get_settings

from ai.consultation_cache import ConsultationCache
from ai_ops.runtime import provider_call
from src.core.tenant_context import current_tenant

_BATCH_LIMIT = 100  # gioi han so request trong 1 lan goi batchEmbedContents
_query_cache = ConsultationCache(workers=4, capacity=256)


def _observed_post(url, **kwargs):
    def dispatch():
        response=requests.post(url,**kwargs)
        response.raise_for_status()
        return response
    return provider_call(dispatch,provider='gemini-embedding',model=get_settings().embedding_model,
                         inputs={'input_length':len(kwargs['json']['requests'])},service='sale-ai')


def embeddings_available() -> bool:
    return bool(get_settings().google_api_key.strip())


def _embed(texts: list[str], task_type: str) -> list[list[float]]:
    settings = get_settings()
    model = f"models/{settings.embedding_model}"
    vectors: list[list[float]] = []

    for start in range(0, len(texts), _BATCH_LIMIT):
        chunk = texts[start:start + _BATCH_LIMIT]
        resp = _observed_post(
            f"https://generativelanguage.googleapis.com/v1beta/{model}:batchEmbedContents",
            headers={"x-goog-api-key": settings.google_api_key},
            json={
                "requests": [
                    {
                        "model": model,
                        "content": {"parts": [{"text": t}]},
                        "taskType": task_type,
                        "outputDimensionality": settings.embedding_dim,
                    }
                    for t in chunk
                ]
            },
            timeout=60,
        )
        resp.raise_for_status()
        vectors.extend(e["values"] for e in resp.json()["embeddings"])

    return vectors


def embed_documents(texts: list[str]) -> list[list[float]]:
    return _embed(texts, "RETRIEVAL_DOCUMENT")


def embed_query(text: str) -> list[float]:
    settings = get_settings()
    snapshot = {"text": text, "model": settings.embedding_model, "dimensions": settings.embedding_dim}
    key = hashlib.sha256(repr(sorted(snapshot.items())).encode()).hexdigest()
    ctx = current_tenant()
    scope_key = None
    if ctx is not None:
        from db.database import get_session
        from sqlalchemy import text as sql_text
        with get_session() as session:
            valid = session.execute(sql_text('SELECT tenant_member_authority_valid()' if ctx.kind=='MEMBER' else 'SELECT tenant_api_authority_valid()')).scalar()
            if not valid:
                raise PermissionError('Embedding authority changed')
        scope_key = (str(ctx.tenant_id),ctx.kind,ctx.actor_id,ctx.authority_version,ctx.identity_version)
    future, _ = _query_cache.get(key, snapshot, lambda _: _embed([text], "RETRIEVAL_QUERY")[0], scope_key=scope_key)
    return list(future.result(timeout=65))


def cosine_similarity(a: list[float], b: list[float]) -> float:
    # Vector Gemini o so chieu < 3072 chua duoc chuan hoa, nen luon chia cho do dai
    dot = sum(x * y for x, y in zip(a, b))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0
