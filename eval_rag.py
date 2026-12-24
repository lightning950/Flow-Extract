"""
Retrieval & tool-routing evaluation for 'Ask your invoices'.
16 retrieval queries grounded in the real invoices in samples/ + output/,
plus 5 numeric/analytics routing checks via chat.ask_invoices().

Run: python eval_rag.py [--skip-chat]
"""

from __future__ import annotations

import argparse
from typing import Any

import chat
import rag
from ui_logic import filter_valid_results, load_results

# Built strictly from the 11 real invoices in samples/ & output/
RETRIEVAL_EVAL_SET: list[tuple[str, str]] = [
    ("Sportneer pull up bar strength training", "DOC-0002"),
    ("SanDisk Cruzer Blade 64GB USB flash drive 5Y warranty", "DOC-0003"),
    ("Halonix 10 Watts B22d LED bulb tube light", "DOC-0004"),
    ("Solimo wall mounted plastic bathroom mirror cabinet", "DOC-0005"),
    ("CIPLA PLAST Rich Look bathroom cabinet with mirror", "DOC-0001"),
    ("Ladiosa nylon travel organizer packing cubes 7pcs", "DOC-0007"),
    ("OnePlus Bullets Wireless Z3 neckband 12.4mm drivers", "DOC-0008"),
    ("BLUE TYGA sunscreen jacket UPF 50+ charcoal grey", "DOC-0009"),
    ("Dot & Key Lime Rush swim sports sunscreen SPF 50+", "DOC-0010"),
    ("Fashnex neoprene waist belt for tummy exercise", "DOC-0011"),
    ("shoe crease protector anti-wrinkle toe box pack of 2", "DOC-0012"),
    ("HSN 85183090 audio neckband", "DOC-0008"),
    ("HSN 95069190 pull up bar", "DOC-0002"),
    ("HSN 33049930 water resistant sunscreen", "DOC-0010"),
    ("invoice number PNQ3-2642139", "DOC-0001"),
    ("invoice number XPZN-4183", "DOC-0009"),
]

NUMERIC_ROUTING_QUESTIONS: list[str] = [
    "Total spend by category",
    "How much tax did we pay in INR?",
    "Which invoices still need review?",
    "What is the total spend for COCOBLU RETAIL LIMITED?",
    "How many invoices are in INR?",
]

ANALYTICS_TOOLS = {"get_spend_summary", "get_tax_summary", "list_exceptions", "find_invoices"}

EXHAUSTIVE_EVAL_SET: list[tuple[str, set[str]]] = [
    (
        "all invoices billed to shivraj",
        {"DOC-0001", "DOC-0002", "DOC-0003", "DOC-0004", "DOC-0005", "DOC-0007", "DOC-0008", "DOC-0009", "DOC-0010", "DOC-0011", "DOC-0012"},
    ),
    ("list every invoice from clicktech", {"DOC-0001", "DOC-0003", "DOC-0005"}),
    ("which invoices mention sunscreen", {"DOC-0009", "DOC-0010"}),
    ("every invoice with bathroom cabinet", {"DOC-0001", "DOC-0005"}),
]


def run_retrieval_eval() -> tuple[int, int, int]:
    results = load_results()
    indexed_count = rag.build_index_from_results(results)
    print(f"Indexed {indexed_count} valid invoices into {rag.DEFAULT_PERSIST_DIR}")

    hit1 = 0
    hit3 = 0
    misses: list[dict[str, Any]] = []

    for query, expected_doc_id in RETRIEVAL_EVAL_SET:
        hits = rag.search_invoice_text(query, k=3)
        got_ids = [h["document_id"] for h in hits]
        if got_ids and got_ids[0] == expected_doc_id:
            hit1 += 1
        if expected_doc_id in got_ids[:3]:
            hit3 += 1
        else:
            misses.append({"query": query, "expected": expected_doc_id, "got": got_ids})

    total = len(RETRIEVAL_EVAL_SET)
    print(f"\n=== Retrieval Eval ({total} queries) ===")
    print(f"hit@1: {hit1}/{total} ({hit1 / total * 100:.1f}%)")
    print(f"hit@3: {hit3}/{total} ({hit3 / total * 100:.1f}%)")
    if misses:
        print("\nMisses:")
        for m in misses:
            print(f"  - Query: '{m['query']}' | Expected: {m['expected']} | Got: {m['got']}")
    else:
        print("Misses: none")
    return hit1, hit3, total


def run_routing_eval() -> None:
    print(f"\n=== Numeric Tool-Routing Eval ({len(NUMERIC_ROUTING_QUESTIONS)} questions) ===")
    routed_to_analytics = 0
    for q in NUMERIC_ROUTING_QUESTIONS:
        try:
            res = chat.ask_invoices(q)
            tools = [tc["name"] for tc in res.get("tool_calls", [])]
            used_analytics = any(t in ANALYTICS_TOOLS for t in tools)
            used_rag = "search_invoice_text" in tools
            if used_analytics and not used_rag:
                routed_to_analytics += 1
            print(f"  Q: '{q}' -> tools={tools} | analytics_only={used_analytics and not used_rag}")
        except Exception as e:
            print(f"  Q: '{q}' -> ERROR: {e}")

    print(f"Analytics routing: {routed_to_analytics}/{len(NUMERIC_ROUTING_QUESTIONS)}")


def run_exhaustive_eval() -> None:
    print(f"\n=== Exhaustive Answer Eval ({len(EXHAUSTIVE_EVAL_SET)} questions) ===")
    precisions: list[float] = []
    recalls: list[float] = []
    for q, expected in EXHAUSTIVE_EVAL_SET:
        try:
            res = chat.ask_invoices(q)
            row_ids = {r["document_id"] for r in res.get("rows", []) if r.get("document_id")}
            got = row_ids if row_ids else set(res.get("sources", []))
            tp = len(got & expected)
            prec = tp / len(got) if got else 0.0
            rec = tp / len(expected) if expected else 1.0
            precisions.append(prec)
            recalls.append(rec)
            tools = [tc["name"] for tc in res.get("tool_calls", [])]
            print(f"  Q: '{q}' -> tools={tools} | precision={prec:.2f} ({tp}/{len(got)}) | recall={rec:.2f} ({tp}/{len(expected)})")
        except Exception as e:
            print(f"  Q: '{q}' -> ERROR: {e}")

    if precisions:
        avg_p = sum(precisions) / len(precisions)
        avg_r = sum(recalls) / len(recalls)
        print(f"Average precision: {avg_p:.2f} | Average recall: {avg_r:.2f}")


def run_compound_eval() -> None:
    """
    Run 3 compound multi-part questions and verify key numbers independently computed
    from filter_valid_results(load_results()), printing pass/fail and latency per question.
    """
    valid = filter_valid_results(load_results())

    clicktech_it_gst = round(
        sum(
            (res.invoice.tax or 0.0)
            for _, _, res in valid
            if "clicktech" in (res.invoice.vendor_name or "").lower()
            and (getattr(res.invoice, "gl_category", None) or "Other") == "IT Hardware"
        ),
        2,
    )
    non_it_gst = round(
        sum(
            (res.invoice.tax or 0.0)
            for _, _, res in valid
            if (getattr(res.invoice, "gl_category", None) or "Other") != "IT Hardware"
        ),
        2,
    )
    cocoblu_total = round(
        sum(
            (res.invoice.total or 0.0)
            for _, _, res in valid
            if "cocoblu" in (res.invoice.vendor_name or "").lower()
        ),
        2,
    )
    total_cgst = round(sum((res.invoice.cgst or 0.0) for _, _, res in valid), 2)
    total_igst = round(sum((res.invoice.igst or 0.0) for _, _, res in valid), 2)

    compound_cases = [
        (
            "Compare the total GST charged across all IT Hardware invoices from Clicktech against the total GST on non-IT Hardware invoices. Show the exact CGST + SGST vs. IGST breakdown by document ID, check whether any invoice has a discrepancy between the sum of its line items and the final total, and tell me which billing address incurred the highest total spend.",
            [f"{clicktech_it_gst:.2f}", f"{non_it_gst:.2f}"],
        ),
        (
            "Give me the total spend for COCOBLU RETAIL LIMITED, check if any valid invoice has a line-item total mismatch, and list the CGST and IGST totals across all valid invoices.",
            [f"{cocoblu_total:,.2f}".replace(",", ""), f"{total_cgst:.2f}", f"{total_igst:.2f}"],
        ),
        (
            "Show the GST breakdown by GL category, identify any GST mismatches or review exceptions, and summarize which invoices mention sunscreen.",
            ["DOC-0009", "DOC-0010"],
        ),
    ]

    print(f"\n=== Compound Multi-Part Eval ({len(compound_cases)} questions) ===")
    passed = 0
    for idx, (q, expected_tokens) in enumerate(compound_cases, 1):
        try:
            res = chat.ask_invoices(q)
            ans = res.get("answer", "")
            ans_flat = ans.replace(",", "")
            all_found = all(tok.replace(",", "") in ans_flat for tok in expected_tokens)
            ok = bool(res.get("complete")) and all_found
            if ok:
                passed += 1
            status = "PASS" if ok else "FAIL"
            latency_ms = res.get("total_ms", 0)
            tools = [tc["name"] for tc in res.get("tool_calls", [])]
            print(
                f"  [{status}] Q{idx} ({latency_ms:.0f}ms, complete={res.get('complete')}, tools={tools}) "
                f"| expected={expected_tokens}"
            )
        except Exception as e:
            print(f"  [FAIL] Q{idx} ERROR: {e}")

    print(f"Compound eval: {passed}/{len(compound_cases)} passed")


def run_audit_eval() -> None:
    """
    Evaluate the full AP audit question using run_ap_audit, verifying single-tool routing,
    independent totals from valid invoices, and latency.
    """
    valid = filter_valid_results(load_results())
    expected_count = len(valid)
    expected_spend = round(sum((res.invoice.total or 0.0) for _, _, res in valid), 2)
    expected_tax = round(sum((res.invoice.tax or 0.0) for _, _, res in valid), 2)

    q = (
        "Run a full AP audit of all invoices: summarize vendors, monthly spend, "
        "GST breakdown, marketplace fees, anomalies, GL categories, and what cannot be determined."
    )
    print("\n=== Full AP Audit Eval (1 question) ===")
    try:
        res = chat.ask_invoices(q)
        tools = [tc["name"] for tc in res.get("tool_calls", [])]
        ans_flat = res.get("answer", "").replace(",", "")
        has_count = str(expected_count) in ans_flat
        has_spend_or_tax = (f"{expected_spend:.2f}" in ans_flat) or (f"{expected_tax:.2f}" in ans_flat)
        ok = (
            bool(res.get("complete"))
            and tools == ["run_ap_audit"]
            and has_count
            and has_spend_or_tax
        )
        status = "PASS" if ok else "FAIL"
        print(
            f"  [{status}] Audit ({res.get('total_ms', 0):.0f}ms, tools={tools}, "
            f"outcome={((res.get('outcome') or {}).get('type'))}) | "
            f"expected count={expected_count}, spend={expected_spend:.2f}, tax={expected_tax:.2f}"
        )
    except Exception as e:
        print(f"  [FAIL] Audit ERROR: {e}")


def run_sorted_list_eval() -> None:
    """
    Evaluate sorted-list routing and exact Python-computed row order against filter_valid_results().
    """
    valid = filter_valid_results(load_results())
    expected_sorted = sorted(
        valid,
        key=lambda item: (-(item[2].invoice.total or 0.0), item[2].document_id or ""),
    )
    expected_ids = [item[2].document_id for item in expected_sorted]

    q = "list all invoices sorted descending by total with subtotal and tax breakdown"
    print("\n=== Sorted List Eval (1 question) ===")
    try:
        res = chat.ask_invoices(q)
        tools = [tc["name"] for tc in res.get("tool_calls", [])]
        got_ids = [r.get("document_id") for r in (res.get("rows") or [])]
        ok = bool(res.get("complete")) and tools == ["find_invoices"] and got_ids == expected_ids
        status = "PASS" if ok else "FAIL"
        print(
            f"  [{status}] Sorted list ({res.get('total_ms', 0):.0f}ms, tools={tools}, "
            f"order_match={got_ids == expected_ids})"
        )
    except Exception as e:
        print(f"  [FAIL] Sorted list ERROR: {e}")


def run_embedder_comparison() -> None:
    """
    Compare LocalMiniLM (384d) and GeminiEmbedder (gemini-embedding-001, 768d)
    over the 16 retrieval queries using exact cosine similarity on split chunks.
    """
    import math
    from embedder import get_embedder
    from ui_logic import filter_valid_results

    def _cos(a: list[float], b: list[float]) -> float:
        dot = sum(x * y for x, y in zip(a, b))
        na = math.sqrt(sum(x * x for x in a))
        nb = math.sqrt(sum(y * y for y in b))
        return dot / (na * nb) if na and nb else -1.0

    valid = filter_valid_results(load_results())
    doc_chunks: list[tuple[str, str]] = []
    for sp, jp, res in valid:
        did = getattr(res, "document_id", None) or f"DOC-{jp.stem}"
        raw = rag.get_cached_raw_text(sp, jp, res)
        for piece in rag.split_text_chunks(raw):
            doc_chunks.append((did, piece))

    print(f"\n=== Embedder Comparison ({len(doc_chunks)} chunks across {len(valid)} invoices) ===")
    for kind in ("local", "gemini"):
        emb = get_embedder(kind)
        chunk_vecs = emb.embed_documents([c[1] for c in doc_chunks])
        hit1 = 0
        hit3 = 0
        for query, expected in RETRIEVAL_EVAL_SET:
            qv = emb.embed_query(query)
            scored = sorted(
                ((_cos(qv, cv), did) for (did, _), cv in zip(doc_chunks, chunk_vecs)),
                key=lambda x: -x[0],
            )
            seen: list[str] = []
            for _, did in scored:
                if did not in seen:
                    seen.append(did)
                if len(seen) >= 3:
                    break
            if seen and seen[0] == expected:
                hit1 += 1
            if expected in seen[:3]:
                hit3 += 1
        total = len(RETRIEVAL_EVAL_SET)
        print(f"  {emb.model_name} ({emb.dimensions}d): hit@1={hit1}/{total} ({hit1/total*100:.1f}%) | hit@3={hit3}/{total} ({hit3/total*100:.1f}%)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Evaluate RAG retrieval and analytics tool routing.")
    parser.add_argument("--skip-chat", action="store_true", help="Skip live Gemini tool-routing checks.")
    parser.add_argument("--embedder", choices=["local", "gemini", "both"], default="local", help="Run embedder retrieval comparison.")
    args = parser.parse_args()
    if args.embedder in ("gemini", "both"):
        run_embedder_comparison()
    if args.embedder == "local":
        run_retrieval_eval()
    if not args.skip_chat:
        run_routing_eval()
        run_exhaustive_eval()
        run_compound_eval()
        run_audit_eval()
        run_sorted_list_eval()
