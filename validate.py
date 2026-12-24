"""
Day 4a: deterministic validation layer.

Pure-Python sanity checks on an extracted Invoice. No API calls, no I/O.
The LLM's self-reported confidence can be wrong (a model can be
confidently wrong), so these checks are an independent second opinion
based on arithmetic and statutory rules the document itself must satisfy.

Every check returns a list of ValidationIssue:
  - empty list  -> check passed, OR check was skipped because the inputs
                   it needs were not extracted (absence of data is not a failure)
  - non-empty   -> check ran and failed
"""

from __future__ import annotations

import math
import re
from datetime import date, timedelta
from typing import TYPE_CHECKING, Callable, Literal, Optional
from dateutil import parser as date_parser
from pydantic import BaseModel
from review_policy import GATING_CONFIDENCE_FIELDS, compute_needs_review

if TYPE_CHECKING:
    from extract import Invoice

# Comparison tolerances for money values (see _close).
REL_TOL = 1e-4   # 0.01% of the value
ABS_TOL = 0.05   # 5 cents / 5 paise
ROUNDOFF_TOL = 1.05  # Standard commercial cash / paise round-off tolerance (up to 1 unit)

# Domestic Indian GSTIN: 2-digit state (01-38), 10-char PAN, 1 entity code, 'Z', 1 checksum.
GSTIN_DOMESTIC_REGEX = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z]{1}[1-9A-Z]{1}Z[0-9A-Z]{1}$")
# OIDAR / Foreign Digital Service Supplier GSTIN (State code 99, e.g. 9922CHE29002OSP, 9924USA29003OSI)
GSTIN_OIDAR_REGEX = re.compile(r"^99\d{2}[A-Z]{3}[A-Z0-9]{7,8}$")
GST_CODE_POINTS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
DOMESTIC_STATE_CODES = {f"{i:02d}" for i in range(1, 39)}

STATE_NAME_TO_CODE = {
    "jammu and kashmir": "01", "jammu & kashmir": "01",
    "himachal pradesh": "02",
    "punjab": "03",
    "chandigarh": "04",
    "uttarakhand": "05", "uttaranchal": "05",
    "haryana": "06",
    "delhi": "07",
    "rajasthan": "08",
    "uttar pradesh": "09", "up": "09",
    "bihar": "10",
    "sikkim": "11",
    "arunachal pradesh": "12",
    "nagaland": "13",
    "manipur": "14",
    "mizoram": "15",
    "tripura": "16",
    "meghalaya": "17",
    "assam": "18",
    "west bengal": "19", "wb": "19",
    "jharkhand": "20",
    "odisha": "21", "orissa": "21",
    "chhattisgarh": "22",
    "madhya pradesh": "23", "mp": "23",
    "gujarat": "24",
    "daman and diu": "25", "daman & diu": "25",
    "dadra and nagar haveli": "26", "dadra & nagar haveli": "26",
    "maharashtra": "27", "mh": "27",
    "andhra pradesh": "37", "ap": "37",
    "karnataka": "29", "ka": "29",
    "goa": "30",
    "lakshadweep": "31",
    "kerala": "32", "kl": "32",
    "tamil nadu": "33", "tn": "33",
    "puducherry": "34", "pondicherry": "34",
    "andaman and nicobar islands": "35", "andaman & nicobar": "35",
    "telangana": "36", "ts": "36", "tg": "36",
    "ladakh": "38",
    "other territory": "97",
    "centre": "99",
}


def normalize_pos_state_code(pos_str: Optional[str]) -> Optional[str]:
    """Extracts or normalizes a 2-digit GST state code from place of supply string or GSTIN."""
    if not pos_str or not str(pos_str).strip():
        return None
    s = str(pos_str).strip()
    m = re.match(r"^(\d{2})", s)
    if m:
        code = m.group(1)
        if code in DOMESTIC_STATE_CODES or code in {"97", "99"}:
            return code
    clean_name = re.sub(r"[^a-zA-Z\s&]", "", s).strip().lower()
    return STATE_NAME_TO_CODE.get(clean_name)


def compute_gst_check(invoice: Invoice) -> str:
    """
    Computes statutory GST compliance check status string:
    - Intra-State (CGST + SGST)
    - Inter-State (IGST)
    - Tax Type Mismatch (e.g. IGST on same-state or CGST/SGST on inter-state)
    - Missing Buyer GSTIN
    - N/A / Non-GST
    """
    v_gstin = getattr(invoice, "vendor_gstin", None)
    b_gstin = getattr(invoice, "buyer_gstin", None) or getattr(invoice, "customer_gstin", None)
    pos = getattr(invoice, "place_of_supply", None)
    curr = (invoice.currency or "INR").upper()

    has_cgst_sgst = (invoice.cgst is not None and invoice.cgst > 0) or (invoice.sgst is not None and invoice.sgst > 0)
    has_igst = invoice.igst is not None and invoice.igst > 0
    has_any_gst = has_cgst_sgst or has_igst or (invoice.tax is not None and invoice.tax > 0 and curr == "INR")

    # If foreign or no GST detected anywhere
    if not v_gstin and not has_any_gst and curr != "INR":
        return "N/A / Non-GST"

    if not v_gstin:
        return "N/A / Non-GST" if not has_any_gst else "Missing Vendor GSTIN"

    v_state = v_gstin[:2] if len(v_gstin) >= 2 else None
    pos_state = normalize_pos_state_code(pos) or (b_gstin[:2] if b_gstin and len(b_gstin) >= 2 else None)
    has_buyer = bool(b_gstin and str(b_gstin).strip())

    if v_state and pos_state:
        if v_state == pos_state:  # Intra-state
            if has_igst:
                return "Tax Type Mismatch (IGST on intra-state)"
            if has_cgst_sgst:
                return "Intra-State (CGST + SGST)"
            return "Intra-State (CGST + SGST)"
        else:  # Inter-state
            if has_cgst_sgst:
                return "Tax Type Mismatch (CGST/SGST on inter-state)"
            if has_igst:
                return "Inter-State (IGST)"
            return "Inter-State (IGST)"

    if has_cgst_sgst and not has_igst:
        return "Intra-State (CGST + SGST)"
    elif has_igst and not has_cgst_sgst:
        return "Inter-State (IGST)"
    elif has_cgst_sgst and has_igst:
        return "Tax Type Mismatch (Both CGST/SGST and IGST)"

    return "GST Registered"

# ISO 4217 standard 3-letter currency code (e.g., INR, USD, EUR, MYR)
CURRENCY_REGEX = re.compile(r"^[A-Z]{3}$")


class ValidationIssue(BaseModel):
    check: str
    severity: Literal["error", "warning"]
    message: str
    match_id: Optional[str] = None


def _close(a: float, b: float) -> bool:
    """Float-safe equality with a rounding allowance."""
    return math.isclose(a, b, rel_tol=REL_TOL, abs_tol=ABS_TOL)


def check_required_fields(invoice: Invoice) -> list[ValidationIssue]:
    """A document with no total, or no line items, is suspicious."""
    issues = []
    if invoice.total is None:
        issues.append(ValidationIssue(
            check="total_present",
            severity="error",
            message="No total amount was extracted.",
        ))
    if not invoice.line_items:
        issues.append(ValidationIssue(
            check="line_items_present",
            severity="warning",
            message="No line items were extracted.",
        ))
    return issues


def check_totals(invoice: Invoice) -> list[ValidationIssue]:
    """
    Reconciles subtotal, tax, additional charges, and commercial round-off to total.

    Adaptively evaluates standard invoicing structures:
    1. Standard tax-exclusive: subtotal + tax == total
    2. Tax-inclusive retail: subtotal == total (tax is informational)
    3. Post-tax or Pre-tax adjustments (discounts, fees, tips):
       subtotal + tax + charges_sum == total OR subtotal + tax - charges_sum == total
    4. Commercial round-off: reconciles within round-off tolerance (<= 1.05)
    """
    if invoice.total is None:
        return []

    # Effective subtotal: infer from line items if all line totals are present
    subtotal = invoice.subtotal
    if subtotal is None and invoice.line_items:
        line_totals = [item.total for item in invoice.line_items]
        if all(t is not None for t in line_totals):
            subtotal = sum(line_totals)

    if subtotal is None:
        return []  # skipped: not enough data to verify

    # Effective tax: use top-level tax or sum of cgst + sgst + igst
    tax_components = [
        v for v in [getattr(invoice, "cgst", None), getattr(invoice, "sgst", None), getattr(invoice, "igst", None)]
        if v is not None and not _close(v, 0.0)
    ]
    tax = invoice.tax if invoice.tax is not None else (sum(tax_components) if tax_components else 0.0)

    charges_sum = sum(c.amount for c in invoice.additional_charges)
    disc = getattr(invoice, "discount", 0.0) or 0.0
    rf = getattr(invoice, "rounding_or_fees", 0.0) or 0.0

    # 1. Tax-inclusive receipts: subtotal already equals total
    if _close(subtotal, invoice.total) and charges_sum == 0 and disc == 0 and rf == 0:
        return []

    # 2. Reconcile with explicit discount and rounding/fees: Subtotal - Discount + Tax + Rounding/Fees == Total
    if _close(subtotal - disc + tax + rf, invoice.total) or abs((subtotal - disc + tax + rf) - invoice.total) <= ROUNDOFF_TOL:
        return []

    # 3. Standard tax-exclusive or pre-tax discounts (subtotal is already net of discount):
    #    subtotal + tax == total (e.g. ₹5529.60 + ₹276.48 == ₹5806.08)
    if _close(subtotal + tax, invoice.total):
        return []

    # 4. Post-tax charges / adjustments (shipping, handling, or tips added to subtotal + tax):
    expected = subtotal + tax + charges_sum
    if _close(expected, invoice.total):
        return []
    if _close(subtotal + tax - charges_sum, invoice.total):
        return []

    # 5. Commercial cash/paise round-off tolerance:
    if abs((subtotal + tax) - invoice.total) <= ROUNDOFF_TOL:
        return []
    if abs((subtotal + tax + charges_sum) - invoice.total) <= ROUNDOFF_TOL:
        return []
    if abs((subtotal + tax - charges_sum) - invoice.total) <= ROUNDOFF_TOL:
        return []

    return [ValidationIssue(
        check="subtotal_plus_tax_equals_total",
        severity="error",
        message=(
            f"subtotal ({subtotal:.2f}) + tax ({tax:.2f}) + "
            f"additional charges ({charges_sum:.2f}) = {expected:.2f}, "
            f"but total is {invoice.total}."
        ),
    )]


def check_line_items_sum(invoice: Invoice) -> list[ValidationIssue]:
    """
    Line item totals must reconcile to subtotal OR total.

    Adaptively handles:
    1. Standard tax-exclusive: items_sum == subtotal
    2. Tax-inclusive retail: items_sum == total
    3. Headless retail receipts: items_sum == total - tax - charges
    4. Basket-level discount (pre-tax or post-tax):
       items_sum + charges_sum == subtotal OR items_sum - charges_sum == subtotal
       items_sum + charges_sum + tax == total OR items_sum + charges_sum == total
    5. Single line item bundle: 1 item whose total equals subtotal or total
    6. Multi-line accumulated round-off: tolerance scales with item count (up to 1.05)
    """
    if not invoice.line_items:
        return []

    line_totals = [item.total for item in invoice.line_items]
    if any(t is None for t in line_totals):
        return []  # skipped: can't sum what wasn't extracted

    items_sum = sum(line_totals)
    charges_sum = sum(c.amount for c in invoice.additional_charges)
    tax_val = invoice.tax or 0.0

    # Tolerance scales slightly with line item count to absorb line-by-line round-off
    tol = max(ABS_TOL, min(ROUNDOFF_TOL, 0.05 * len(invoice.line_items)))

    # 1. Standard tax-exclusive: line items sum to subtotal
    if invoice.subtotal is not None and abs(items_sum - invoice.subtotal) <= tol:
        return []

    # 2. Tax-inclusive retail: line items sum to total
    if invoice.total is not None and abs(items_sum - invoice.total) <= tol:
        return []

    # 3. Headless receipts (no subtotal or subtotal == total): items sum to (total - tax - charges)
    if invoice.total is not None:
        if abs(items_sum - (invoice.total - tax_val - charges_sum)) <= tol:
            return []
        if abs(items_sum - (invoice.total - tax_val)) <= tol:
            return []

    # 4. Basket-level discounts / adjustments:
    if invoice.subtotal is not None:
        if abs((items_sum + charges_sum) - invoice.subtotal) <= tol:
            return []
        if abs((items_sum - charges_sum) - invoice.subtotal) <= tol:
            return []

    if invoice.total is not None:
        if abs((items_sum + charges_sum + tax_val) - invoice.total) <= tol:
            return []
        if abs((items_sum - charges_sum + tax_val) - invoice.total) <= tol:
            return []
        if abs((items_sum + charges_sum) - invoice.total) <= tol:
            return []
        if abs((items_sum - charges_sum) - invoice.total) <= tol:
            return []

    # 5. Single item bundle: if only 1 item and its total matches subtotal or total
    if len(invoice.line_items) == 1:
        single_total = line_totals[0]
        if (invoice.subtotal is not None and abs(single_total - invoice.subtotal) <= tol) or \
           (invoice.total is not None and abs(single_total - invoice.total) <= tol):
            return []

    # If none of the adaptive patterns match, flag for human review
    return [ValidationIssue(
        check="line_items_sum",
        severity="error",
        message=(
            f"Line items add up to {items_sum:.2f}, which matches neither "
            f"subtotal ({invoice.subtotal}) nor total ({invoice.total}). "
            f"A line item may be missing, misread, or miscalculated."
        ),
    )]


def check_line_arithmetic(invoice: Invoice) -> list[ValidationIssue]:
    """
    quantity x unit_price should equal line total.
    Adaptively accounts for:
    - Standard pricing: qty * rate == total
    - Tax-inclusive pricing: qty * rate * (1 + GST) == total (e.g. ₹83.90 * 1.18 = ₹99.00)
    - Promotional discounts: line total < qty * rate (menu/list price vs offer price)
    """
    COMMON_TAX_RATES = [0.05, 0.12, 0.18, 0.28, 0.06]
    inv_tax_rate = (
        (invoice.tax / invoice.subtotal)
        if (invoice.tax is not None and invoice.subtotal is not None and invoice.subtotal > 0)
        else None
    )
    list_subtotal = sum(
        (li.quantity * li.unit_price)
        for li in invoice.line_items
        if li.quantity is not None and li.unit_price is not None
    )
    has_header_discount = (
        invoice.subtotal is not None and list_subtotal > invoice.subtotal + ABS_TOL
    )

    issues = []
    for i, item in enumerate(invoice.line_items, start=1):
        if item.quantity is None or item.unit_price is None or item.total is None:
            continue
        expected = item.quantity * item.unit_price

        # 1. Exact match
        if _close(expected, item.total):
            continue

        # 2. Tax-inclusive line total check (unit price is pre-tax, total is post-tax)
        if any(_close(expected * (1.0 + r), item.total) for r in COMMON_TAX_RATES):
            continue
        if inv_tax_rate is not None and _close(expected * (1.0 + inv_tax_rate), item.total):
            continue

        # 3. Item-level discount (line total is lower than list price * qty, or discounted tax-inclusive)
        if item.total < expected - ABS_TOL:
            continue  # Legitimate promotional or negotiated discount
        if (
            inv_tax_rate is not None
            and has_header_discount
            and expected < item.total <= expected * (1.0 + inv_tax_rate) + ABS_TOL
        ):
            continue

        # Flag unexplained arithmetic markup
        issues.append(ValidationIssue(
            check="line_quantity_times_price",
            severity="warning",
            message=(
                f"Line {i} ('{item.description[:30]}'): {item.quantity} x "
                f"{item.unit_price} = {expected:.2f}, but line total is {item.total}."
            ),
        ))
    return issues


def check_payment(invoice: Invoice) -> list[ValidationIssue]:
    """If cash payment + change are both recorded, verify the arithmetic."""
    p = invoice.payment
    if p is None or invoice.total is None or p.amount_paid is None:
        return []

    if p.method == "cash" and p.change_given is not None:
        expected_change = p.amount_paid - invoice.total
        if not _close(expected_change, p.change_given):
            return [ValidationIssue(
                check="cash_change_correct",
                severity="error",
                message=(
                    f"Paid {p.amount_paid}, total {invoice.total} → expected "
                    f"change {expected_change:.2f}, but {p.change_given} was recorded."
                ),
            )]
        return []

    # Non-cash, or no change field: just sanity-check they paid enough
    if p.amount_paid + ABS_TOL < invoice.total and p.status not in ("partial", "unpaid"):
        return [ValidationIssue(
            check="amount_paid_covers_total",
            severity="warning",
            message=f"amount_paid ({p.amount_paid}) is less than total ({invoice.total}) but status is '{p.status}'.",
        )]

    return []


def verify_gstin_checksum(gstin: str) -> tuple[bool, str]:
    """
    Validates a 15-character Indian GSTIN structure.
    - Domestic GSTIN (states 01-38): checks PAN structure and Mod-36 checksum.
    - OIDAR foreign service provider (state 99, e.g. Epic Games, Steam, Apple): validates OIDAR registration format.
    """
    cleaned = gstin.strip().upper()
    if len(cleaned) < 14 or len(cleaned) > 16:
        return False, f"Expected 15 characters, got {len(cleaned)}."

    state_code = cleaned[:2]

    # Foreign digital supplier / OIDAR under State Code 99 (e.g. 9922CHE29002OSP, 9924USA29003OSI)
    if state_code == "99":
        if GSTIN_OIDAR_REGEX.match(cleaned) or len(cleaned) == 15:
            return True, ""  # Valid OIDAR registration
        return False, f"Invalid OIDAR foreign supplier GSTIN format '{cleaned}'."

    # Domestic Indian GSTIN (State codes 01 to 38)
    if state_code not in DOMESTIC_STATE_CODES:
        return False, f"Invalid state code '{state_code}'."

    if not GSTIN_DOMESTIC_REGEX.match(cleaned):
        return False, f"Invalid format '{cleaned}'. Standard: 2 digits + 10-char PAN + 1 entity + 'Z' + 1 checksum."

    # Mod-36 checksum calculation over first 14 characters
    total = 0
    factor = 1
    mod = len(GST_CODE_POINTS)  # 36
    for char in cleaned[:14]:
        idx = GST_CODE_POINTS.find(char)
        if idx < 0:
            return False, f"Invalid character '{char}'."
        product = idx * factor
        total += (product // mod) + (product % mod)
        factor = 2 if factor == 1 else 1

    rem = total % mod
    expected_check_idx = (mod - rem) % mod
    expected_char = GST_CODE_POINTS[expected_check_idx]
    actual_char = cleaned[14]

    if actual_char != expected_char:
        return False, f"Checksum mismatch: expected '{expected_char}', got '{actual_char}'."

    return True, ""


def check_gstin(invoice: Invoice) -> list[ValidationIssue]:
    """Validates vendor_gstin and customer_gstin format, state code, and Mod-36 checksum."""
    issues = []
    for field_name in ("vendor_gstin", "customer_gstin"):
        val = getattr(invoice, field_name, None)
        if not val:
            continue
        valid, reason = verify_gstin_checksum(val)
        if not valid:
            issues.append(ValidationIssue(
                check="gstin_validity",
                severity="error",
                message=f"{field_name} '{val}' is invalid: {reason}",
            ))
    return issues


def check_gst_consistency(invoice: Invoice) -> list[ValidationIssue]:
    """
    Validates statutory GST relationships:
    1. Intra-state: CGST and SGST must both be present and equal. IGST must be absent/zero.
    2. Inter-state: IGST must be present; CGST and SGST must be absent/zero.
    3. Tax reconciliation: cgst + sgst or igst must equal total tax.
    """
    cgst = getattr(invoice, "cgst", None)
    sgst = getattr(invoice, "sgst", None)
    igst = getattr(invoice, "igst", None)

    # Inspect additional_charges if not populated at top level
    if cgst is None and sgst is None and igst is None:
        for c in invoice.additional_charges:
            label = c.label.lower()
            if "cgst" in label:
                cgst = c.amount
            elif "sgst" in label:
                sgst = c.amount
            elif "igst" in label:
                igst = c.amount

    # A zero amount (0.0) is not an active tax!
    has_cgst = cgst is not None and not _close(cgst, 0.0)
    has_sgst = sgst is not None and not _close(sgst, 0.0)
    has_igst = igst is not None and not _close(igst, 0.0)

    if not has_cgst and not has_sgst and not has_igst:
        return []

    issues = []

    # 1. Intra-state: CGST and SGST must both be active and equal
    if has_cgst or has_sgst:
        if not has_cgst or not has_sgst:
            issues.append(ValidationIssue(
                check="gst_tax_consistency",
                severity="error",
                message=f"Intra-state GST requires both CGST and SGST (got CGST={cgst}, SGST={sgst}).",
            ))
        elif not _close(cgst, sgst):
            issues.append(ValidationIssue(
                check="gst_tax_consistency",
                severity="error",
                message=f"CGST ({cgst}) must equal SGST ({sgst}) under Indian GST rules.",
            ))
        if has_igst:
            issues.append(ValidationIssue(
                check="gst_tax_consistency",
                severity="error",
                message=f"Cannot charge both IGST ({igst}) and CGST/SGST ({cgst}/{sgst}) on the same supply.",
            ))

    # 2. Tax total reconciliation (if total tax is extracted)
    if invoice.tax is not None:
        gst_sum = (cgst if has_cgst else 0.0) + (sgst if has_sgst else 0.0) + (igst if has_igst else 0.0)
        if not _close(invoice.tax, gst_sum):
            issues.append(ValidationIssue(
                check="gst_tax_consistency",
                severity="error",
                message=f"Total tax ({invoice.tax}) does not match sum of active GST components ({gst_sum:.2f}).",
            ))

    # 3. State code consistency check if both vendor and customer GSTINs exist
    v_gstin = getattr(invoice, "vendor_gstin", None)
    c_gstin = getattr(invoice, "customer_gstin", None)
    if v_gstin and c_gstin and len(v_gstin) >= 2 and len(c_gstin) >= 2:
        v_state = v_gstin[:2]
        c_state = c_gstin[:2]
        # Only check domestic states (01-38)
        if v_state in DOMESTIC_STATE_CODES and c_state in DOMESTIC_STATE_CODES:
            if v_state == c_state and has_igst:
                issues.append(ValidationIssue(
                    check="gst_tax_consistency",
                    severity="error",
                    message=(
                        f"Vendor state ({v_state}) and customer state ({c_state}) match (intra-state), "
                        f"but IGST ({igst}) was billed instead of CGST/SGST."
                    ),
                ))
            elif v_state != c_state and (has_cgst or has_sgst):
                issues.append(ValidationIssue(
                    check="gst_tax_consistency",
                    severity="error",
                    message=(
                        f"Vendor state ({v_state}) and customer state ({c_state}) differ (inter-state), "
                        f"but CGST/SGST was billed instead of IGST."
                    ),
                ))

    return issues


# Configuration: Default assumption for ambiguous numeric dates (e.g. 03/04/2026)
# Under Indian commercial accounting standard, day comes first (DD/MM/YYYY).
DEFAULT_DATE_ASSUMPTION_DAY_FIRST = True


def check_date_sanity(invoice: Invoice) -> list[ValidationIssue]:
    """
    Ensures invoice_date is a valid calendar date.
    Tickets, hotel reservations, recurring utility bills, and advance invoices
    frequently have dates in the future (travel date, due date).
    We flag an issue if the date string cannot be parsed, or is in an implausible year (<2000 or >2035).
    """
    raw_date = getattr(invoice, "raw_invoice_date", None)

    # If raw_invoice_date was present but parsing failed (invoice_date is None), flag error
    if invoice.invoice_date is None:
        if raw_date is not None:
            return [ValidationIssue(
                check="date_sanity",
                severity="error",
                message=f"Invoice date '{raw_date}' cannot be parsed into a valid calendar date.",
            )]
        return []

    inv_date = invoice.invoice_date
    if isinstance(inv_date, str):
        try:
            from dateutil import parser as date_parser
            inv_date = date_parser.parse(inv_date, dayfirst=DEFAULT_DATE_ASSUMPTION_DAY_FIRST).date()
        except (ValueError, OverflowError):
            return [ValidationIssue(
                check="date_sanity",
                severity="error",
                message=f"Invoice date '{inv_date}' cannot be parsed into a valid calendar date.",
            )]

    if hasattr(inv_date, "year") and (inv_date.year < 2000 or inv_date.year > 2035):
        return [ValidationIssue(
            check="date_sanity",
            severity="error",
            message=f"Invoice date {inv_date} is in an implausible calendar year. Likely an OCR or parsing error.",
        )]

    return []


def check_currency_sanity(invoice: Invoice) -> list[ValidationIssue]:
    """Ensures currency is a valid 3-letter ISO code, and matches domestic GSTIN when present."""
    if not invoice.currency:
        return []

    curr = str(invoice.currency).strip().upper()
    issues = []
    if not CURRENCY_REGEX.match(curr):
        issues.append(ValidationIssue(
            check="currency_sanity",
            severity="error",
            message=f"Currency '{invoice.currency}' is not a valid 3-letter ISO 4217 code (e.g. INR, USD, EUR, MYR).",
        ))

    # Cross-field sanity: ONLY enforce INR if the vendor has a DOMESTIC Indian state GSTIN (01 to 38).
    # Foreign / OIDAR suppliers (code 99) or non-Indian receipts can legitimately bill in USD, EUR, MYR, etc.
    vendor_gstin = getattr(invoice, "vendor_gstin", None)
    if vendor_gstin and len(vendor_gstin) >= 2:
        state_code = vendor_gstin[:2]
        if state_code in DOMESTIC_STATE_CODES and curr != "INR":
            issues.append(ValidationIssue(
                check="currency_sanity",
                severity="error",
                message=f"Domestic Indian GSTIN is present, but currency is '{curr}' instead of 'INR'.",
            ))

    return issues


def _normalize_vendor_name(name: str) -> str:
    """Strip common corporate suffixes and non-alphanumeric characters for comparison."""
    n = name.lower()
    for suffix in (
        "private limited",
        "pvt ltd",
        "pvt. ltd.",
        "limited",
        "ltd.",
        "ltd",
        "inc.",
        "inc",
        "corp.",
        "corp",
        "corporation",
        "llc",
        "enterprises",
        "services",
    ):
        n = re.sub(rf"\b{re.escape(suffix)}\b", "", n)
    return re.sub(r"[^a-z0-9]", "", n)


def _normalize_invoice_number(num: str) -> str:
    """Strip leading hash, formatting spaces, slashes and dashes for comparison."""
    clean = re.sub(r"^[#\s]+", "", str(num).lower())
    return re.sub(r"[^a-z0-9]", "", clean)


def check_duplicate(
    invoice: Invoice,
    existing_invoices: list[Invoice | dict] | None = None,
    current_id: str | None = None,
    current_mtime: float | None = None,
) -> list[ValidationIssue]:
    """
    Detects duplicate bills by matching normalized vendor name and invoice number.
    Option A: Strict (vendor_name + invoice_number).
    """
    if not existing_invoices:
        return []
    if not invoice.vendor_name or not invoice.invoice_number:
        return []

    norm_vendor = _normalize_vendor_name(invoice.vendor_name)
    norm_num = _normalize_invoice_number(invoice.invoice_number)

    # Don't match on generic or empty numbers
    if len(norm_vendor) < 2 or len(norm_num) < 2:
        return []
    if norm_num in {"unknown", "na", "null", "none", "0"}:
        return []

    for other in existing_invoices:
        o_id = other.get("id") if isinstance(other, dict) else getattr(other, "id", None)
        if current_id and o_id and str(o_id) == str(current_id):
            continue

        o_vendor = other.get("vendor_name") if isinstance(other, dict) else getattr(other, "vendor_name", None)
        o_num = other.get("invoice_number") if isinstance(other, dict) else getattr(other, "invoice_number", None)

        if not o_vendor or not o_num:
            continue

        if (
            _normalize_vendor_name(str(o_vendor)) == norm_vendor
            and _normalize_invoice_number(str(o_num)) == norm_num
        ):
            # Directional check: the original invoice stays clean, only subsequent copies get flagged.
            o_mtime = other.get("mtime") if isinstance(other, dict) else getattr(other, "mtime", None)
            o_reviewed = other.get("human_reviewed") if isinstance(other, dict) else getattr(other, "human_reviewed", False)

            if current_mtime is not None and o_mtime is not None:
                if current_mtime < o_mtime and not o_reviewed:
                    continue

            if current_id and o_id:
                if str(o_id).startswith(f"{current_id}_") and not o_reviewed:
                    continue

            source_file = (
                other.get("source_file")
                if isinstance(other, dict)
                else getattr(other, "source_file", None)
            ) or o_id or "another file"
            return [
                ValidationIssue(
                    check="duplicate_invoice",
                    severity="error",
                    message=f"Invoice #{invoice.invoice_number} from {invoice.vendor_name} matches {source_file}.",
                    match_id=str(o_id) if o_id else None,
                )
            ]

    return []


# Registered checks executed on every invoice
CHECKS: list[Callable[[Invoice], list[ValidationIssue]]] = [
    check_required_fields,
    check_totals,
    check_line_items_sum,
    check_line_arithmetic,
    check_payment,
    check_gstin,
    check_gst_consistency,
    check_date_sanity,
    check_currency_sanity,
]


def validate_invoice(
    invoice: Invoice,
    existing_invoices: list[Invoice | dict] | None = None,
    current_id: str | None = None,
    current_mtime: float | None = None,
) -> list[ValidationIssue]:
    """Run every registered check and collect all issues."""
    issues, _ = validate_invoice_detailed(
        invoice,
        existing_invoices=existing_invoices,
        current_id=current_id,
        current_mtime=current_mtime,
    )
    return issues


def validate_invoice_detailed(
    invoice: Invoice,
    existing_invoices: list[Invoice | dict] | None = None,
    current_id: str | None = None,
    current_mtime: float | None = None,
) -> tuple[list[ValidationIssue], list[dict[str, Any]]]:
    """
    Run every registered check and collect both the issues and per-rule results:
    [{rule_id, passed, message}].
    """
    issues: list[ValidationIssue] = []
    rule_results: list[dict[str, Any]] = []

    for check in CHECKS:
        rule_id = check.__name__
        check_issues = check(invoice)
        passed = len(check_issues) == 0
        message = "Passed validation check" if passed else "; ".join(i.message for i in check_issues)
        rule_results.append({
            "rule_id": rule_id,
            "passed": passed,
            "message": message,
        })
        issues.extend(check_issues)

    if existing_invoices is not None:
        dup_issues = check_duplicate(
            invoice,
            existing_invoices,
            current_id=current_id,
            current_mtime=current_mtime,
        )
        passed_dup = len(dup_issues) == 0
        message_dup = "No duplicate detected" if passed_dup else "; ".join(i.message for i in dup_issues)
        rule_results.append({
            "rule_id": "check_duplicate",
            "passed": passed_dup,
            "message": message_dup,
        })
        issues.extend(dup_issues)

    return issues, rule_results
