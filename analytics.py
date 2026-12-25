"""
Deterministic AP analytics tools for the Ask your invoices assistant.
Reuses filter_valid_results() from ui_logic.py so all numbers match Totals_by_Currency.
"""

from __future__ import annotations

from collections import defaultdict
import contextvars
from datetime import date
import statistics
from typing import Any, Optional

import rag
from rag import DEFAULT_SEARCH_K
from ui_logic import filter_valid_results, is_postgres_backend, load_results, load_workspace_results
from validate import compute_gst_check, verify_gstin_checksum

_CURRENT_WORKSPACE_ID: contextvars.ContextVar[str] = contextvars.ContextVar("workspace_id", default="default")


def set_workspace_context(workspace_id: str) -> contextvars.Token:
    """Bind the active workspace_id for analytics tool calls in the current context."""
    return _CURRENT_WORKSPACE_ID.set(workspace_id or "default")


def get_workspace_context() -> str:
    """Return the active workspace_id for analytics tool calls."""
    return _CURRENT_WORKSPACE_ID.get()


def _load_results_ws():
    if is_postgres_backend():
        return load_workspace_results(get_workspace_context())
    return load_results()

MARKETPLACE_FEE_KEYWORDS: tuple[str, ...] = (
    "shipping",
    "delivery",
    "handling",
    "commission",
    "fee",
    "packaging",
    "convenience",
    "platform",
)

MARKETPLACE_OPERATOR_VENDORS: tuple[str, ...] = (
    "amazon",
    "flipkart",
    "swiggy",
    "zomato",
    "meesho",
    "myntra",
    "nykaa",
    "bigbasket",
    "blinkit",
    "zepto",
    "instamart",
    "uber",
    "ola",
)

STANDARD_GST_RATES: set[float] = {0.0, 5.0, 12.0, 18.0, 28.0}

RAW_TEXT_UNEXTRACTED_PATTERNS: dict[str, tuple[str, ...]] = {
    "payment_mode": ("payment mode", "upi", "qr_code", "card", "netbanking", "cash on delivery", "paytm", "phonepe", "gpay"),
    "transaction_id": ("transaction id", "txn id", "utr", "rrn", "reference no", "payment id"),
    "order_id": ("order id", "order number", "order no"),
    "hsn_sac": ("hsn", "sac"),
}

SCHEMA_LACKS_CONCEPTS: list[str] = [
    "payment terms (e.g. Net 30)",
    "due date",
    "PO / purchase order number",
]


def _doc_id_for(json_path, res) -> str:
    return getattr(res, "document_id", None) or f"DOC-{json_path.stem}"


def _date_iso(inv) -> str:
    d = inv.invoice_date
    if d is None:
        return ""
    return d.isoformat() if hasattr(d, "isoformat") else str(d)


def _in_date_range(inv, date_from: Optional[str], date_to: Optional[str]) -> bool:
    if not date_from and not date_to:
        return True
    d_str = _date_iso(inv)
    if not d_str:
        return False
    if date_from and d_str < date_from:
        return False
    if date_to and d_str > date_to:
        return False
    return True


def get_spend_summary(
    group_by: str = "gl_category",
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
) -> dict[str, Any]:
    """
    Aggregate document count, pre-tax subtotal, tax, and total amount grouped by
    'gl_category', 'vendor', 'currency', 'month' (YYYY-MM), 'billing_address', or 'buyer_name',
    excluding rejected and duplicate invoices.
    """
    valid = filter_valid_results(_load_results_ws())
    buckets: dict[tuple[str, str], dict[str, Any]] = {}
    all_doc_ids: list[str] = []

    for _, jp, res in valid:
        inv = res.invoice
        if not _in_date_range(inv, date_from, date_to):
            continue

        d_str = _date_iso(inv)
        doc_id = _doc_id_for(jp, res)
        all_doc_ids.append(doc_id)
        curr = (inv.currency or "INR").upper()
        if group_by == "vendor":
            key_label = inv.vendor_name or "Unknown Vendor"
        elif group_by == "currency":
            key_label = curr
        elif group_by == "month":
            key_label = d_str[:7] if len(d_str) >= 7 else "Unknown"
        elif group_by in ("billing_address", "bill_to"):
            addr = getattr(inv, "billing_address", None)
            key_label = " ".join(str(addr).split()) if addr and str(addr).strip() else "Unknown Billing Address"
        elif group_by == "buyer_name":
            bname = getattr(inv, "buyer_name", None)
            key_label = str(bname).strip() if bname and str(bname).strip() else "Unknown Buyer"
        else:
            key_label = getattr(inv, "gl_category", None) or "Other"

        bucket_key = (key_label, curr)
        if bucket_key not in buckets:
            buckets[bucket_key] = {
                "group": key_label,
                "currency": curr,
                "document_count": 0,
                "subtotal": 0.0,
                "tax": 0.0,
                "total": 0.0,
                "document_ids": [],
                "doc_ids": [],
            }
        b = buckets[bucket_key]
        b["document_count"] += 1
        b["subtotal"] = round(b["subtotal"] + (inv.subtotal or 0.0), 2)
        b["tax"] = round(b["tax"] + (inv.tax or 0.0), 2)
        b["total"] = round(b["total"] + (inv.total or 0.0), 2)
        b["document_ids"].append(doc_id)
        b["doc_ids"].append(doc_id)

    rows = sorted(buckets.values(), key=lambda r: (-r["total"], r["group"]))
    return {
        "group_by": group_by,
        "excluded_rule": "Excludes rejected and duplicate invoices (matches Totals_by_Currency)",
        "doc_ids": all_doc_ids,
        "groups": rows,
    }


def get_tax_summary(
    currency: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
) -> dict[str, Any]:
    """
    Summarize CGST, SGST, IGST, and total tax across valid (non-rejected, non-duplicate) invoices.
    """
    valid = filter_valid_results(_load_results_ws())
    by_curr: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"document_count": 0, "cgst": 0.0, "sgst": 0.0, "igst": 0.0, "tax_total": 0.0}
    )
    doc_ids: list[str] = []

    for _, jp, res in valid:
        inv = res.invoice
        if not _in_date_range(inv, date_from, date_to):
            continue
        curr = (inv.currency or "INR").upper()
        if currency and curr != currency.upper():
            continue
        doc_ids.append(_doc_id_for(jp, res))
        entry = by_curr[curr]
        entry["document_count"] += 1
        entry["cgst"] = round(entry["cgst"] + (inv.cgst or 0.0), 2)
        entry["sgst"] = round(entry["sgst"] + (inv.sgst or 0.0), 2)
        entry["igst"] = round(entry["igst"] + (inv.igst or 0.0), 2)
        entry["tax_total"] = round(entry["tax_total"] + (inv.tax or 0.0), 2)

    return {
        "excluded_rule": "Excludes rejected and duplicate invoices",
        "doc_ids": doc_ids,
        "currencies": [{"currency": c, **vals} for c, vals in sorted(by_curr.items())],
    }


def get_tax_breakdown(
    vendor: Optional[str] = None,
    gl_category: Optional[str] = None,
    exclude_gl_category: Optional[str] = None,
    group_by: str = "document",
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
) -> dict[str, Any]:
    """
    Compute per-document CGST, SGST, IGST, and total tax, plus top-level summary and grouped totals
    ('document', 'gl_category', or 'vendor'), excluding rejected and duplicate invoices.
    """
    valid = filter_valid_results(_load_results_ws())
    documents: list[dict[str, Any]] = []
    buckets: dict[tuple[str, str], dict[str, Any]] = {}
    doc_ids: list[str] = []

    total_cgst = 0.0
    total_sgst = 0.0
    total_igst = 0.0
    total_tax = 0.0

    for _, jp, res in valid:
        inv = res.invoice
        if not _in_date_range(inv, date_from, date_to):
            continue
        v_name = inv.vendor_name or "Unknown Vendor"
        cat = getattr(inv, "gl_category", None) or "Other"
        if vendor and vendor.lower() not in v_name.lower():
            continue
        if gl_category and gl_category.lower() != cat.lower():
            continue
        if exclude_gl_category and exclude_gl_category.lower() == cat.lower():
            continue

        doc_id = _doc_id_for(jp, res)
        doc_ids.append(doc_id)
        curr = (inv.currency or "INR").upper()
        cgst = round(inv.cgst or 0.0, 2)
        sgst = round(inv.sgst or 0.0, 2)
        igst = round(inv.igst or 0.0, 2)
        tax_total = round(inv.tax or 0.0, 2)

        total_cgst = round(total_cgst + cgst, 2)
        total_sgst = round(total_sgst + sgst, 2)
        total_igst = round(total_igst + igst, 2)
        total_tax = round(total_tax + tax_total, 2)

        if igst > 0 and (cgst > 0 or sgst > 0):
            tax_type = "Mixed"
        elif igst > 0:
            tax_type = "IGST"
        elif cgst > 0 or sgst > 0:
            tax_type = "CGST+SGST"
        else:
            tax_type = "None"

        documents.append({
            "document_id": doc_id,
            "invoice_id": jp.stem,
            "vendor": v_name,
            "gl_category": cat,
            "currency": curr,
            "cgst": cgst,
            "sgst": sgst,
            "igst": igst,
            "tax_total": tax_total,
            "tax_type": tax_type,
        })

        if group_by == "gl_category":
            g_label = cat
        elif group_by == "vendor":
            g_label = v_name
        else:
            g_label = doc_id

        bkey = (g_label, curr)
        if bkey not in buckets:
            buckets[bkey] = {
                "group": g_label,
                "currency": curr,
                "document_count": 0,
                "cgst": 0.0,
                "sgst": 0.0,
                "igst": 0.0,
                "tax_total": 0.0,
                "doc_ids": [],
            }
        b = buckets[bkey]
        b["document_count"] += 1
        b["cgst"] = round(b["cgst"] + cgst, 2)
        b["sgst"] = round(b["sgst"] + sgst, 2)
        b["igst"] = round(b["igst"] + igst, 2)
        b["tax_total"] = round(b["tax_total"] + tax_total, 2)
        b["doc_ids"].append(doc_id)

    groups = sorted(buckets.values(), key=lambda r: (-r["tax_total"], r["group"]))
    return {
        "group_by": group_by,
        "filters": {
            "vendor": vendor,
            "gl_category": gl_category,
            "exclude_gl_category": exclude_gl_category,
            "date_from": date_from,
            "date_to": date_to,
        },
        "excluded_rule": "Excludes rejected and duplicate invoices",
        "summary": {
            "document_count": len(documents),
            "total_cgst": total_cgst,
            "total_sgst": total_sgst,
            "total_igst": total_igst,
            "tax_total": total_tax,
        },
        "doc_ids": doc_ids,
        "groups": groups,
        "documents": documents,
    }


def check_line_item_totals() -> dict[str, Any]:
    """
    Compare the sum of line_items.total against subtotal/total per valid document.
    Returns only documents where abs(diff) > 0.01, plus checked_count, mismatch_count, and doc_ids.
    """
    valid = filter_valid_results(_load_results_ws())
    checked_count = 0
    discrepancies: list[dict[str, Any]] = []

    for _, jp, res in valid:
        inv = res.invoice
        checked_count += 1
        doc_id = _doc_id_for(jp, res)
        items = inv.line_items or []
        line_sum = round(sum((li.total or 0.0) for li in items), 2)
        pricing = (getattr(inv, "pricing_structure", None) or "").lower()

        if pricing == "tax_exclusive" and inv.subtotal is not None:
            expected = round(inv.subtotal, 2)
            compared_against = "subtotal"
        elif inv.total is not None:
            expected = round(inv.total, 2)
            compared_against = "total"
        elif inv.subtotal is not None:
            expected = round(inv.subtotal, 2)
            compared_against = "subtotal"
        else:
            continue

        diff = round(line_sum - expected, 2)
        if abs(diff) > 0.01:
            discrepancies.append({
                "document_id": doc_id,
                "invoice_id": jp.stem,
                "vendor": inv.vendor_name or "Unknown Vendor",
                "currency": (inv.currency or "INR").upper(),
                "line_items_sum": line_sum,
                "expected_amount": expected,
                "compared_against": compared_against,
                "diff": diff,
            })

    return {
        "checked_count": checked_count,
        "mismatch_count": len(discrepancies),
        "discrepancy_count": len(discrepancies),
        "doc_ids": [d["document_id"] for d in discrepancies],
        "discrepancies": discrepancies,
        "excluded_rule": "Excludes rejected and duplicate invoices",
    }


def list_exceptions(kind: str = "all") -> dict[str, Any]:
    """
    List invoices with exceptions: 'needs_review', 'duplicates', 'gst_mismatch', 'diff_nonzero', or 'all'.
    """
    results = _load_results_ws()
    matches: list[dict[str, Any]] = []

    for _, jp, res in results:
        inv = res.invoice
        if getattr(res, "rejected", False):
            continue
        doc_id = _doc_id_for(jp, res)
        gst_status = compute_gst_check(inv)
        has_dup = any(getattr(i, "check", None) == "duplicate_invoice" for i in res.validation_issues)
        has_gst_mismatch = "Mismatch" in gst_status
        diff = round(
            (inv.subtotal or 0.0)
            - (getattr(inv, "discount", 0.0) or 0.0)
            + (inv.tax or 0.0)
            + (getattr(inv, "rounding_or_fees", 0.0) or 0.0)
            - (inv.total or 0.0),
            2,
        )
        has_diff = abs(diff) > 0.01

        include = False
        if kind == "needs_review" and res.needs_review:
            include = True
        elif kind == "duplicates" and has_dup:
            include = True
        elif kind == "gst_mismatch" and has_gst_mismatch:
            include = True
        elif kind == "diff_nonzero" and has_diff:
            include = True
        elif kind == "all" and (res.needs_review or has_dup or has_gst_mismatch or has_diff):
            include = True

        if include:
            matches.append({
                "document_id": doc_id,
                "invoice_id": jp.stem,
                "vendor": inv.vendor_name or "Unknown Vendor",
                "invoice_number": inv.invoice_number or "",
                "total": inv.total,
                "currency": (inv.currency or "INR").upper(),
                "needs_review": res.needs_review,
                "gst_check": gst_status,
                "difference": diff,
                "issues": [i.message for i in res.validation_issues],
            })

    return {"kind": kind, "count": len(matches), "doc_ids": [m["document_id"] for m in matches], "invoices": matches}


def find_invoices(
    vendor: Optional[str] = None,
    gl_category: Optional[str] = None,
    exclude_gl_category: Optional[str] = None,
    currency: Optional[str] = None,
    min_amount: Optional[float] = None,
    max_amount: Optional[float] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    sort_by: Optional[str] = None,
    order: str = "desc",
    limit: Optional[int] = None,
) -> dict[str, Any]:
    """
    Search valid (non-rejected, non-duplicate) invoices by vendor substring, GL category,
    excluded GL category, currency, amount range, or date range (YYYY-MM-DD),
    with deterministic Python sorting (sort_by: 'total'|'date'|'vendor'|'subtotal'|'tax_total'|'invoice_number',
    order: 'asc'|'desc', limit: optional int). Ties break by doc_id ascending.
    """
    valid = filter_valid_results(_load_results_ws())
    found: list[dict[str, Any]] = []

    for _, jp, res in valid:
        inv = res.invoice
        if not _in_date_range(inv, date_from, date_to):
            continue
        if vendor and vendor.lower() not in (inv.vendor_name or "").lower():
            continue
        cat = getattr(inv, "gl_category", None) or "Other"
        if gl_category and gl_category.lower() != cat.lower():
            continue
        if exclude_gl_category and exclude_gl_category.lower() == cat.lower():
            continue
        curr = (inv.currency or "INR").upper()
        if currency and currency.upper() != curr:
            continue
        tot = round(inv.total or 0.0, 2)
        if min_amount is not None and tot < min_amount:
            continue
        if max_amount is not None and tot > max_amount:
            continue

        did = _doc_id_for(jp, res)
        found.append({
            "doc_id": did,
            "document_id": did,
            "invoice_id": jp.stem,
            "vendor": inv.vendor_name or "Unknown Vendor",
            "invoice_number": inv.invoice_number or "",
            "date": _date_iso(inv),
            "currency": curr,
            "gl_category": cat,
            "subtotal": round(inv.subtotal or 0.0, 2),
            "cgst": round(inv.cgst or 0.0, 2),
            "sgst": round(inv.sgst or 0.0, 2),
            "igst": round(inv.igst or 0.0, 2),
            "tax_total": round(inv.tax or 0.0, 2),
            "total": tot,
            "needs_review": res.needs_review,
        })

    # Stable tie-breaker: doc_id ascending
    found.sort(key=lambda r: r["doc_id"])

    sort_field = (sort_by or "").strip().lower()
    if sort_field in {"total", "subtotal", "tax_total", "date", "vendor", "invoice_number"}:
        reverse = (order or "desc").strip().lower() != "asc"
        if sort_field in {"total", "subtotal", "tax_total"}:
            found.sort(key=lambda r: float(r.get(sort_field) or 0.0), reverse=reverse)
        else:
            found.sort(key=lambda r: str(r.get(sort_field) or "").lower(), reverse=reverse)

    if limit is not None and limit > 0:
        sliced = found[: int(limit)]
    else:
        sliced = found

    totals = {
        "count": len(sliced),
        "subtotal": round(sum(r["subtotal"] for r in sliced), 2),
        "cgst": round(sum(r["cgst"] for r in sliced), 2),
        "sgst": round(sum(r["sgst"] for r in sliced), 2),
        "igst": round(sum(r["igst"] for r in sliced), 2),
        "tax_total": round(sum(r["tax_total"] for r in sliced), 2),
        "total": round(sum(r["total"] for r in sliced), 2),
        "currency": sliced[0]["currency"] if sliced and len({r["currency"] for r in sliced}) == 1 else "MIXED",
    }

    return {
        "count": len(sliced),
        "total_matching": len(found),
        "sort_by": sort_field or None,
        "order": "asc" if (order or "desc").strip().lower() == "asc" else "desc",
        "doc_ids": [f["doc_id"] for f in sliced],
        "invoices": sliced,
        "totals": totals,
    }


def _wrap_untrusted_text(text: str, max_chars: int = 500) -> str:
    """Wrap raw invoice text as untrusted data and strip any delimiter breakout attempts."""
    cleaned = (text or "").replace("<untrusted_invoice_data>", "").replace("</untrusted_invoice_data>", "")
    if len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars] + "..."
    return f"<untrusted_invoice_data>{cleaned}</untrusted_invoice_data>"


def find_text_exact(term: str) -> dict[str, Any]:
    """
    Exhaustive case-insensitive substring search over the cached raw extracted text of every valid
    (non-rejected, non-duplicate) invoice. Returns ALL matching Document IDs, snippets, and count.
    """
    needle = (term or "").strip().lower()
    if not needle:
        return {"term": term, "count": 0, "doc_ids": [], "matches": []}

    valid = filter_valid_results(_load_results_ws())
    raw_by_id: dict[str, str] = {}
    if is_postgres_backend():
        from storage import get_repos
        for rec in get_repos().invoices.list_all(get_workspace_context()):
            raw_by_id[rec.id] = rec.raw_text or ""

    matches: list[dict[str, Any]] = []
    for sp, jp, res in valid:
        raw_text = raw_by_id.get(jp.stem, "") if is_postgres_backend() else rag.get_cached_raw_text(sp, jp, res)
        idx = raw_text.lower().find(needle)
        if idx >= 0:
            start = max(0, idx - 60)
            end = min(len(raw_text), idx + len(needle) + 80)
            snippet = _wrap_untrusted_text(raw_text[start:end].replace("\n", " ").strip())
            matches.append({
                "document_id": _doc_id_for(jp, res),
                "invoice_id": jp.stem,
                "vendor": res.invoice.vendor_name or "Unknown Vendor",
                "snippet": snippet,
            })

    return {"term": term, "count": len(matches), "doc_ids": [m["document_id"] for m in matches], "matches": matches}


def get_invoice_detail(doc_id: Optional[str] = None) -> dict[str, Any]:
    """
    Return complete structured details for a single invoice by Document ID (e.g. DOC-0001),
    invoice_id, or invoice_number. If doc_id is omitted and only 1 invoice exists, returns that invoice.
    """
    all_results = _load_results_ws()
    if not all_results:
        return {"found": False, "error": "No invoices are loaded in this workspace."}

    target = (doc_id or "").strip().lower()
    matched = None
    if not target:
        valid = filter_valid_results(all_results)
        if len(valid) == 1:
            matched = valid[0]
        elif len(all_results) == 1:
            matched = all_results[0]
        else:
            return {"found": False, "error": "Multiple invoices exist; specify a Document ID (e.g. DOC-0001)."}
    else:
        for sp, jp, res in all_results:
            did = _doc_id_for(jp, res).lower()
            inv_num = (res.invoice.invoice_number or "").strip().lower()
            if target in {did, jp.stem.lower(), inv_num}:
                matched = (sp, jp, res)
                break

    if matched is None:
        return {"found": False, "error": f"Invoice '{doc_id}' was not found."}

    _, jp, res = matched
    inv = res.invoice
    did = _doc_id_for(jp, res)
    d = inv.invoice_date
    date_str = d.isoformat() if hasattr(d, "isoformat") else (str(d) if d else "")
    is_rejected = bool(getattr(res, "rejected", False))
    status = "Rejected" if is_rejected else ("Needs Review" if res.needs_review else ("Human Corrected" if res.human_reviewed else "Auto-Approved"))

    return {
        "found": True,
        "document_id": did,
        "doc_id": did,
        "invoice_id": jp.stem,
        "invoice_number": inv.invoice_number or "",
        "vendor": inv.vendor_name or "Unknown Vendor",
        "date": date_str,
        "gl_category": getattr(inv, "gl_category", None) or "Other",
        "currency": (inv.currency or "INR").upper(),
        "subtotal": round(inv.subtotal or 0.0, 2),
        "discount": round(getattr(inv, "discount", 0.0) or 0.0, 2),
        "cgst": round(inv.cgst or 0.0, 2),
        "sgst": round(inv.sgst or 0.0, 2),
        "igst": round(inv.igst or 0.0, 2),
        "tax_total": round(inv.tax or 0.0, 2),
        "rounding_or_fees": round(getattr(inv, "rounding_or_fees", 0.0) or 0.0, 2),
        "total": round(inv.total or 0.0, 2) if inv.total is not None else 0.0,
        "vendor_gstin": getattr(inv, "vendor_gstin", None) or "",
        "buyer_gstin": getattr(inv, "buyer_gstin", None) or getattr(inv, "customer_gstin", None) or "",
        "place_of_supply": getattr(inv, "place_of_supply", None) or "",
        "gst_check": compute_gst_check(inv),
        "status": status,
        "needs_review": bool(res.needs_review),
        "rejected": is_rejected,
        "rejection_reason": getattr(res, "rejection_reason", None) or "",
        "validation_issues": [i.message for i in (res.validation_issues or [])],
        "line_items": [
            {
                "description": li.description,
                "quantity": li.quantity,
                "unit_price": li.unit_price,
                "tax_amount": getattr(li, "tax_amount", None),
                "total": li.total,
            }
            for li in (inv.line_items or [])[:25]
        ],
    }


def search_invoice_text(query: str, k: int = DEFAULT_SEARCH_K) -> dict[str, Any]:
    """
    Search raw invoice text chunks for open-ended content questions (payment terms, late fees, etc.).
    """
    if is_postgres_backend():
        hits = rag.search_invoice_text_with_embedder(get_workspace_context(), query=query, k=k)
    else:
        hits = rag.search_invoice_text(query=query, k=k)
    wrapped = []
    for h in hits:
        item = dict(h)
        if "text" in item:
            item["text"] = _wrap_untrusted_text(str(item["text"]), max_chars=800)
        wrapped.append(item)
    return {"query": query, "count": len(wrapped), "chunks": wrapped}


def _month_range(start_ym: str, end_ym: str) -> list[str]:
    sy, sm = map(int, start_ym.split("-"))
    ey, em = map(int, end_ym.split("-"))
    months: list[str] = []
    y, m = sy, sm
    while (y, m) <= (ey, em):
        months.append(f"{y:04d}-{m:02d}")
        m += 1
        if m > 12:
            m = 1
            y += 1
    return months


def run_ap_audit(
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
) -> dict[str, Any]:
    """
    Run a comprehensive deterministic AP audit across valid (non-rejected, non-duplicate) invoices.
    Returns scope, vendors (by normalized GSTIN), chronological monthly spend (with zero months),
    GST breakdown, marketplace fees scan, anomaly rules, GL review, and not_determinable gaps.
    """
    all_results = _load_results_ws()
    valid_results = filter_valid_results(all_results)
    valid_paths = {jp for _, jp, _ in valid_results}

    rejected_ids: list[str] = []
    duplicate_ids: list[str] = []
    for _, jp, res in all_results:
        did = _doc_id_for(jp, res)
        if getattr(res, "rejected", False):
            rejected_ids.append(did)
        elif jp not in valid_paths:
            duplicate_ids.append(did)

    included: list[tuple[Any, Any, Any]] = []
    date_out_ids: list[str] = []
    for sp, jp, res in valid_results:
        if _in_date_range(res.invoice, date_from, date_to):
            included.append((sp, jp, res))
        else:
            date_out_ids.append(_doc_id_for(jp, res))

    included_ids = [_doc_id_for(jp, res) for _, jp, res in included]

    # 1. Vendors grouped by normalized GSTIN
    vendor_groups: dict[str, dict[str, Any]] = {}
    for _, jp, res in included:
        inv = res.invoice
        did = _doc_id_for(jp, res)
        inv_num = inv.invoice_number or ""
        v_name = (inv.vendor_name or "Unknown Vendor").strip()
        raw_gstin = (getattr(inv, "vendor_gstin", None) or "").strip().upper()
        key = raw_gstin if raw_gstin else "NO GSTIN"

        if key not in vendor_groups:
            if raw_gstin:
                is_valid, reason = verify_gstin_checksum(raw_gstin)
            else:
                is_valid, reason = None, "Missing vendor GSTIN"
            vendor_groups[key] = {
                "gstin": key,
                "gstin_valid": is_valid,
                "gstin_issue": None if is_valid is True else reason,
                "name_spellings": [],
                "doc_ids": [],
                "invoice_numbers": [],
                "count": 0,
                "total": 0.0,
                "currency": (inv.currency or "INR").upper(),
            }
        g = vendor_groups[key]
        if v_name and v_name not in g["name_spellings"]:
            g["name_spellings"].append(v_name)
        g["doc_ids"].append(did)
        g["invoice_numbers"].append(inv_num)
        g["count"] += 1
        g["total"] = round(g["total"] + (inv.total or 0.0), 2)

    vendors_list = sorted(vendor_groups.values(), key=lambda r: (-r["total"], r["gstin"]))

    # 2. Monthly chronological ascending with zero months filled
    month_buckets: dict[str, dict[str, Any]] = {}
    dated_yms: list[str] = []
    for _, jp, res in included:
        inv = res.invoice
        did = _doc_id_for(jp, res)
        d_str = _date_iso(inv)
        ym = d_str[:7] if len(d_str) >= 7 else "Unknown"
        if ym != "Unknown":
            dated_yms.append(ym)
        if ym not in month_buckets:
            month_buckets[ym] = {"month": ym, "count": 0, "total": 0.0, "doc_ids": []}
        b = month_buckets[ym]
        b["count"] += 1
        b["total"] = round(b["total"] + (inv.total or 0.0), 2)
        b["doc_ids"].append(did)

    monthly_list: list[dict[str, Any]] = []
    if dated_yms or (date_from and date_to):
        start_ym = date_from[:7] if date_from and len(date_from) >= 7 else min(dated_yms)
        end_ym = date_to[:7] if date_to and len(date_to) >= 7 else max(dated_yms)
        if start_ym <= end_ym:
            for ym in _month_range(start_ym, end_ym):
                monthly_list.append(month_buckets.get(ym, {"month": ym, "count": 0, "total": 0.0, "doc_ids": []}))
    if "Unknown" in month_buckets:
        monthly_list.append(month_buckets["Unknown"])

    # 3. GST breakdown
    gst_docs: list[dict[str, Any]] = []
    by_tax_type: dict[str, dict[str, Any]] = {}
    by_eff_rate: dict[str, dict[str, Any]] = {}
    igst_doc_ids: list[str] = []

    for _, jp, res in included:
        inv = res.invoice
        did = _doc_id_for(jp, res)
        cgst = round(inv.cgst or 0.0, 2)
        sgst = round(inv.sgst or 0.0, 2)
        igst = round(inv.igst or 0.0, 2)
        tax_total = round(inv.tax or 0.0, 2)
        sub = round(inv.subtotal or 0.0, 2)
        curr = (inv.currency or "INR").upper()

        if igst > 0 and (cgst > 0 or sgst > 0):
            tax_type = "Mixed"
        elif igst > 0:
            tax_type = "IGST"
            igst_doc_ids.append(did)
        elif cgst > 0 or sgst > 0:
            tax_type = "CGST+SGST"
        else:
            tax_type = "None"

        if sub > 0:
            raw_eff_rate = (tax_total / sub) * 100
            matched_slab = next((std for std in STANDARD_GST_RATES if abs(raw_eff_rate - std) <= 0.05), None)
            eff_rate = matched_slab if matched_slab is not None else round(raw_eff_rate, 2)
        elif tax_total == 0:
            eff_rate = 0.0
        else:
            eff_rate = None

        gst_docs.append({
            "document_id": did,
            "invoice_number": inv.invoice_number or "",
            "vendor": inv.vendor_name or "Unknown Vendor",
            "cgst": cgst,
            "sgst": sgst,
            "igst": igst,
            "tax_total": tax_total,
            "subtotal": sub,
            "effective_rate": eff_rate,
            "tax_type": tax_type,
            "currency": curr,
        })

        tt = by_tax_type.setdefault(tax_type, {"tax_type": tax_type, "count": 0, "cgst": 0.0, "sgst": 0.0, "igst": 0.0, "tax_total": 0.0, "doc_ids": []})
        tt["count"] += 1
        tt["cgst"] = round(tt["cgst"] + cgst, 2)
        tt["sgst"] = round(tt["sgst"] + sgst, 2)
        tt["igst"] = round(tt["igst"] + igst, 2)
        tt["tax_total"] = round(tt["tax_total"] + tax_total, 2)
        tt["doc_ids"].append(did)

        rate_label = f"{eff_rate:.2f}%" if eff_rate is not None else "Unknown"
        rl = by_eff_rate.setdefault(rate_label, {"effective_rate": rate_label, "count": 0, "tax_total": 0.0, "doc_ids": []})
        rl["count"] += 1
        rl["tax_total"] = round(rl["tax_total"] + tax_total, 2)
        rl["doc_ids"].append(did)

    # 4. Marketplace fees scan
    total_line_items = 0
    fee_matches: list[dict[str, Any]] = []
    operator_matches: list[dict[str, Any]] = []
    for _, jp, res in included:
        inv = res.invoice
        did = _doc_id_for(jp, res)
        v_name = inv.vendor_name or "Unknown Vendor"
        v_low = v_name.lower()
        for op in MARKETPLACE_OPERATOR_VENDORS:
            if op in v_low:
                operator_matches.append({
                    "document_id": did,
                    "invoice_number": inv.invoice_number or "",
                    "vendor": v_name,
                    "matched_operator": op,
                })
                break
        for li in (inv.line_items or []):
            total_line_items += 1
            desc = li.description or ""
            desc_low = desc.lower()
            matched_kw = next((kw for kw in MARKETPLACE_FEE_KEYWORDS if kw in desc_low), None)
            if matched_kw:
                fee_matches.append({
                    "document_id": did,
                    "invoice_number": inv.invoice_number or "",
                    "vendor": v_name,
                    "description": desc,
                    "total": li.total,
                    "matched_keyword": matched_kw,
                })

    marketplace_fees = {
        "keywords": list(MARKETPLACE_FEE_KEYWORDS),
        "total_line_items_checked": total_line_items,
        "line_item_match_count": len(fee_matches),
        "line_item_matches": fee_matches,
        "operator_vendor_matches": operator_matches,
        "summary": f"{len(fee_matches)} of {total_line_items} line items matched",
    }

    # 5. Anomalies
    anomalies: list[dict[str, Any]] = []
    total_spend = round(sum((res.invoice.total or 0.0) for _, _, res in included), 2)

    # 5a. Vendor concentration > 25%
    if len(included) < 2 or total_spend <= 0:
        anomalies.append({
            "rule": "vendor_concentration",
            "status": "not_enough_data",
            "reason": "Not enough data (requires at least 2 invoices with positive spend).",
            "doc_ids": [],
            "details": [],
        })
    else:
        conc_details = []
        conc_docs: list[str] = []
        for vg in vendors_list:
            share = vg["total"] / total_spend
            if share > 0.25:
                conc_details.append({
                    "gstin": vg["gstin"],
                    "vendor": vg["name_spellings"][0] if vg["name_spellings"] else vg["gstin"],
                    "share_pct": round(share * 100, 1),
                    "total": vg["total"],
                    "doc_ids": vg["doc_ids"],
                })
                for d in vg["doc_ids"]:
                    if d not in conc_docs:
                        conc_docs.append(d)
        anomalies.append({
            "rule": "vendor_concentration",
            "status": "findings" if conc_docs else "clear",
            "reason": (
                f"{len(conc_details)} vendor(s) exceed 25% of total spend ({total_spend:.2f})."
                if conc_docs
                else "No vendor exceeds 25% of total spend."
            ),
            "doc_ids": conc_docs,
            "details": conc_details,
        })

    # 5b. Effective tax rate outside {0, 5, 12, 18, 28}
    non_std_details = []
    non_std_docs: list[str] = []
    for gd in gst_docs:
        er = gd["effective_rate"]
        if er is None or not any(abs(er - std) <= 0.5 for std in STANDARD_GST_RATES):
            non_std_docs.append(gd["document_id"])
            non_std_details.append({
                "document_id": gd["document_id"],
                "invoice_number": gd["invoice_number"],
                "effective_rate": er,
            })
    anomalies.append({
        "rule": "non_standard_gst_rate",
        "status": "findings" if non_std_docs else "clear",
        "reason": (
            f"{len(non_std_docs)} invoice(s) have an effective tax rate outside {{0, 5, 12, 18, 28}}%."
            if non_std_docs
            else "All invoices match standard GST slabs {0, 5, 12, 18, 28}%."
        ),
        "doc_ids": non_std_docs,
        "details": non_std_details,
    })

    # 5c & 5d. Same-vendor invoices within 7 days or repeated identical amounts
    by_vendor_docs: dict[str, list[tuple[str, str, Optional[date], float]]] = defaultdict(list)
    for _, jp, res in included:
        inv = res.invoice
        did = _doc_id_for(jp, res)
        vkey = (getattr(inv, "vendor_gstin", None) or inv.vendor_name or "unknown").strip().lower()
        d_obj = inv.invoice_date if isinstance(inv.invoice_date, date) else None
        by_vendor_docs[vkey].append((did, inv.invoice_number or "", d_obj, round(inv.total or 0.0, 2)))

    within_7_docs: list[str] = []
    within_7_details: list[dict[str, Any]] = []
    repeat_amt_docs: list[str] = []
    repeat_amt_details: list[dict[str, Any]] = []

    for vkey, entries in by_vendor_docs.items():
        dated_entries = sorted([e for e in entries if e[2] is not None], key=lambda x: x[2])
        for i in range(len(dated_entries) - 1):
            d1, num1, dt1, _ = dated_entries[i]
            d2, num2, dt2, _ = dated_entries[i + 1]
            delta = (dt2 - dt1).days
            if delta <= 7:
                for d in (d1, d2):
                    if d not in within_7_docs:
                        within_7_docs.append(d)
                within_7_details.append({"doc_ids": [d1, d2], "invoice_numbers": [num1, num2], "days_apart": delta})

        amt_map: dict[float, list[tuple[str, str]]] = defaultdict(list)
        for did, num, _, amt in entries:
            amt_map[amt].append((did, num))
        for amt, pairs in amt_map.items():
            if len(pairs) >= 2:
                dids = [p[0] for p in pairs]
                for d in dids:
                    if d not in repeat_amt_docs:
                        repeat_amt_docs.append(d)
                repeat_amt_details.append({"amount": amt, "doc_ids": dids, "invoice_numbers": [p[1] for p in pairs]})

    anomalies.append({
        "rule": "same_vendor_within_7_days",
        "status": "findings" if within_7_docs else "clear",
        "reason": (
            f"{len(within_7_details)} same-vendor invoice pair(s) dated within 7 days."
            if within_7_docs
            else "No same-vendor invoices dated within 7 days."
        ),
        "doc_ids": within_7_docs,
        "details": within_7_details,
    })
    anomalies.append({
        "rule": "repeated_identical_amounts",
        "status": "findings" if repeat_amt_docs else "clear",
        "reason": (
            f"{len(repeat_amt_details)} repeated identical amount group(s) from the same vendor."
            if repeat_amt_docs
            else "No repeated identical amounts from the same vendor."
        ),
        "doc_ids": repeat_amt_docs,
        "details": repeat_amt_details,
    })

    # 5e. Amount outliers (robust z-score, only for groups of 5+)
    totals_with_ids = [(_doc_id_for(jp, res), res.invoice.invoice_number or "", round(res.invoice.total or 0.0, 2)) for _, jp, res in included]
    if len(totals_with_ids) < 5:
        anomalies.append({
            "rule": "amount_outliers",
            "status": "not_enough_data",
            "reason": "Not enough data (requires at least 5 invoices for robust z-score).",
            "doc_ids": [],
            "details": [],
        })
    else:
        vals = [t[2] for t in totals_with_ids]
        med = statistics.median(vals)
        mad = statistics.median([abs(v - med) for v in vals])
        if mad == 0:
            anomalies.append({
                "rule": "amount_outliers",
                "status": "not_enough_data",
                "reason": "Not enough data (median absolute deviation is 0).",
                "doc_ids": [],
                "details": [],
            })
        else:
            out_docs: list[str] = []
            out_details: list[dict[str, Any]] = []
            for did, num, val in totals_with_ids:
                rz = round(0.6745 * (val - med) / mad, 2)
                if abs(rz) > 3.5:
                    out_docs.append(did)
                    out_details.append({"document_id": did, "invoice_number": num, "total": val, "robust_z": rz})
            anomalies.append({
                "rule": "amount_outliers",
                "status": "findings" if out_docs else "clear",
                "reason": (
                    f"{len(out_docs)} amount outlier(s) with |robust_z| > 3.5."
                    if out_docs
                    else "No amount outliers (|robust_z| <= 3.5 across all invoices)."
                ),
                "doc_ids": out_docs,
                "details": out_details,
            })

    # 5f. Date outliers or future dates
    today = date.today()
    dated_list = [
        (_doc_id_for(jp, res), res.invoice.invoice_number or "", res.invoice.invoice_date)
        for _, jp, res in included
        if isinstance(res.invoice.invoice_date, date)
    ]
    date_anom_docs: list[str] = []
    date_anom_details: list[dict[str, Any]] = []
    if len(dated_list) < 2:
        anomalies.append({
            "rule": "date_outliers_or_future",
            "status": "not_enough_data",
            "reason": "Not enough data (requires at least 2 dated invoices).",
            "doc_ids": [],
            "details": [],
        })
    else:
        ordinals = sorted(d[2].toordinal() for d in dated_list)
        med_ord = ordinals[len(ordinals) // 2]
        for did, num, dt in dated_list:
            if dt > today:
                date_anom_docs.append(did)
                date_anom_details.append({"document_id": did, "invoice_number": num, "date": dt.isoformat(), "issue": "future_date"})
            elif len(dated_list) >= 3 and abs(dt.toordinal() - med_ord) > 365:
                date_anom_docs.append(did)
                date_anom_details.append({"document_id": did, "invoice_number": num, "date": dt.isoformat(), "issue": "outside_cluster_gt_365d"})
        anomalies.append({
            "rule": "date_outliers_or_future",
            "status": "findings" if date_anom_docs else "clear",
            "reason": (
                f"{len(date_anom_docs)} invoice(s) have future or >365-day outlier dates."
                if date_anom_docs
                else "No future dates or >365-day date outliers."
            ),
            "doc_ids": date_anom_docs,
            "details": date_anom_details,
        })

    # 5g. Every validate.py warning (including line_quantity_times_price)
    val_docs: list[str] = []
    val_details: list[dict[str, Any]] = []
    for _, jp, res in included:
        issues = res.validation_issues or []
        if issues:
            did = _doc_id_for(jp, res)
            val_docs.append(did)
            for iss in issues:
                val_details.append({
                    "document_id": did,
                    "invoice_number": res.invoice.invoice_number or "",
                    "check": getattr(iss, "check", "unknown"),
                    "severity": getattr(iss, "severity", "warning"),
                    "message": getattr(iss, "message", ""),
                })
    anomalies.append({
        "rule": "validation_warnings",
        "status": "findings" if val_docs else "clear",
        "reason": (
            f"{len(val_details)} validation warning(s) across {len(val_docs)} document(s)."
            if val_docs
            else "Zero validation warnings across included documents."
        ),
        "doc_ids": val_docs,
        "details": val_details,
    })

    # 6. GL review
    gl_review = [
        {
            "document_id": _doc_id_for(jp, res),
            "invoice_number": res.invoice.invoice_number or "",
            "vendor": res.invoice.vendor_name or "Unknown Vendor",
            "gl_category": getattr(res.invoice, "gl_category", None) or "Other",
            "first_line_item": res.invoice.line_items[0].description if res.invoice.line_items else "",
        }
        for _, jp, res in included
    ]

    # 7. Not determinable (computed from data)
    checked_fields = ("vendor_gstin", "buyer_gstin", "buyer_name", "billing_address", "place_of_supply", "invoice_date", "invoice_number", "subtotal", "tax", "total")
    missing_fields_per_doc: list[dict[str, Any]] = []
    raw_text_unextracted: dict[str, list[str]] = defaultdict(list)

    for sp, jp, res in included:
        inv = res.invoice
        did = _doc_id_for(jp, res)
        missing = [f for f in checked_fields if getattr(inv, f, None) in (None, "")]
        if missing:
            missing_fields_per_doc.append({
                "document_id": did,
                "invoice_number": inv.invoice_number or "",
                "missing": missing,
            })
        raw_low = rag.get_cached_raw_text(sp, jp, res).lower()
        for field_key, kws in RAW_TEXT_UNEXTRACTED_PATTERNS.items():
            if any(kw in raw_low for kw in kws):
                raw_text_unextracted[field_key].append(did)

    anomaly_doc_ids: list[str] = []
    for a in anomalies:
        if a["status"] == "findings":
            for d in a["doc_ids"]:
                if d not in anomaly_doc_ids:
                    anomaly_doc_ids.append(d)

    return {
        "excluded_rule": "Excludes rejected and duplicate invoices (matches Totals_by_Currency)",
        "doc_ids": included_ids,
        "anomaly_doc_ids": anomaly_doc_ids,
        "scope": {
            "total_count": len(all_results),
            "included_count": len(included),
            "excluded_count": len(rejected_ids) + len(duplicate_ids) + len(date_out_ids),
            "total_spend": total_spend,
            "total_tax": round(sum((res.invoice.tax or 0.0) for _, _, res in included), 2),
            "included_doc_ids": included_ids,
            "rejected": {"count": len(rejected_ids), "doc_ids": rejected_ids},
            "duplicates": {"count": len(duplicate_ids), "doc_ids": duplicate_ids},
            "outside_date_range": {"count": len(date_out_ids), "doc_ids": date_out_ids},
            "date_from": date_from,
            "date_to": date_to,
        },
        "vendors": vendors_list,
        "monthly": monthly_list,
        "gst": {
            "documents": gst_docs,
            "totals_by_tax_type": list(by_tax_type.values()),
            "totals_by_effective_rate": list(by_eff_rate.values()),
            "igst_doc_ids": igst_doc_ids,
        },
        "marketplace_fees": marketplace_fees,
        "anomalies": anomalies,
        "gl_review": gl_review,
        "not_determinable": {
            "missing_fields_per_doc": missing_fields_per_doc,
            "raw_text_present_not_extracted": [
                {"field": k, "doc_ids": v, "count": len(v)}
                for k, v in sorted(raw_text_unextracted.items())
            ],
            "schema_lacks": list(SCHEMA_LACKS_CONCEPTS),
        },
    }
