"""Local policy document chunking and retrieval (keyword vs. local embedding).

Parses `policies/*.md` into section-level chunks with citations.
Zero LLM calls. Both retrievers return `RetrievalResult(found=False, chunks=[])`
when the best score falls below their configured threshold.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

DEFAULT_POLICIES_DIR = Path("policies")
DEFAULT_EMBEDDING_MODEL = "BAAI/bge-small-en-v1.5"

_STOPWORDS = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "but", "by", "can", "do",
        "does", "for", "from", "get", "have", "how", "i", "if", "in", "is",
        "it", "me", "my", "no", "not", "of", "on", "or", "our", "so", "that",
        "the", "their", "them", "then", "there", "these", "this", "to", "us",
        "was", "we", "what", "when", "where", "which", "who", "will", "with",
        "you", "your", "any", "only", "may", "also", "been", "being", "about",
    }
)


@dataclass(frozen=True)
class PolicyChunk:
    """Single policy section chunk with citation metadata."""

    doc_id: str
    doc_title: str
    section: str
    text: str

    @property
    def citation(self) -> str:
        return f"{self.doc_id} § {self.section}"

    @property
    def searchable_text(self) -> str:
        return f"{self.doc_title} {self.section} {self.text}"


@dataclass(frozen=True)
class RetrievedChunk:
    """Chunk paired with similarity score."""

    chunk: PolicyChunk
    score: float


@dataclass(frozen=True)
class RetrievalResult:
    """Structured retrieval outcome with explicit `found` flag."""

    found: bool
    chunks: tuple[RetrievedChunk, ...]
    best_score: float
    method: str


def load_policy_chunks(policies_dir: Path = DEFAULT_POLICIES_DIR) -> list[PolicyChunk]:
    """Parse all markdown files in `policies_dir` into `##` section chunks."""
    chunks: list[PolicyChunk] = []
    for path in sorted(policies_dir.glob("*.md")):
        raw = path.read_text(encoding="utf-8")
        lines = raw.splitlines()
        doc_title = path.stem
        current_section = "Overview"
        buffer: list[str] = []

        def _flush() -> None:
            body = "\n".join(buffer).strip()
            if body and not body.startswith("> **Label:"):
                chunks.append(
                    PolicyChunk(
                        doc_id=path.name,
                        doc_title=doc_title,
                        section=current_section,
                        text=body,
                    )
                )

        for line in lines:
            if line.startswith("# "):
                doc_title = line[2:].strip()
            elif line.startswith("## "):
                _flush()
                current_section = line[3:].strip()
                buffer = []
            elif line.startswith("> **Label:"):
                continue
            else:
                buffer.append(line)
        _flush()
    return chunks


def _tokenize(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9_]+", text.lower())
    out: list[str] = []
    for w in words:
        if w in _STOPWORDS or len(w) <= 1:
            continue
        # Tiny suffix trim for basic plural/ing matching without heavy deps.
        if len(w) > 4 and w.endswith("ing"):
            w = w[:-3]
        elif len(w) > 3 and w.endswith("es"):
            w = w[:-2]
        elif len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        out.append(w)
    return out


class KeywordRetriever:
    """BM25-style IDF-weighted keyword retriever with score threshold for no-answer detection."""

    def __init__(
        self,
        chunks: Sequence[PolicyChunk],
        *,
        min_score: float = 0.22,
        top_k: int = 3,
    ) -> None:
        self.chunks = list(chunks)
        self.min_score = min_score
        self.top_k = top_k
        self._doc_tokens = [_tokenize(c.searchable_text) for c in self.chunks]
        self._doc_tfs = [Counter(toks) for toks in self._doc_tokens]
        self._n = len(self.chunks)
        df: Counter[str] = Counter()
        for tf in self._doc_tfs:
            for term in tf:
                df[term] += 1
        self._idf = {
            term: math.log((self._n + 1) / (count + 1)) + 1.0
            for term, count in df.items()
        }

    def retrieve(self, query: str) -> RetrievalResult:
        q_tokens = _tokenize(query)
        if not q_tokens or not self.chunks:
            return RetrievalResult(found=False, chunks=(), best_score=0.0, method="keyword")

        q_weights = {t: self._idf.get(t, 0.0) for t in set(q_tokens)}
        denom = sum(q_weights.values()) or 1.0

        scored: list[RetrievedChunk] = []
        for chunk, tf in zip(self.chunks, self._doc_tfs):
            matched_weight = sum(w for t, w in q_weights.items() if t in tf and w > 0.0)
            score = round(matched_weight / denom, 4)
            if score > 0.0:
                scored.append(RetrievedChunk(chunk=chunk, score=score))

        scored.sort(key=lambda rc: rc.score, reverse=True)
        best = scored[0].score if scored else 0.0
        if best < self.min_score:
            return RetrievalResult(found=False, chunks=(), best_score=best, method="keyword")
        return RetrievalResult(
            found=True,
            chunks=tuple(scored[: self.top_k]),
            best_score=best,
            method="keyword",
        )


class EmbeddingRetriever:
    """Free local ONNX embedding retriever (`fastembed`, `BAAI/bge-small-en-v1.5`)."""

    def __init__(
        self,
        chunks: Sequence[PolicyChunk],
        *,
        model_name: str = DEFAULT_EMBEDDING_MODEL,
        min_score: float = 0.62,
        top_k: int = 3,
    ) -> None:
        from fastembed import TextEmbedding

        self.chunks = list(chunks)
        self.model_name = model_name
        self.min_score = min_score
        self.top_k = top_k
        self._model = TextEmbedding(model_name=model_name)
        texts = [c.searchable_text for c in self.chunks]
        self._doc_vecs = [self._normalize(v) for v in self._model.embed(texts)]

    @staticmethod
    def _normalize(vec: Sequence[float]) -> list[float]:
        norm = math.sqrt(sum(float(x) * float(x) for x in vec)) or 1.0
        return [float(x) / norm for x in vec]

    def retrieve(self, query: str) -> RetrievalResult:
        if not query.strip() or not self.chunks:
            return RetrievalResult(found=False, chunks=(), best_score=0.0, method="embedding")
        q_vec = self._normalize(next(iter(self._model.embed([query]))))
        scored = [
            RetrievedChunk(
                chunk=chunk,
                score=round(sum(a * b for a, b in zip(q_vec, d_vec)), 4),
            )
            for chunk, d_vec in zip(self.chunks, self._doc_vecs)
        ]
        scored.sort(key=lambda rc: rc.score, reverse=True)
        best = scored[0].score if scored else 0.0
        if best < self.min_score:
            return RetrievalResult(found=False, chunks=(), best_score=best, method="embedding")
        return RetrievalResult(
            found=True,
            chunks=tuple(scored[: self.top_k]),
            best_score=best,
            method="embedding",
        )
