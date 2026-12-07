"""Find similar tickets: local embeddings with fastembed (free, offline after the first model download), and a
keyword fallback (TF-IDF cosine) when fastembed isn't installed or fails. Both give the same result shape."""

from __future__ import annotations

import importlib.util
import math
import re
from collections import Counter
from typing import Protocol

import numpy as np

STOP = {"the", "a", "an", "and", "or", "i", "my", "is", "it", "to", "of", "for", "in", "on", "me", "you", "your",
        "have", "has", "was", "be", "this", "that", "with", "but", "not", "can", "please", "ich", "und", "die", "der",
        "das", "ist", "nicht", "mein", "meine", "sie", "es", "ein", "eine", "mir", "den", "dem", "bitte", "noch",
        "aus", "mit", "von", "zu", "auf", "für", "sich"}


class Embedder(Protocol):
    name: str

    def embed(self, texts: list[str]) -> np.ndarray: ...


def fastembed_available() -> bool:
    return importlib.util.find_spec("fastembed") is not None


class FastEmbedder:
    def __init__(self, model: str):
        from fastembed import TextEmbedding

        self.name = model
        self._model = TextEmbedding(model_name=model)

    def embed(self, texts: list[str]) -> np.ndarray:
        return np.array(list(self._model.embed(texts)), dtype=np.float32)


def tokens(text: str) -> list[str]:
    words = re.findall(r"[a-zäöüß0-9]+", text.lower())
    return [w for w in words if w not in STOP and len(w) > 2]


class KeywordIndex:
    """TF-IDF cosine similarity: no model, no download, works everywhere."""

    name = "keyword-tfidf"

    def __init__(self, docs: dict[int, str]):
        self.ids = list(docs)
        counts = [Counter(tokens(docs[i])) for i in self.ids]
        df = Counter(w for c in counts for w in c)
        n = max(len(counts), 1)
        self.idf = {w: math.log(1 + n / d) for w, d in df.items()}
        self.vectors = [self._vector(c) for c in counts]

    def _vector(self, counts: Counter) -> dict[str, float]:
        vec = {w: (1 + math.log(c)) * self.idf.get(w, 0.0) for w, c in counts.items()}
        norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
        return {w: v / norm for w, v in vec.items()}

    def search(self, text: str, k: int = 5, exclude: int | None = None) -> list[tuple[int, float]]:
        query = self._vector(Counter(tokens(text)))
        scores = [(doc_id, sum(query.get(w, 0.0) * v for w, v in vec.items()))
                  for doc_id, vec in zip(self.ids, self.vectors, strict=True) if doc_id != exclude]
        return sorted([s for s in scores if s[1] > 0], key=lambda s: (-s[1], s[0]))[:k]


def cosine_top(query: np.ndarray, matrix: np.ndarray, ids: list[int], k: int = 5,
               exclude: int | None = None) -> list[tuple[int, float]]:
    if not len(ids):
        return []
    norms = np.linalg.norm(matrix, axis=1) * (np.linalg.norm(query) or 1.0)
    scores = matrix @ query / np.where(norms == 0, 1.0, norms)
    ranked = sorted(((i, float(s)) for i, s in zip(ids, scores, strict=True) if i != exclude),
                    key=lambda t: (-t[1], t[0]))
    return ranked[:k]
