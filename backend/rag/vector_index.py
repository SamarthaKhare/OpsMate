"""
backend/rag/vector_index.py — FAISS-backed vector index
"""
from __future__ import annotations
import json
import os
import numpy as np
from pathlib import Path
from typing import Optional

from ..config import cfg
from ..embeddings import embed_texts, embed_single
from ..logger import get_logger

log = get_logger("vector_index")

try:
    import faiss
    _faiss_available = True
except ImportError:
    _faiss_available = False
    log.warning("faiss not installed — vector search will use brute-force numpy")


class VectorIndex:
    def __init__(self):
        self._index: Optional[object] = None
        self._meta: list[dict] = []
        self._embeddings: Optional[np.ndarray] = None  # fallback

    # ------------------------------------------------------------------
    def build(self, docs: list[dict]) -> None:
        """Build index from list of {id, text, source} dicts."""
        if not docs:
            log.warning("No docs provided to build vector index")
            return

        texts = [d["text"] for d in docs]
        log.info("Embedding docs", count=len(texts))
        embeddings = embed_texts(texts)  # (N, D)
        self._meta = docs

        if _faiss_available:
            dim = embeddings.shape[1]
            self._index = faiss.IndexFlatIP(dim)  # Inner product (cosine after normalisation)
            faiss.normalize_L2(embeddings)
            self._index.add(embeddings)
            log.info("FAISS index built", total=self._index.ntotal)
        else:
            # Normalise for cosine
            norms = np.linalg.norm(embeddings, axis=1, keepdims=True)
            self._embeddings = embeddings / (norms + 1e-9)
            log.info("Brute-force index built", total=len(docs))

    def save(self, index_path: Path, meta_path: Path) -> None:
        index_path = Path(index_path)
        meta_path = Path(meta_path)
        index_path.parent.mkdir(parents=True, exist_ok=True)

        if _faiss_available and self._index:
            import faiss as _faiss
            _faiss.write_index(self._index, str(index_path))
        elif self._embeddings is not None:
            np.save(str(index_path) + ".npy", self._embeddings)

        with open(meta_path, "w") as f:
            json.dump(self._meta, f)
        log.info("Vector index saved", path=str(index_path))

    def load(self, index_path: Path, meta_path: Path) -> bool:
        index_path = Path(index_path)
        meta_path = Path(meta_path)

        if not meta_path.exists():
            return False

        with open(meta_path) as f:
            self._meta = json.load(f)

        if _faiss_available and index_path.exists():
            import faiss as _faiss
            self._index = _faiss.read_index(str(index_path))
            log.info("FAISS index loaded", total=self._index.ntotal)
            return True

        npy_path = Path(str(index_path) + ".npy")
        if npy_path.exists():
            self._embeddings = np.load(str(npy_path))
            log.info("Brute-force index loaded", total=len(self._meta))
            return True

        return False

    def search(self, query: str, top_k: int = 5) -> list[dict]:
        """Return top-k docs: [{id, text, source, score}]"""
        if not self._meta:
            return []

        q_emb = embed_single(query).reshape(1, -1).astype(np.float32)

        if _faiss_available and self._index:
            import faiss as _faiss
            _faiss.normalize_L2(q_emb)
            scores, indices = self._index.search(q_emb, min(top_k, len(self._meta)))
            results = []
            for score, idx in zip(scores[0], indices[0]):
                if idx < 0:
                    continue
                doc = dict(self._meta[idx])
                doc["score"] = float(score)
                results.append(doc)
            return results

        elif self._embeddings is not None:
            # Normalise query
            norm = np.linalg.norm(q_emb)
            q_norm = q_emb / (norm + 1e-9)
            sims = (self._embeddings @ q_norm.T).flatten()
            top_indices = np.argsort(sims)[::-1][:top_k]
            results = []
            for idx in top_indices:
                doc = dict(self._meta[idx])
                doc["score"] = float(sims[idx])
                results.append(doc)
            return results

        return []


# ---------------------------------------------------------------------------
# Singleton
# ---------------------------------------------------------------------------
_index: Optional[VectorIndex] = None


def get_vector_index() -> VectorIndex:
    global _index
    if _index is None:
        _index = VectorIndex()
        loaded = _index.load(cfg.FAISS_INDEX_PATH, cfg.FAISS_META_PATH)
        if not loaded:
            log.warning("Vector index not found — run scripts/ingest.py first")
    return _index
