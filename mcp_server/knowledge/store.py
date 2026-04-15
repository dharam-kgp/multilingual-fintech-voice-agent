"""
store.py — Vector knowledge store for demo fintech product information.

Uses sentence-transformers all-MiniLM-L6-v2 for embeddings and numpy cosine
similarity for retrieval. Loads from a pickle file built by scraper.py.
"""

import logging
import pickle
from pathlib import Path

import numpy as np

logger = logging.getLogger(__name__)


class KnowledgeStore:
    _st_model = None  # class-level lazy singleton — shared across instances

    def __init__(self, store_path: Path):
        self._path = store_path
        self._chunks: list[dict] = []
        self._matrix: np.ndarray | None = None

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def load(self) -> bool:
        """Load knowledge base from pickle file.

        Returns True on success, False if file is missing.
        Prints a warning if not loaded so server startup is noisy enough.
        """
        if not self._path.exists():
            print(
                f"[knowledge] WARNING: store file not found at {self._path}. "
                "Run `python mcp_server/knowledge/scraper.py` to build it."
            )
            return False

        try:
            with open(self._path, "rb") as f:
                data = pickle.load(f)
            self._chunks = data["chunks"]
            self._matrix = data["embeddings"].astype(np.float32)
            # L2-normalise rows so dot product == cosine similarity
            norms = np.linalg.norm(self._matrix, axis=1, keepdims=True)
            norms = np.where(norms == 0, 1.0, norms)
            self._matrix = self._matrix / norms
            print(
                f"[knowledge] Knowledge base loaded: {len(self._chunks)} chunks "
                f"from {self._path.name}"
            )
            return True
        except Exception as exc:
            logger.error("Failed to load knowledge store: %s", exc)
            return False

    def is_loaded(self) -> bool:
        return self._matrix is not None and len(self._chunks) > 0

    def search(self, query: str, top_k: int = 3) -> list[dict]:
        """Return top-k chunks most similar to *query*.

        Each result dict contains:
          id, text, url, category, section, score
        Only chunks with score >= 0.30 are returned.
        """
        if not self.is_loaded():
            return []

        model = self._get_model()
        q_vec = model.encode([query], normalize_embeddings=True)[0].astype(np.float32)
        scores = self._matrix @ q_vec  # shape (N,)
        top_indices = np.argsort(scores)[::-1][:top_k]

        results = []
        for idx in top_indices:
            score = float(scores[idx])
            if score < 0.30:
                break
            chunk = dict(self._chunks[idx])
            chunk["score"] = round(score, 4)
            results.append(chunk)

        return results

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @classmethod
    def _get_model(cls):
        if cls._st_model is None:
            from sentence_transformers import SentenceTransformer
            print("[knowledge] Loading SentenceTransformer model (first use)…")
            cls._st_model = SentenceTransformer("all-MiniLM-L6-v2")
            print("[knowledge] Model ready.")
        return cls._st_model
