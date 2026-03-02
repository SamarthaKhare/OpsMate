"""
backend/cache/semantic_cache.py — Redis-backed semantic cache
"""
from __future__ import annotations
import json
import time
import uuid
from typing import Optional

import numpy as np

from ..config import cfg
from ..embeddings import embed_single, cosine_similarity
from ..logger import get_logger
from ..store import get_redis

log = get_logger("semantic_cache")

CACHE_INDEX_KEY = "cache:_index"
CACHE_ENTRY_PREFIX = "cache:"

# In-memory cache index: list of (cache_id, embedding)
_cache_index: list[tuple[str, np.ndarray]] = []
_index_loaded = False


def _load_index() -> None:
    global _cache_index, _index_loaded
    if _index_loaded:
        return
    r = get_redis()
    try:
        raw = r.get(CACHE_INDEX_KEY.encode())
        if raw:
            data = json.loads(raw.decode())
            _cache_index = []
            for entry in data:
                cid = entry["id"]
                emb = np.array(entry["embedding"], dtype=np.float32)
                _cache_index.append((cid, emb))
        _index_loaded = True
        log.info("Semantic cache index loaded", entries=len(_cache_index))
    except Exception as e:
        log.warning("Failed to load cache index", error=str(e))
        _cache_index = []
        _index_loaded = True


def _save_index() -> None:
    r = get_redis()
    try:
        data = [{"id": cid, "embedding": emb.tolist()} for cid, emb in _cache_index]
        r.set(CACHE_INDEX_KEY.encode(), json.dumps(data).encode())
    except Exception as e:
        log.warning("Failed to save cache index", error=str(e))


def lookup(query: str) -> Optional[str]:
    """Return cached answer if similarity ≥ threshold, else None."""
    _load_index()
    if not _cache_index:
        return None

    q_emb = embed_single(query)
    best_sim = 0.0
    best_id = None

    for cid, emb in _cache_index:
        sim = cosine_similarity(q_emb, emb)
        if sim > best_sim:
            best_sim = sim
            best_id = cid

    if best_sim >= cfg.CACHE_SIMILARITY_THRESHOLD and best_id:
        r = get_redis()
        raw = r.get(f"{CACHE_ENTRY_PREFIX}{best_id}".encode())
        if raw:
            entry = json.loads(raw.decode())
            # Update last_used_at
            entry["last_used_at"] = time.time()
            r.set(
                f"{CACHE_ENTRY_PREFIX}{best_id}".encode(),
                json.dumps(entry).encode(),
                ex=cfg.CACHE_TTL,
            )
            log.info("Cache HIT", similarity=round(best_sim, 4), cache_id=best_id)
            return entry["answer"]

    log.info("Cache MISS", best_similarity=round(best_sim, 4))
    return None


def store(query: str, answer: str) -> str:
    """Store query/answer in cache. Returns cache_id."""
    _load_index()
    q_emb = embed_single(query)
    cache_id = str(uuid.uuid4())[:8]

    # Save entry
    r = get_redis()
    entry = {
        "answer": answer,
        "created_at": time.time(),
        "last_used_at": time.time(),
        "query_preview": query[:100],
    }
    r.set(
        f"{CACHE_ENTRY_PREFIX}{cache_id}".encode(),
        json.dumps(entry).encode(),
        ex=cfg.CACHE_TTL,
    )

    # Update in-memory index
    _cache_index.append((cache_id, q_emb))
    _save_index()

    log.info("Cache entry stored", cache_id=cache_id)
    return cache_id


def cache_stats() -> dict:
    _load_index()
    return {"total_entries": len(_cache_index), "threshold": cfg.CACHE_SIMILARITY_THRESHOLD}
