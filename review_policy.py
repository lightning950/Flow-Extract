"""
Single source of truth for invoice human review gating rules.
"""

from __future__ import annotations

from typing import Any

# Critical fields where low extraction confidence blocks auto-pass
GATING_CONFIDENCE_FIELDS: frozenset[str] = frozenset({
    "vendor_name",
    "invoice_number",
    "invoice_date",
    "total",
    "tax",
    "cgst",
    "sgst",
    "igst",
    "vendor_gstin",
    "currency",
})


def compute_needs_review(
    issues: list[Any],
    field_confidences: list[Any],
    human_reviewed: bool = False,
    invoice: Any = None,
) -> bool:
    """
    Computes whether an invoice requires human review.

    Rule:
      needs_review = has_errors or ((has_gating_low_confidence or has_nonzero_diff) and not human_reviewed)

    - has_errors: Any validation issue with severity == "error" (always gates,
      even after human review).
    - has_gating_low_confidence: Any critical field with confidence == "low".
      Gates auto-pass until a human reviews/confirms it.
    - has_nonzero_diff: Subtotal - Discount + Tax + Rounding/Fees - Total
      outside +/- 0.01 (gates until human_reviewed).
    - Low confidence on non-gating fields (e.g., customer_gstin) does NOT gate.
    - Medium confidence NEVER gates.
    """
    # 1. Check for blocking validation errors
    has_errors = False
    for issue in issues:
        severity = getattr(issue, "severity", None)
        if severity is None and isinstance(issue, dict):
            severity = issue.get("severity")
        if severity == "error":
            has_errors = True
            break

    # 2. Check for low-confidence on critical gating fields
    has_gating_low_confidence = False
    for fc in field_confidences:
        conf = getattr(fc, "confidence", None)
        field = getattr(fc, "field", None)
        if conf is None and isinstance(fc, dict):
            conf = fc.get("confidence")
            field = fc.get("field")

        if conf and str(conf).lower() == "low" and field in GATING_CONFIDENCE_FIELDS:
            has_gating_low_confidence = True
            break

    # 3. Check for reconciliation Difference outside +/- 0.01
    has_nonzero_diff = False
    if invoice is not None and not human_reviewed:
        tot = getattr(invoice, "total", None) if not isinstance(invoice, dict) else invoice.get("total")
        sub = getattr(invoice, "subtotal", None) if not isinstance(invoice, dict) else invoice.get("subtotal")
        if tot is not None and sub is not None:
            disc = (getattr(invoice, "discount", 0.0) if not isinstance(invoice, dict) else invoice.get("discount", 0.0)) or 0.0
            tax = (getattr(invoice, "tax", 0.0) if not isinstance(invoice, dict) else invoice.get("tax", 0.0)) or 0.0
            rf = (getattr(invoice, "rounding_or_fees", 0.0) if not isinstance(invoice, dict) else invoice.get("rounding_or_fees", 0.0)) or 0.0
            diff = round(float(sub) - float(disc) + float(tax) + float(rf) - float(tot), 4)
            if abs(diff) > 0.01:
                has_nonzero_diff = True

    return has_errors or ((has_gating_low_confidence or has_nonzero_diff) and not human_reviewed)
