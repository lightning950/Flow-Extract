"""
Day 2: LLM extraction.

Takes the normalized IngestedFile objects from ingest.py (text_pdf → text,
scanned_pdf/image → base64 images) and sends each to Gemini with a
structured extraction prompt. The model's JSON response is validated
against a Pydantic schema — if it doesn't match, we know immediately
instead of silently trusting garbage output.
"""

from __future__ import annotations
import base64
import json
import os
import re
import time
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Optional
from google import genai
from google.genai import types
from dotenv import load_dotenv
from pydantic import BaseModel, Field, ValidationError, model_validator
from ingest import IngestedFile, ingest_all_samples
from validate import ValidationIssue, validate_invoice, validate_invoice_detailed, compute_needs_review
from audit_log import append_event
load_dotenv()  # reads .env and sets os.environ from it

# Configuration: Default assumption for ambiguous numeric dates (e.g. 03/04/2026)
# Under Indian commercial accounting standard, day comes first (DD/MM/YYYY).
DEFAULT_DATE_ASSUMPTION_DAY_FIRST = True


def parse_invoice_date(raw_str: Optional[str], day_first: bool = DEFAULT_DATE_ASSUMPTION_DAY_FIRST) -> Optional[date]:
    """
    Parses a raw invoice date string into a calendar date object.
    Strictly preserves ISO 8601 (YYYY-MM-DD) without day-first swapping.
    Uses DD/MM/YYYY for ambiguous numeric dates (e.g. 02/06/2018 -> 2 June 2018).
    Returns None if empty, unparseable, or implausible.
    """
    if not raw_str or not str(raw_str).strip():
        return None
    s = str(raw_str).strip()

    # 1. ISO format check (YYYY-MM-DD or YYYY/MM/DD): year is first
    iso_match = re.match(r"^(\d{4})[\/\-](\d{1,2})[\/\-](\d{1,2})(?:\s+.*)?$", s)
    if iso_match:
        try:
            return date(int(iso_match.group(1)), int(iso_match.group(2)), int(iso_match.group(3)))
        except ValueError:
            return None

    try:
        from dateutil import parser as date_parser
        dt = date_parser.parse(s, dayfirst=day_first)
        d = dt.date()
        if d.year < 2000 or d.year > 2035:
            return None
        return d
    except Exception:
        return None

_api_key = os.environ.get("GOOGLE_API_KEY") or os.environ.get("GEMINI_API_KEY") or ""
client = genai.Client(api_key=_api_key) if _api_key else None
# Tried in order. If one is overloaded or retired, we move to the next.
MODEL_CHAIN = [
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-3.5-flash",
]

ATTEMPTS_PER_MODEL = 2
RETRY_DELAY_SECONDS = 10
REQUEST_TIMEOUT_MS = 60000

# HTTP status codes worth retrying: rate limit + temporary server-side failures.
TRANSIENT_CODES = {429, 500, 502, 503, 504}

OUTPUT_DIR = Path(__file__).parent / "output"
GL_CATEGORIES = [
    "IT Hardware",
    "Software & SaaS",
    "Telecom & Internet",
    "Travel & Lodging",
    "Food & Dining",
    "Insurance & Finance",
    "Utilities",
    "Other",
]


def infer_gl_category(vendor: Optional[str], text: Optional[str] = None) -> str:
    """Infer controlled GL expense category from vendor name and line item context."""
    comb = f"{vendor or ''} {text or ''}".lower()
    if any(k in comb for k in ["airtel", "jio", "vodafone", "telecom", "fibernet", "broadband", "act ivo"]):
        return "Telecom & Internet"
    if any(k in comb for k in ["zomato", "swiggy", "starbucks", "mcdonald", "burger", "pizza", "restaurant", "cafe", "food", "dining", "subway", "barbeque"]):
        return "Food & Dining"
    if any(k in comb for k in ["uber", "ola", "makemytrip", "indigo", "air india", "vistara", "irctc", "hotel", "travel", "flight", "marriott", "taj"]):
        return "Travel & Lodging"
    if any(k in comb for k in ["aws", "amazon web services", "google cloud", "azure", "github", "openai", "anthropic", "slack", "atlassian", "jira", "notion", "figma", "zoom", "adobe", "saas", "software", "jetbrains"]):
        return "Software & SaaS"
    if any(k in comb for k in ["laptop", "desktop", "monitor", "keyboard", "mouse", "apple", "dell", "lenovo", "hp ", "hardware", "electronics", "croma"]):
        return "IT Hardware"
    if any(k in comb for k in ["hdfc", "icici", "sbi", "insurance", "policy", "premium", "bank", "finance", "loan", "acko"]):
        return "Insurance & Finance"
    if any(k in comb for k in ["electric", "power", "bescom", "water", "gas", "utility", "tneb", "discom"]):
        return "Utilities"
    return "Other"


class LineItem(BaseModel):
    description: str
    quantity: Optional[float] = None
    unit_price: Optional[float] = None
    total: Optional[float] = None
    grouped_with: Optional[str] = None  # used when food items are grouped and billed(combo meal)
    pre_tax_amount: Optional[float] = None
    tax_amount: Optional[float] = None
    gl_category: Optional[str] = None

class AdditionalCharge(BaseModel):
    label: str
    amount: float
    @model_validator(mode="before")
    @classmethod
    def normalize_label_key(cls, data):
        if isinstance(data, dict) and "label" not in data and "description" in data:
            data = {**data, "label": data.pop("description")}
        return data

class Payment(BaseModel):
    method: Optional[str] = None  # cash card upi etc
    status: Optional[str] = None  # paid or not
    amount_paid: Optional[float] = None
    change_given: Optional[float] = None

class Invoice(BaseModel):
    vendor_name: Optional[str] = None
    invoice_date: Optional[date] = None
    raw_invoice_date: Optional[str] = None
    invoice_number: Optional[str] = None
    currency: Optional[str] = None
    pricing_structure: Optional[str] = None
    document_type: Optional[str] = None
    line_items: list[LineItem] = []
    subtotal: Optional[float] = None
    discount: Optional[float] = 0.0
    tax: Optional[float] = None
    additional_charges: list[AdditionalCharge] = []
    rounding_or_fees: Optional[float] = 0.0
    total: Optional[float] = None
    payment: Optional[Payment] = None
    vendor_gstin: Optional[str] = None
    customer_gstin: Optional[str] = None
    buyer_gstin: Optional[str] = None
    buyer_name: Optional[str] = None
    billing_address: Optional[str] = None
    place_of_supply: Optional[str] = None
    gl_category: Optional[str] = "Other"
    cgst: Optional[float] = None
    sgst: Optional[float] = None
    igst: Optional[float] = None

    @model_validator(mode="before")
    def normalize_invoice_date(cls, data: Any) -> Any:
        if isinstance(data, dict):
            raw = data.get("invoice_date")
            raw_orig = data.get("raw_invoice_date")
            # Preserve original raw text if not already populated
            if raw_orig is None and raw is not None:
                data["raw_invoice_date"] = str(raw).strip() if str(raw).strip() else None

            # Parse string date into date object
            if isinstance(raw, str):
                data["invoice_date"] = parse_invoice_date(raw)

            # Synchronize buyer_gstin and customer_gstin
            c_gst = data.get("customer_gstin")
            b_gst = data.get("buyer_gstin")
            if not b_gst and c_gst:
                data["buyer_gstin"] = c_gst
            elif not c_gst and b_gst:
                data["customer_gstin"] = b_gst

            # Infer or validate GL Category
            gl = data.get("gl_category")
            if not gl or gl not in GL_CATEGORIES:
                data["gl_category"] = infer_gl_category(data.get("vendor_name"), str(data.get("line_items") or ""))

            # Auto-infer discount and rounding_or_fees from additional_charges if not explicitly set
            charges = data.get("additional_charges") or []
            if isinstance(charges, list):
                fee_keywords = ("round", "fee", "service", "delivery", "convenience", "packaging", "shipping", "handling", "tip")
                if data.get("discount") is None or data.get("discount") == 0.0:
                    discounts = [
                        abs(c.get("amount", 0.0))
                        for c in charges
                        if isinstance(c, dict)
                        and c.get("amount", 0.0) < 0
                        and "round" not in str(c.get("label", "")).lower()
                    ]
                    if discounts:
                        data["discount"] = round(sum(discounts), 2)
                if data.get("rounding_or_fees") is None or data.get("rounding_or_fees") == 0.0:
                    fees = [
                        c.get("amount", 0.0)
                        for c in charges
                        if isinstance(c, dict)
                        and any(k in str(c.get("label", "")).lower() for k in fee_keywords)
                    ]
                    if fees:
                        data["rounding_or_fees"] = round(sum(fees), 2)
        return data

class FieldConfidence(BaseModel):
    field: str
    confidence: str  # "high" | "medium" | "low"
    reason: Optional[str] = None

class ExtractionResult(BaseModel):
    document_id: Optional[str] = None
    invoice: Invoice
    field_confidences: list[FieldConfidence] = []
    needs_review: bool = False
    validation_issues: list[ValidationIssue] = []
    model_used: Optional[str] = None
    human_reviewed: bool = False
    rejected: bool = False
    rejection_reason: Optional[str] = None
    rejected_at: Optional[str] = None
    imported_at: Optional[str] = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())  

EXTRACTION_PROMPT = """You are extracting structured data from an invoice or receipt.

Return ONLY a valid JSON object — no markdown code fences, no explanation,
no preamble. The JSON must match this exact shape:

{
    "invoice": {
    "vendor_name": string or null,
    "vendor_gstin": string or null,
    "customer_gstin": string or null,
    "buyer_gstin": string or null,
    "buyer_name": string or null,
    "billing_address": string or null,
    "place_of_supply": string or null,
    "gl_category": "IT Hardware" | "Software & SaaS" | "Telecom & Internet" | "Travel & Lodging" | "Food & Dining" | "Insurance & Finance" | "Utilities" | "Other",
    "invoice_date": string or null,
    "invoice_number": string or null,
    "currency": string or null,
    "pricing_structure": "itemized" | "grouped" | "mixed",
    "document_type": "invoice" | "receipt" | "credit_note" | "quote" | "other",
    "line_items": [ ... ],
    "subtotal": number or null,
    "cgst": number or null,
    "sgst": number or null,
    "igst": number or null,
    "tax": number or null,
    "additional_charges": [ ... ],
    "total": number or null,
    "payment": {
      "method": "cash" | "card" | "upi" | "online" | "cheque" | "other" or null,
      "status": "paid" | "unpaid" | "partial" or null,
      "amount_paid": number or null,
      "change_given": number or null
    }
  },
  "field_confidences": [
    {
      "field": "vendor_name" | "invoice_date" | "invoice_number" | "line_items" | "subtotal" | "tax" | "total",
      "confidence": "high" | "medium" | "low",
      "reason": string or null
    }
  ]
}

If a field genuinely isn't present in the document, use null — do not guess
or invent a value.
For "currency", infer it from symbols or text on the document (e.g. "₹" → "INR",
"RM" → "MYR", "$" with no other context → your best guess based on vendor
location). Use the ISO code, not the symbol.

For "vendor_gstin" and "customer_gstin": look for 15-character Indian GST numbers (e.g. "GSTIN", "GST Registration No."). If absent or foreign, leave as null.

For "buyer_name" and "billing_address": extract the billed-to / customer name and full billing address if printed on the document; otherwise use null.

For "cgst", "sgst", "igst": if separate GST amounts are broken down, extract them as numbers. "tax" should reflect the total tax amount.

For "pricing_structure": use "itemized" if every line item has its own price,
"grouped" if multiple items share one combined price, "mixed" if some do and
some don't.

For "grouped_with" on a line item: if this item's price is bundled into
another item's total rather than priced separately, set this to that other
item's description, and leave this item's own "total" as null.

For "additional_charges": include EVERY charge that is added to or subtracted
from subtotal + tax to reach the final total — service charge, delivery fee,
packaging fee, convenience fee, rounding adjustment, etc. Represent a
discount or rounding-down adjustment as a NEGATIVE amount. Each entry must
use the key "label" (not "description") for the charge's name. Do not
include tax here — tax has its own field. If there are no such charges,
return an empty list, not null.

For "payment": only fill in fields that are explicitly printed on the
document (e.g. "Cash Tendered: 50.00", "Change: 31.00", a card/UPI logo
or "Paid via Card"). If the document shows no payment information at
all, leave every field in "payment" as null rather than guessing a
method.

For field_confidences, include ONE entry per top-level field listed above
(vendor_name, invoice_date, invoice_number, line_items, subtotal, tax, total).
Rate confidence "low" whenever: text is blurry/unclear in an image, a
number could plausibly be misread (e.g. a handwritten digit, a smudged
character), the field was inferred rather than directly read, or you are
genuinely unsure. Rate "high" only when the value is clearly and
unambiguously printed. Use "reason" to briefly explain any low or medium
rating — leave it null for high confidence.
"""

def _is_transient(e: Exception) -> bool:
    """Temporary failures worth retrying: overload, rate limit, timeouts."""
    if getattr(e, "code", None) in TRANSIENT_CODES:
        return True
    name = e.__class__.__name__.lower()
    text = str(e).lower()
    return (
        "timeout" in name or "timeout" in text
        or "unavailable" in text or "high demand" in text
    )

def _is_model_unavailable(e: Exception) -> bool:
    """The model itself is gone or closed to us. Retrying it is pointless."""
    return getattr(e, "code", None) == 404 or "no longer available" in str(e).lower()

class RateLimitError(RuntimeError):
    """Raised when Gemini rate limits (HTTP 429 / RESOURCE_EXHAUSTED) exhaust all retries and models."""


def _is_rate_limit(e: Exception | None) -> bool:
    if e is None:
        return False
    if getattr(e, "code", None) == 429:
        return True
    text = str(e).lower()
    return "429" in text or "resource_exhausted" in text or "rate limit" in text


def call_gemini(content_parts: list, config: dict | None = None) -> tuple[str, str]:
    """
    Try each model in MODEL_CHAIN in order. Returns (response_text, model_used).
    """
    if client is None:
        raise RuntimeError("Missing GOOGLE_API_KEY or GEMINI_API_KEY environment variable.")
    last_error = None
    req_config = {"http_options": {"timeout": REQUEST_TIMEOUT_MS}}
    if config:
        req_config.update(config)

    for model_name in MODEL_CHAIN:
        for attempt in range(1, ATTEMPTS_PER_MODEL + 1):
            try:
                response = client.models.generate_content(
                    model=model_name,
                    contents=content_parts,
                    config=req_config,
                )
                return response.text, model_name

            except Exception as e:
                last_error = e

                if _is_model_unavailable(e):
                    print(f"    {model_name} unavailable, trying next model...")
                    break

                if _is_transient(e):
                    if attempt < ATTEMPTS_PER_MODEL:
                        print(f"    {model_name}: transient error ({e.__class__.__name__}), retrying in {RETRY_DELAY_SECONDS}s...")
                        time.sleep(RETRY_DELAY_SECONDS)
                        continue
                    print(f"    {model_name} still failing, trying next model...")
                    break

                raise  # permanent error: don't retry, don't fall back

    if _is_rate_limit(last_error):
        raise RateLimitError(f"Rate limit exhausted across all models: {last_error}") from last_error
    raise RuntimeError(f"All models in MODEL_CHAIN failed. Last error: {last_error}") from last_error

def clean_json_response(raw_text: str) -> str:
    """
    Models sometimes wrap JSON in ```json ... ``` fences even when told
    not to. Strip that off before parsing, rather than trusting the
    prompt instruction alone.
    """
    text = raw_text.strip()
    if text.startswith("```"):
        text = text.split("```")[1]
        if text.startswith("json"):
            text = text[4:]
    return text.strip()

def guess_mime_type(data: bytes) -> str:
    """PNG files start with a fixed 4-byte signature; anything else we send is JPEG."""
    if data.startswith(b"\x89PNG"):
        return "image/png"
    return "image/jpeg"

def extract_invoice(ingested: IngestedFile) -> ExtractionResult | None:
    if (ingested.kind == "text_pdf" or ingested.kind == "email") and ingested.text:
        content_parts = [EXTRACTION_PROMPT, ingested.text]
    else:
        content_parts = [EXTRACTION_PROMPT]
        for img_b64 in ingested.image_b64:
            img_bytes = base64.b64decode(img_b64)
            content_parts.append(
                types.Part.from_bytes(
                    data=img_bytes,
                    mime_type=guess_mime_type(img_bytes),
                )
            )

    raw_response, model_used = call_gemini(content_parts)
    cleaned = clean_json_response(raw_response)

    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError as e:
        print(f"    Failed to parse JSON: {e}")
        print(f"    Raw response was: {raw_response[:200]}")
        return None

    try:
        result = ExtractionResult(**data)
    except ValidationError as e:
        print(f"    Schema validation failed: {e}")
        return None

    # Computed here, not asked of the model — don't trust an LLM to
    # correctly self-aggregate within one response. A dumb, deterministic
    # rule is 100% reliable where an LLM's self-summary isn't.
    result.model_used = model_used
    if not result.imported_at:
        result.imported_at = datetime.now(timezone.utc).isoformat()
    issues, rule_results = validate_invoice_detailed(result.invoice)
    result.validation_issues = issues
    result.needs_review = compute_needs_review(
        result.validation_issues,
        result.field_confidences,
        result.human_reviewed,
        invoice=result.invoice,
    )
    return result

def run_extraction():
    ingested_files = ingest_all_samples()
    OUTPUT_DIR.mkdir(exist_ok=True)

    print(f"\nExtracting {len(ingested_files)} file(s)...\n")

    flagged_files = []
    failed_files = []

    for ingested in ingested_files:
        print(f"Processing {ingested.path.name} ({ingested.kind})...")

        try:
            result = extract_invoice(ingested)
        except Exception as e:
            print(f"    FAILED after retries: {e.__class__.__name__}: {str(e)[:300]}\n")
            failed_files.append(ingested.path.name)
            continue

        if result is None:
            print(f"    FAILED (model output could not be parsed)\n")
            failed_files.append(ingested.path.name)
            continue

        output_path = OUTPUT_DIR / f"{ingested.path.stem}.json"
        output_path.write_text(result.model_dump_json(indent=2))

        # Record audit events for newly processed file
        try:
            _, rule_results = validate_invoice_detailed(result.invoice)
            append_event(
                ingested.path.stem,
                "received",
                actor="system",
                payload={"source_file": ingested.path.name},
                ts=result.imported_at,
            )
            append_event(
                ingested.path.stem,
                "extracted",
                actor="system",
                payload={"model_used": result.model_used},
                ts=result.imported_at,
            )
            append_event(
                ingested.path.stem,
                "validated",
                actor="system",
                payload={"rules": rule_results, "issues_count": len(result.validation_issues)},
                ts=result.imported_at,
            )
        except Exception as audit_err:
            print(f"    [Audit warning] Failed to log events: {audit_err}")

        status = "  ⚠ NEEDS REVIEW" if result.needs_review else ""
        print(f"    Saved → {output_path.name} (via {result.model_used}){status}")

        if result.needs_review:
            flagged_files.append(ingested.path.name)

        low_fields = [fc.field for fc in result.field_confidences if fc.confidence == "low"]
        if low_fields:
            print(f"      low confidence: {', '.join(low_fields)}")
        for issue in result.validation_issues:
            print(f"      [{issue.severity}] {issue.message}")
        print()

        time.sleep(2)

    succeeded = len(ingested_files) - len(failed_files)
    print(f"\nDone: {succeeded} extracted, {len(failed_files)} failed, {len(flagged_files)} flagged for review.")

    if flagged_files:
        print("\nFlagged for review:")
        for f in flagged_files:
            print(f"  - {f}")
    if failed_files:
        print("\nFailed (just re-run to retry these):")
        for f in failed_files:
            print(f"  - {f}")

if __name__ == "__main__":
    run_extraction()