"""
Deterministic intent registry and suggestion engine for Arc.
Zero LLM calls — scores suggestions via relevance * novelty * affinity.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
import re
from typing import Any, Optional

from ui_logic import filter_valid_results
from validate import compute_gst_check


def extract_intent(
    tool_calls: list[dict[str, Any]] | None = None,
    question: str = "",
) -> tuple[str, dict[str, Any]]:
    """Map tool calls (or question keywords) to a canonical (intent_key, params) pair."""
    tcs = tool_calls or []
    for tc in tcs:
        name = str(tc.get("name") or "")
        args = dict(tc.get("args") or {})
        if name == "run_ap_audit":
            return "audit", {}
        if name == "get_spend_summary":
            gb = str(args.get("group_by") or "gl_category")
            out_p: dict[str, Any] = {"group_by": gb}
            if args.get("gl_category"):
                out_p["gl_category"] = str(args["gl_category"])
            return "spend_summary", out_p
        if name == "list_exceptions":
            kind = str(args.get("kind") or "all")
            if kind == "duplicates":
                return "duplicates", {}
            return "review_status", {"kind": kind} if kind != "all" else {}
        if name in {"get_tax_breakdown", "get_tax_summary"}:
            p: dict[str, Any] = {}
            if args.get("vendor"):
                p["vendor"] = str(args["vendor"])
            return "gst_breakdown", p
        if name == "check_line_item_totals":
            return "line_item_check", {}
        if name == "find_invoices":
            if args.get("sort_by"):
                return "list_sorted", {"sort_by": str(args["sort_by"])}
            p = {}
            if args.get("vendor"):
                p["vendor"] = str(args["vendor"])
            if args.get("gl_category"):
                p["gl_category"] = str(args["gl_category"])
            return "list_sorted", p
        if name in {"find_text_exact", "search_invoice_text"}:
            return "text_search", {}

    low = (question or "").lower()
    if "audit" in low:
        return "audit", {}
    if "duplicate" in low:
        return "duplicates", {}
    if "review" in low or "flagged" in low:
        return "review_status", {}
    if "gst" in low or "tax" in low:
        return "gst_breakdown", {}
    if "spend" in low or "category" in low:
        return "spend_summary", {"group_by": "gl_category"}
    if "line item" in low:
        return "line_item_check", {}
    return "general_query", {}


def compute_workspace_facts(
    results: list[tuple[Any, Any, Any]],
    latest_snapshot: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Compute workspace-level facts from loaded ExtractionResults."""
    total_count = len(results)
    valid = filter_valid_results(results)
    valid_count = len(valid)

    needs_review_count = 0
    mismatch_count = 0
    duplicate_count = 0
    flagged_doc_ids: list[str] = []
    vendor_counts: Counter[str] = Counter()
    category_counts: Counter[str] = Counter()

    for _, jp, res in results:
        inv = res.invoice
        did = getattr(res, "document_id", None) or f"DOC-{jp.stem}"
        is_rejected = bool(getattr(res, "rejected", False))
        has_dup = (not is_rejected) and any(
            getattr(i, "check", None) == "duplicate_invoice" for i in (res.validation_issues or [])
        )
        if has_dup:
            duplicate_count += 1
        if not is_rejected and res.needs_review:
            needs_review_count += 1
            flagged_doc_ids.append(did)
        if not is_rejected and not has_dup:
            v = (inv.vendor_name or "").strip()
            if v:
                vendor_counts[v] += 1
            cat = getattr(inv, "gl_category", None) or "Other"
            category_counts[cat] += 1
            gst = compute_gst_check(inv)
            diff = round(
                (inv.subtotal or 0.0)
                - (getattr(inv, "discount", 0.0) or 0.0)
                + (inv.tax or 0.0)
                + (getattr(inv, "rounding_or_fees", 0.0) or 0.0)
                - (inv.total or 0.0),
                2,
            )
            if "Mismatch" in gst or abs(diff) > 0.01:
                mismatch_count += 1

    vendors_2plus = [v for v, c in vendor_counts.most_common() if c >= 2]
    top_category = category_counts.most_common(1)[0][0] if category_counts else None

    new_since_snapshot = 0
    since_last_visit: Optional[dict[str, Any]] = None
    if latest_snapshot is not None:
        inv_delta = total_count - int(latest_snapshot.get("invoice_count", 0))
        rev_delta = needs_review_count - int(latest_snapshot.get("needs_review_count", 0))
        mis_delta = mismatch_count - int(latest_snapshot.get("mismatch_count", 0))
        new_since_snapshot = max(0, inv_delta)
        if inv_delta != 0 or rev_delta != 0 or mis_delta != 0:
            since_last_visit = {
                "taken_at": latest_snapshot.get("taken_at"),
                "invoice_delta": inv_delta,
                "review_delta": rev_delta,
                "mismatch_delta": mis_delta,
                "invoice_count": total_count,
                "needs_review_count": needs_review_count,
                "mismatch_count": mismatch_count,
            }

    return {
        "total_count": total_count,
        "valid_count": valid_count,
        "needs_review_count": needs_review_count,
        "mismatch_count": mismatch_count,
        "duplicate_count": duplicate_count,
        "flagged_doc_ids": flagged_doc_ids,
        "vendors_2plus": vendors_2plus,
        "top_category": top_category,
        "new_since_snapshot": new_since_snapshot,
        "since_last_visit": since_last_visit,
    }


def _parse_iso(ts: Optional[str]) -> Optional[datetime]:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None


def compute_suggestions(
    facts: dict[str, Any],
    ask_events: list[dict[str, Any]],
    current_conv_id: Optional[str] = None,
    last_outcome: Optional[dict[str, Any]] = None,
    data_version: str = "",
    personalization_enabled: bool = True,
    now_dt: Optional[datetime] = None,
) -> dict[str, Any]:
    """
    Pure suggestion scorer: Score = relevance * novelty * affinity.
    Returns {start_chips (max 3), followups (max 3), since_last_visit}.
    """
    valid_count = int(facts.get("valid_count", 0))
    total_count = int(facts.get("total_count", 0))
    if valid_count == 0:
        return {
            "start_chips": [],
            "followups": [],
            "since_last_visit": facts.get("since_last_visit"),
        }

    now = now_dt or datetime.now(timezone.utc)
    cutoff_24h = now - timedelta(hours=24)

    # Index history for novelty and affinity
    same_conv_same_ver: set[tuple[str, str]] = set()
    asked_any_prev_ver: set[tuple[str, str]] = set()
    asked_last_24h: set[tuple[str, str]] = set()
    intent_freq: Counter[str] = Counter()

    for ev in ask_events:
        ik = str(ev.get("intent_key") or "")
        p_str = repr(sorted((ev.get("params") or {}).items()))
        key = (ik, p_str)
        if personalization_enabled:
            intent_freq[ik] += 1
        ev_conv = ev.get("conversation_id")
        ev_ver = str(ev.get("data_version") or "")
        if current_conv_id and ev_conv == current_conv_id:
            if ev_ver == data_version:
                same_conv_same_ver.add(key)
            else:
                asked_any_prev_ver.add(key)
        dt = _parse_iso(ev.get("asked_at"))
        if dt and dt >= cutoff_24h:
            asked_last_24h.add(key)

    new_n = int(facts.get("new_since_snapshot", 0))

    def _score_candidate(
        label: str,
        prompt: str,
        intent_key: str,
        params: dict[str, Any],
        relevance: float,
        delta_label: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        p_str = repr(sorted(params.items()))
        key = (intent_key, p_str)
        if key in same_conv_same_ver:
            return None
        final_label = label
        novelty = 1.0
        if key in asked_any_prev_ver:
            final_label = delta_label or f"Re-check {label.lower()}"
            novelty = 0.95
        elif key in asked_last_24h:
            novelty = 0.4

        affinity = 1.0
        if personalization_enabled and intent_freq.get(intent_key, 0) > 0:
            affinity = 1.0 + min(0.8, 0.25 * intent_freq[intent_key])

        score = round(relevance * novelty * affinity, 4)
        return {
            "label": final_label,
            "prompt": prompt,
            "intent_key": intent_key,
            "params": params,
            "score": score,
        }

    # 1. Data-driven start candidates
    raw_start: list[Optional[dict[str, Any]]] = []
    if facts.get("needs_review_count", 0) > 0:
        d_lbl = f"Re-check review: {new_n} new" if new_n > 0 else "Re-check what needs review"
        raw_start.append(
            _score_candidate(
                "What still needs review?",
                "What still needs review?",
                "review_status",
                {},
                relevance=1.0,
                delta_label=d_lbl,
            )
        )
    if new_n > 0 and total_count > 1:
        raw_start.append(
            _score_candidate(
                f"Summarize the {new_n} new {'invoice' if new_n == 1 else 'invoices'}",
                f"List the {new_n} most recent invoices",
                "list_sorted",
                {"sort_by": "date"},
                relevance=0.95,
            )
        )
    if facts.get("duplicate_count", 0) > 0:
        raw_start.append(
            _score_candidate(
                "Check duplicates",
                "Show duplicate invoices",
                "duplicates",
                {},
                relevance=0.9,
            )
        )
    for v in (facts.get("vendors_2plus") or [])[:2]:
        raw_start.append(
            _score_candidate(
                f"GST breakdown for {v}",
                f"Show GST breakdown for {v}",
                "gst_breakdown",
                {"vendor": v},
                relevance=0.85,
            )
        )
    top_cat = facts.get("top_category")
    if top_cat:
        raw_start.append(
            _score_candidate(
                f"Total spend on {top_cat}",
                f"Total spend on {top_cat}",
                "spend_summary",
                {"group_by": "gl_category", "gl_category": top_cat},
                relevance=0.8,
            )
        )
    if valid_count >= 5:
        raw_start.append(
            _score_candidate(
                "Run an audit",
                "Run a full AP audit",
                "audit",
                {},
                relevance=0.78,
            )
        )
    if not raw_start:
        # Fallback for 1-invoice clean workspace
        raw_start.append(
            _score_candidate(
                "Check GST & line totals",
                "Check line item totals and GST",
                "line_item_check",
                {},
                relevance=0.75,
            )
        )

    start_chips = sorted([c for c in raw_start if c is not None], key=lambda x: x["score"], reverse=True)[:3]

    # 2. Follow-ups from last_outcome (<= 3)
    raw_followups: list[Optional[dict[str, Any]]] = []
    if last_outcome:
        o_type = last_outcome.get("type")
        o_kind = str(last_outcome.get("kind") or "")
        doc_ids = list(last_outcome.get("doc_ids") or [])
        if o_type == "review" and doc_ids:
            first_doc = doc_ids[0]
            raw_followups.append({
                "label": f"Open {first_doc}",
                "prompt": f"Open {first_doc}",
                "action": "open_doc",
                "doc_id": first_doc,
                "score": 1.0,
            })
            raw_followups.append(
                _score_candidate(
                    "Why was it flagged?",
                    f"Why was {first_doc} flagged?",
                    "review_status",
                    {"doc_id": first_doc},
                    relevance=0.95,
                )
            )
            raw_followups.append(
                _score_candidate(
                    "Check GST on it",
                    f"Check GST breakdown for {first_doc}",
                    "gst_breakdown",
                    {"doc_id": first_doc},
                    relevance=0.9,
                )
            )
        elif o_kind == "spend_summary" and valid_count > 1:
            raw_followups.append(
                _score_candidate(
                    "Show the top vendor",
                    "Show spend by vendor sorted descending",
                    "spend_summary",
                    {"group_by": "vendor"},
                    relevance=0.95,
                )
            )
            raw_followups.append(
                _score_candidate(
                    "Break it down by month",
                    "Break spend down by month",
                    "spend_summary",
                    {"group_by": "month"},
                    relevance=0.9,
                )
            )
        elif o_kind == "audit":
            raw_followups.append({
                "label": "Export the audit",
                "prompt": "Export the audit",
                "action": "export_audit",
                "score": 0.95,
            })
            if facts.get("needs_review_count", 0) > 0:
                raw_followups.append(
                    _score_candidate(
                        "What still needs review?",
                        "What still needs review?",
                        "review_status",
                        {},
                        relevance=0.85,
                    )
                )

    followups = sorted([f for f in raw_followups if f is not None], key=lambda x: x["score"], reverse=True)[:3]

    return {
        "start_chips": start_chips,
        "followups": followups,
        "since_last_visit": facts.get("since_last_visit"),
    }
