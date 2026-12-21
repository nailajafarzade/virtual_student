"""Small local RAG module.

Embeds knowledge chunks once, stores them with numpy, and retrieves the top-2
most similar chunks for a query using cosine similarity. Ollama
``nomic-embed-text`` is used when reachable; otherwise a TF-IDF bag-of-words
cosine is used. The method used is logged for every call.

Everything is local: no paid APIs, no API keys, no heavy vector database.
"""

from __future__ import annotations

import json
import logging
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
import requests

from app.config import settings

logger = logging.getLogger(__name__)

KNOWLEDGE_DIR = Path(__file__).resolve().parent.parent / "knowledge"

_WORD_RE = re.compile(r"[a-z']+")


def _normalize(text: str) -> str:
    return text.strip().lower()


def _tokenize(text: str) -> List[str]:
    return [w for w in _WORD_RE.findall(_normalize(text)) if w]


def _cosine_numpy(a: np.ndarray, b: np.ndarray) -> float:
    na = float(np.linalg.norm(a))
    nb = float(np.linalg.norm(b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return float(np.dot(a, b) / (na * nb))


def _tfidf_matrix(texts: List[str]) -> Tuple[np.ndarray, List[str]]:
    """Simple TF-IDF matrix over ``texts``. Returns (matrix, vocab)."""
    token_lists = [_tokenize(t) for t in texts]
    vocab: List[str] = []
    seen: set = set()
    for tokens in token_lists:
        for term in tokens:
            if term not in seen:
                seen.add(term)
                vocab.append(term)
    n_docs = len(token_lists)
    df = {term: sum(1 for tokens in token_lists if term in tokens) for term in vocab}
    idf = {term: math.log(n_docs / df[term]) + 1.0 for term in vocab}
    index = {term: i for i, term in enumerate(vocab)}
    matrix = np.zeros((n_docs, len(vocab)), dtype=float)
    for i, tokens in enumerate(token_lists):
        counts: Dict[str, int] = {}
        for term in tokens:
            counts[term] = counts.get(term, 0) + 1
        for term, count in counts.items():
            tf = count / len(tokens) if tokens else 0.0
            matrix[i, index[term]] = tf * idf[term]
    return matrix, vocab


def _tfidf_vectors(texts: List[str], vocab: List[str]) -> np.ndarray:
    """TF-IDF vectors for ``texts`` using a fixed ``vocab`` (no new terms)."""
    token_lists = [_tokenize(t) for t in texts]
    n_docs = len(token_lists)
    idf = {
        term: math.log(n_docs / max(1, sum(1 for tokens in token_lists if term in tokens))) + 1.0
        for term in vocab
    }
    index = {term: i for i, term in enumerate(vocab)}
    matrix = np.zeros((n_docs, len(vocab)), dtype=float)
    for i, tokens in enumerate(token_lists):
        counts: Dict[str, int] = {}
        for term in tokens:
            counts[term] = counts.get(term, 0) + 1
        for term, count in counts.items():
            if term in index:
                tf = count / len(tokens) if tokens else 0.0
                matrix[i, index[term]] = tf * idf[term]
    return matrix


def _ollama_embed(texts: List[str]) -> Optional[np.ndarray]:
    """Embed a list of texts via Ollama /api/embed (nomic-embed-text)."""
    try:
        response = requests.post(
            f"{settings.ollama_base_url}/api/embed",
            json={"model": "nomic-embed-text", "input": texts},
            timeout=settings.ollama_timeout_seconds,
        )
        if response.status_code != 200:
            return None
        data = response.json()
        embeddings = data.get("embeddings")
        if not embeddings:
            return None
        return np.array([list(map(float, emb)) for emb in embeddings], dtype=float)
    except requests.exceptions.RequestException:
        return None


@dataclass
class Chunk:
    id: str
    text: str
    topic: str = ""


class KnowledgeBase:
    """In-memory vector store over knowledge chunks (numpy + cosine)."""

    def __init__(self, chunks: Sequence[Chunk]) -> None:
        self.chunks: List[Chunk] = list(chunks)
        self._embeddings: Optional[np.ndarray] = None
        self._vocab: Optional[List[str]] = None
        self._method: Optional[str] = None

    @classmethod
    def from_dir(cls, knowledge_dir: Path = KNOWLEDGE_DIR) -> "KnowledgeBase":
        chunks: List[Chunk] = []
        for path in sorted(knowledge_dir.glob("*.json")):
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            for item in data:
                chunks.append(
                    Chunk(id=item["id"], text=item["text"], topic=item.get("topic", ""))
                )
        return cls(chunks)

    def embed_once(self) -> str:
        """Embed all chunks once. Returns the method used ('ollama_embedding' or 'tfidf')."""
        texts = [c.text for c in self.chunks]
        embeddings = _ollama_embed(texts)
        if embeddings is not None:
            self._embeddings = embeddings
            self._method = "ollama_embedding"
            logger.info("rag embedded %d chunks with ollama_embedding", len(self.chunks))
            return self._method
        matrix, vocab = _tfidf_matrix(texts)
        self._vocab = vocab
        norms = np.linalg.norm(matrix, axis=1, keepdims=True)
        norms[norms == 0.0] = 1.0
        self._embeddings = matrix / norms
        self._method = "tfidf"
        logger.info("rag embedded %d chunks with tfidf", len(self.chunks))
        return self._method

    def _embed_query(self, text: str, method: str) -> np.ndarray:
        if method == "ollama_embedding":
            emb = _ollama_embed([text])
            if emb is not None:
                return emb[0]
            method = "tfidf"
        assert self._vocab is not None
        q_vec = _tfidf_vectors([text], self._vocab)[0]
        norm = float(np.linalg.norm(q_vec))
        if norm == 0.0:
            norm = 1.0
        return q_vec / norm

    def retrieve(self, query: str, top_k: int = 2) -> List[Tuple[Chunk, float, str]]:
        """Retrieve top-k chunks for ``query``.

        Returns a list of (chunk, score, method). Logs the retrieved chunk ids
        and the embedding method used.
        """
        if not self.chunks:
            return []
        if self._embeddings is None:
            self.embed_once()
        method = self._method or "tfidf"
        q_vec = self._embed_query(query, method)
        sims = [float(np.dot(q_vec, row)) for row in self._embeddings]
        ranked = sorted(range(len(sims)), key=lambda i: sims[i], reverse=True)[:top_k]
        results = [(self.chunks[i], sims[i], method) for i in ranked]
        ids = [chunk.id for chunk, _, _ in results]
        logger.info("rag retrieve query=%r top_k=%s chunk_ids=%s method=%s", query, top_k, ids, method)
        return results

