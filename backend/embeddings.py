"""
backend/embeddings.py — shared embedding utility
"""
from __future__ import annotations
from typing import Optional
import numpy as np

_model = None


def _get_model():
    global _model
    if _model is None:
        try:
            from sentence_transformers import SentenceTransformer
            _model = SentenceTransformer("all-MiniLM-L6-v2")
        except ImportError:
            _model = _FallbackEmbedder()
    return _model


class _FallbackEmbedder:
    """Hash-based pseudo-embeddings when sentence-transformers is unavailable."""
    def encode(self, texts, **kwargs):
        import hashlib
        results = []
        for t in ([texts] if isinstance(texts, str) else texts):
            h = hashlib.sha256(t.encode()).digest()
            # Expand 32 bytes to 384 floats deterministically
            arr = np.array([b / 255.0 for b in h * 12], dtype=np.float32)[:384]
            arr = arr / (np.linalg.norm(arr) + 1e-9)
            results.append(arr)
        return np.array(results)


def embed_texts(texts: list[str]) -> np.ndarray:
    """Return shape (N, D) float32 array."""
    model = _get_model()
    if isinstance(texts, str):
        texts = [texts]
    result = model.encode(texts, show_progress_bar=False, convert_to_numpy=True)
    return result.astype(np.float32)


def embed_single(text: str) -> np.ndarray:
    """Return shape (D,) float32 array."""
    return embed_texts([text])[0]


def cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
    """Cosine similarity between two 1-D vectors."""
    a_norm = np.linalg.norm(a)
    b_norm = np.linalg.norm(b)
    if a_norm == 0 or b_norm == 0:
        return 0.0
    return float(np.dot(a, b) / (a_norm * b_norm))
