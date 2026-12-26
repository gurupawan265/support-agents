"""Phase 3 task 5 benchmark: compare keyword vs. local embedding RAG on 24 questions.

Zero LLM calls. Reports real hit rate on 18 answerable questions, true-negative
rate on 6 unanswerable questions, and average query latency.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from support_system.rag.policy_retriever import (
    EmbeddingRetriever,
    KeywordRetriever,
    load_policy_chunks,
)

# (question, expected_doc_id_or_None_if_unanswerable)
EVAL_QUESTIONS: list[tuple[str, str | None]] = [
    # Answerable (18) — mix of exact and paraphrased queries
    ("How many days do I have to return an item?", "01-returns.md"),
    ("What is the deadline after delivery to ask for my money back?", "01-returns.md"),
    ("Can I return perfume or makeup?", "01-returns.md"),
    ("Are watches_gifts excluded from refunds?", "01-returns.md"),
    ("What happens if a product has no category listed?", "01-returns.md"),
    ("Can I check someone else's order with my account?", "01-returns.md"),
    ("Can I get a refund for just one item in a multi-item order?", "02-refunds.md"),
    ("Is shipping included in a normal refund?", "02-refunds.md"),
    ("How do you convert Brazilian Reais BRL to Indian Rupees INR?", "02-refunds.md"),
    ("When does a refund get auto-approved versus needing a person?", "02-refunds.md"),
    ("Why did I have to click Confirm before my refund was saved?", "02-refunds.md"),
    ("Can I ask for a refund again after it was already rejected?", "02-refunds.md"),
    ("My item arrived broken — do I automatically get shipping back?", "03-damaged-items.md"),
    ("What is approve_without_freight?", "03-damaged-items.md"),
    ("What are the three reasons a refund pauses for human review?", "04-human-review-and-appeals.md"),
    ("How do I appeal a rejected refund decision?", "04-human-review-and-appeals.md"),
    ("My package is still in transit and seems lost, what should I do?", "05-shipping.md"),
    ("Can I get an automatic refund for a canceled or processing order?", "06-cancellations.md"),
    # Unanswerable (6) — NOT covered by approved synthetic policy docs
    ("Do you offer a 2-year electronics warranty?", None),
    ("Can I buy a gift card for my friend?", None),
    ("How do I earn loyalty reward points?", None),
    ("Do you ship internationally to Europe and handle customs duties?", None),
    ("How do I reset my account password?", None),
    ("What is your holiday Black Friday discount code?", None),
]


# Held-out evaluation set (12 new questions: 6 answerable, 6 unanswerable)
HELDOUT_QUESTIONS: list[tuple[str, str | None]] = [
    # Answerable (6)
    ("Which product categories are completely excluded from returns?", "01-returns.md"),
    ("If my total order refunds reach INR 5,200, is it auto-approved?", "02-refunds.md"),
    ("Do I get a separate refund preview before anything is saved?", "02-refunds.md"),
    ("Can a human approver change their decision after rejecting a refund?", "04-human-review-and-appeals.md"),
    ("What timestamps can I see when tracking my order?", "05-shipping.md"),
    ("If I want to talk to a real person, how does escalation work?", "06-cancellations.md"),
    # Unanswerable (6) — NOT covered by approved synthetic policies
    ("How many days does a bank refund take to appear on my credit card?", None),
    ("Do you charge a restocking fee for opened boxes?", None),
    ("Can I cancel my order within 2 hours of placing it?", None),
    ("What is the minimum cart value for free shipping?", None),
    ("Do you allow product exchanges for a different size or color?", None),
    ("Is cash on delivery supported in my pincode?", None),
]


def _eval(retriever, name: str, questions: list[tuple[str, str | None]]) -> dict:
    ans_total = 0
    ans_hits_top1 = 0
    ans_hits_top3 = 0
    unans_total = 0
    unans_correct_reject = 0
    latencies_ms = []
    details = []

    for q, expected in questions:
        t0 = time.perf_counter()
        res = retriever.retrieve(q)
        latencies_ms.append((time.perf_counter() - t0) * 1000)

        top_docs = [c.chunk.doc_id for c in res.chunks]
        if expected is not None:
            ans_total += 1
            hit1 = res.found and len(top_docs) > 0 and top_docs[0] == expected
            hit3 = res.found and expected in top_docs
            ans_hits_top1 += int(hit1)
            ans_hits_top3 += int(hit3)
            ok = hit3
        else:
            unans_total += 1
            ok = not res.found
            unans_correct_reject += int(ok)

        details.append(
            {
                "question": q,
                "expected": expected,
                "found": res.found,
                "best_score": res.best_score,
                "top_docs": top_docs,
                "ok": ok,
            }
        )

    return {
        "method": name,
        "answerable_top1_hit_rate": f"{ans_hits_top1}/{ans_total} ({round(100*ans_hits_top1/ans_total, 1)}%)",
        "answerable_top3_hit_rate": f"{ans_hits_top3}/{ans_total} ({round(100*ans_hits_top3/ans_total, 1)}%)",
        "unanswerable_correct_reject": f"{unans_correct_reject}/{unans_total} ({round(100*unans_correct_reject/unans_total, 1)}%)",
        "avg_latency_ms": round(sum(latencies_ms) / len(latencies_ms), 2),
        "failures": [d for d in details if not d["ok"]],
    }


TWO_TOPIC_QUESTIONS: list[tuple[str, tuple[str, str]]] = [
    (
        "What is the return window for delivered orders, and which categories are excluded?",
        ("01-returns.md § 1. Return Window", "01-returns.md § 3. Excluded Categories"),
    ),
    (
        "Are partial refunds allowed, and what is the cumulative INR 5,000 threshold?",
        (
            "02-refunds.md § 1. Partial Refunds and Shipping Fees",
            "02-refunds.md § 3. Auto-Approval and Cumulative INR 5,000 Threshold",
        ),
    ),
    (
        "What happens if a damaged item requests freight, and what can an approver choose?",
        (
            "03-damaged-items.md § 2. Freight Charges on Damage Claims",
            "03-damaged-items.md § 3. Possible Approver Outcomes",
        ),
    ),
    (
        "When is human approval required, and how do I appeal if rejected?",
        (
            "04-human-review-and-appeals.md § 1. When Human Approval Is Required",
            "04-human-review-and-appeals.md § 3. Rejections and Appeals",
        ),
    ),
]


def _eval_two_topic(retriever) -> dict:
    both_hits = 0
    details = []
    for q, required in TWO_TOPIC_QUESTIONS:
        res = retriever.retrieve(q)
        got = {c.chunk.citation for c in res.chunks}
        ok = res.found and all(r in got for r in required)
        both_hits += int(ok)
        details.append(
            {
                "question": q,
                "required": list(required),
                "missing": [r for r in required if r not in got],
                "ok": ok,
            }
        )
    return {
        "both_citations_hit_rate": f"{both_hits}/{len(TWO_TOPIC_QUESTIONS)} ({round(100*both_hits/len(TWO_TOPIC_QUESTIONS), 1)}%)",
        "details": details,
    }


def main() -> int:
    chunks = load_policy_chunks(Path("policies"))
    kw = KeywordRetriever(chunks, min_score=0.22, top_k=5)
    emb = EmbeddingRetriever(chunks, min_score=0.62, top_k=5)

    report = {
        "num_chunks": len(chunks),
        "top_k": 5,
        "original_24": {
            "keyword": _eval(kw, "keyword", EVAL_QUESTIONS),
            "embedding": _eval(emb, "fastembed:BAAI/bge-small-en-v1.5", EVAL_QUESTIONS),
        },
        "heldout_12": {
            "keyword": _eval(kw, "keyword", HELDOUT_QUESTIONS),
            "embedding": _eval(emb, "fastembed:BAAI/bge-small-en-v1.5", HELDOUT_QUESTIONS),
        },
        "two_topic_4": {
            "keyword": _eval_two_topic(kw),
            "embedding": _eval_two_topic(emb),
        },
    }
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
