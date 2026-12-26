"""Unit tests for synthetic policy documents and local RAG retriever (no LLM calls)."""

from __future__ import annotations

from pathlib import Path

from support_system.rag.policy_retriever import (
    EmbeddingRetriever,
    KeywordRetriever,
    load_policy_chunks,
)
from support_system.rules.refund_rules import EXCLUDED_CATEGORIES

POLICIES_DIR = Path("policies")


def test_all_policy_docs_are_labelled_synthetic() -> None:
    files = sorted(POLICIES_DIR.glob("*.md"))
    assert 5 <= len(files) <= 7
    for path in files:
        text = path.read_text(encoding="utf-8")
        assert "SYNTHETIC DEMO POLICY" in text, f"Missing synthetic label in {path.name}"


def test_policy_docs_match_code_refund_rules() -> None:
    combined = "\n".join(p.read_text(encoding="utf-8") for p in POLICIES_DIR.glob("*.md"))
    assert "30 calendar days" in combined
    assert "INR 5,000" in combined
    assert "DEMO_TODAY" in combined
    assert "BRL_TO_INR_RATE" in combined
    assert "missing_category" in combined
    assert "damage_freight_claim" in combined
    assert "approve_without_freight" in combined
    assert "already_rejected_appeal_only" in combined
    for cat in EXCLUDED_CATEGORIES:
        assert cat in combined, f"Excluded category '{cat}' missing from policy docs"


def test_keyword_retriever_returns_citations_and_rejects_unknown() -> None:
    chunks = load_policy_chunks(POLICIES_DIR)
    assert len(chunks) >= 15

    retriever = KeywordRetriever(chunks, min_score=0.22, top_k=3)

    hit = retriever.retrieve("What is the 30 day return window for delivered orders?")
    assert hit.found
    assert any(c.chunk.doc_id == "01-returns.md" for c in hit.chunks)
    assert "§" in hit.chunks[0].chunk.citation

    excl = retriever.retrieve("Are watches_gifts excluded?")
    assert excl.found
    assert any(c.chunk.doc_id == "01-returns.md" for c in excl.chunks)

    unknown = retriever.retrieve("What is your Black Friday coupon discount code?")
    assert not unknown.found
    assert unknown.chunks == ()


def test_embedding_retriever_hits_paraphrase_and_rejects_unanswerable() -> None:
    chunks = load_policy_chunks(POLICIES_DIR)
    retriever = EmbeddingRetriever(chunks, min_score=0.62, top_k=3)

    hit = retriever.retrieve("What is the deadline after delivery to ask for my money back?")
    assert hit.found
    assert any(c.chunk.doc_id == "01-returns.md" for c in hit.chunks)
    assert "§" in hit.chunks[0].chunk.citation

    unanswerable = retriever.retrieve("Do you offer a 2-year electronics warranty?")
    assert not unanswerable.found
    assert unanswerable.chunks == ()


def test_embedding_retriever_top5_covers_two_topic_return_and_exclusions() -> None:
    chunks = load_policy_chunks(POLICIES_DIR)
    retriever = EmbeddingRetriever(chunks, min_score=0.62, top_k=5)

    res = retriever.retrieve(
        "What is the return window for delivered orders, and which categories are excluded?"
    )
    assert res.found
    citations = {c.chunk.citation for c in res.chunks}
    assert "01-returns.md § 1. Return Window" in citations
    assert "01-returns.md § 3. Excluded Categories" in citations
