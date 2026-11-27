"""
server.py - FlowExtract Production FastAPI Backend

Exposes REST APIs for:
- Real-time document queue with 1-click loading
- Plain-English issue explanations (zero python syntax)
- High-res PyMuPDF PDF page streaming
- One-click batch accounting export (ZIP with summary + itemized lines)
- Human-in-the-loop audit and correction persistence
"""

from __future__ import annotations

import io
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import pymupdf as fitz
from fastapi import FastAPI, File, HTTPException, Query, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

from api.explainers import humanize_confidence_warning, humanize_issue
from audit_log import append_event, get_events
from review_policy import GATING_CONFIDENCE_FIELDS, compute_needs_review
from extract import ExtractionResult, Invoice, extract_invoice
from ingest import ingest_file, parse_eml_text
from validate import validate_invoice, validate_invoice_detailed, compute_gst_check
from ui_logic import (
    OUTPUT_DIR,
    SAMPLES_DIR,
    compute_kpis,
    find_sample_file,
    generate_export_excel,
    generate_export_zip,
    load_results,
    save_correction,
)

app = FastAPI(
    title="FlowExtract API",
    description="Intelligent AP Extraction & Deterministic Statutory Compliance Engine",
    version="2.0.0",
)

# Enable CORS for Vite / React local frontend
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://localhost:3000", "http://127.0.0.1:5173", "*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health")
def health_check():
    return {"status": "ok", "service": "FlowExtract API"}


@app.get("/api/metrics")
def get_metrics():
    """Returns top executive KPI statistics across all processed documents."""
    results = load_results()
    return compute_kpis(results)


@app.get("/api/invoices")
def list_invoices(
    filter_status: Optional[str] = None,
    search: Optional[str] = None,
):
    """
    Returns high-density queue items for the left pane master document list.
    Enables 1-click document selection without dropdown menus.
    """
    results = load_results()
    items = []

    for src_path, json_path, res in results:
        inv = res.invoice
        is_rejected = getattr(res, "rejected", False)
        rejection_reason = getattr(res, "rejection_reason", None)

        if is_rejected:
            status = "rejected"
        elif res.needs_review:
            status = "needs_review"
        elif res.human_reviewed:
            status = "approved"
        else:
            status = "auto_approved"

        if filter_status and isinstance(filter_status, str):
            fs = filter_status.lower()
            if fs == "needs_review" and (is_rejected or not res.needs_review):
                continue
            if fs == "approved" and (is_rejected or res.needs_review):
                continue
            if fs == "rejected" and not is_rejected:
                continue

        if search and isinstance(search, str):
            q = search.lower().strip()
            v_match = (inv.vendor_name or "").lower()
            n_match = (inv.invoice_number or "").lower()
            if q not in v_match and q not in n_match and q not in json_path.stem.lower():
                continue

        source_type = src_path.suffix.lower().replace(".", "") if src_path else "unknown"
        is_duplicate = False if is_rejected else any(getattr(i, "check", None) == "duplicate_invoice" for i in res.validation_issues)
        inv_date_str = inv.invoice_date.isoformat() if hasattr(inv.invoice_date, "isoformat") else (str(inv.invoice_date) if inv.invoice_date else None)

        fc_list = getattr(res, "field_confidences", []) or []
        low_conf = sum(
            1 for fc in fc_list
            if str(getattr(fc, "confidence", None) or (fc.get("confidence") if isinstance(fc, dict) else "")).lower() == "low"
        )
        med_conf = sum(
            1 for fc in fc_list
            if str(getattr(fc, "confidence", None) or (fc.get("confidence") if isinstance(fc, dict) else "")).lower() == "medium"
        )

        b_gstin = getattr(inv, "buyer_gstin", None) or getattr(inv, "customer_gstin", None)
        pos = getattr(inv, "place_of_supply", None)
        gl_cat = getattr(inv, "gl_category", None) or "Other"
        gst_check_status = compute_gst_check(inv)

        items.append({
            "id": json_path.stem,
            "document_id": getattr(res, "document_id", None) or f"DOC-{json_path.stem}",
            "vendor_name": inv.vendor_name or "Unknown Vendor",
            "invoice_number": inv.invoice_number or "—",
            "invoice_date": inv_date_str,
            "raw_invoice_date": getattr(inv, "raw_invoice_date", None),
            "imported_at": getattr(res, "imported_at", None),
            "currency": (inv.currency or "INR").upper(),
            "total": inv.total or 0.0,
            "discount": getattr(inv, "discount", 0.0) or 0.0,
            "rounding_or_fees": getattr(inv, "rounding_or_fees", 0.0) or 0.0,
            "gl_category": gl_cat,
            "buyer_gstin": b_gstin,
            "place_of_supply": pos,
            "gst_check": gst_check_status,
            "status": status,
            "needs_review": res.needs_review,
            "human_reviewed": res.human_reviewed,
            "rejected": is_rejected,
            "rejection_reason": rejection_reason,
            "issues_count": len(res.validation_issues),
            "low_confidence_count": low_conf,
            "medium_confidence_count": med_conf,
            "vendor_gstin": getattr(inv, "vendor_gstin", None),
            "customer_gstin": getattr(inv, "customer_gstin", None),
            "source_type": source_type,
            "is_duplicate": is_duplicate,
        })

    return items


def _get_existing_invoices_index(exclude_id: str | None = None) -> list[dict]:
    """Index existing invoices for cross-document duplicate detection (excluding rejected)."""
    index = []
    if not OUTPUT_DIR.exists():
        return index
    for p in OUTPUT_DIR.glob("*.json"):
        if exclude_id and p.stem == exclude_id:
            continue
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            if d.get("rejected", False):
                continue  # Rejected invoices must not cause duplicate collisions
            inv = d.get("invoice", {})
            src = find_sample_file(p.stem)
            mtime = p.stat().st_mtime if p.exists() else 0.0
            index.append({
                "id": p.stem,
                "source_file": src.name if src else p.stem,
                "vendor_name": inv.get("vendor_name"),
                "invoice_number": inv.get("invoice_number"),
                "total": inv.get("total"),
                "human_reviewed": d.get("human_reviewed", False),
                "mtime": mtime,
            })
        except Exception:
            pass
    return index


@app.get("/api/invoices/{invoice_id}")
def get_invoice_detail(invoice_id: str):
    """
    Returns full invoice data, rendered page counts, and translated
    plain-English humanized issue cards.
    """
    json_path = OUTPUT_DIR / f"{invoice_id}.json"
    if not json_path.exists():
        raise HTTPException(status_code=404, detail="Invoice record not found")

    data = json.loads(json_path.read_text(encoding="utf-8"))
    res = ExtractionResult(**data)
    inv = res.invoice
    src_path = find_sample_file(invoice_id)

    # Dynamic re-validation if not human-reviewed and not rejected
    if not res.human_reviewed and not getattr(res, "rejected", False):
        existing_index = _get_existing_invoices_index(exclude_id=invoice_id)
        current_mtime = json_path.stat().st_mtime if json_path.exists() else None
        fresh_issues = validate_invoice(
            inv,
            existing_invoices=existing_index,
            current_id=invoice_id,
            current_mtime=current_mtime,
        )
        fresh_needs_review = compute_needs_review(
            fresh_issues,
            res.field_confidences,
            res.human_reviewed,
            invoice=inv,
        )
        if fresh_needs_review != res.needs_review or len(fresh_issues) != len(res.validation_issues):
            res.validation_issues = fresh_issues
            res.needs_review = fresh_needs_review
            try:
                json_path.write_text(res.model_dump_json(indent=2), encoding="utf-8")
            except Exception:
                pass

    # 1. Translate validation issues into plain-English human guidance
    humanized_issues = [humanize_issue(issue, inv) for issue in res.validation_issues]

    # 2. Translate low-confidence warnings
    confidence_notes = [
        humanize_confidence_warning(fc)
        for fc in res.field_confidences
        if str(getattr(fc, "confidence", "")).lower() == "low"
    ]

    # 3. Detect document preview metadata
    source_type = "unknown"
    pages_count = 0
    email_text = None

    if src_path:
        ext = src_path.suffix.lower()
        if ext == ".pdf":
            source_type = "pdf"
            try:
                doc = fitz.open(src_path)
                pages_count = len(doc)
                doc.close()
            except Exception:
                pages_count = 1
        elif ext == ".eml":
            source_type = "eml"
            try:
                email_text = parse_eml_text(src_path)
            except Exception as e:
                email_text = f"Error reading email: {e}"
        else:
            source_type = "image"
            pages_count = 1

    return {
        "id": invoice_id,
        "document_id": getattr(res, "document_id", None) or f"DOC-{invoice_id}",
        "source_file": src_path.name if src_path else None,
        "source_type": source_type,
        "pages_count": pages_count,
        "email_text": email_text,
        "invoice": inv.model_dump(),
        "gst_check": compute_gst_check(inv),
        "needs_review": res.needs_review,
        "human_reviewed": res.human_reviewed,
        "rejected": getattr(res, "rejected", False),
        "rejection_reason": getattr(res, "rejection_reason", None),
        "rejected_at": getattr(res, "rejected_at", None),
        "imported_at": getattr(res, "imported_at", None),
        "model_used": res.model_used,
        "validation_issues": [i.model_dump() for i in res.validation_issues],
        "humanized_issues": humanized_issues,
        "confidence_notes": confidence_notes,
        "field_confidences": [fc.model_dump() for fc in res.field_confidences],
    }


@app.post("/api/invoices/upload")
async def upload_invoice(file: UploadFile = File(...)):
    """
    Accepts an uploaded invoice file (.pdf, .png, .jpg, .jpeg, .webp, .eml),
    saves to samples/, runs ingestion & Gemini LLM extraction, applies
    deterministic statutory validation, persists the output record,
    and returns the freshly audited invoice data.
    """
    try:
        if not file.filename:
            raise HTTPException(status_code=400, detail="File name is missing")

        filename = Path(file.filename).name
        ext = Path(filename).suffix.lower()
        allowed_exts = {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".eml"}
        if ext not in allowed_exts:
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported format '{ext}'. Allowed formats: {', '.join(allowed_exts)}",
            )

        SAMPLES_DIR.mkdir(parents=True, exist_ok=True)
        base_stem = Path(filename).stem
        ext = Path(filename).suffix.lower()

        # If a document with this filename already exists, allocate a distinct copy stem (e.g. name_1)
        # so both original and re-uploaded invoices coexist concurrently in the queue for duplicate detection
        target_stem = base_stem
        target_sample_path = SAMPLES_DIR / f"{target_stem}{ext}"
        counter = 1
        while target_sample_path.exists() or (OUTPUT_DIR / f"{target_stem}.json").exists():
            target_stem = f"{base_stem}_{counter}"
            target_sample_path = SAMPLES_DIR / f"{target_stem}{ext}"
            counter += 1

        # Save file contents to samples/
        contents = await file.read()
        if not contents:
            raise HTTPException(status_code=400, detail="Uploaded file is empty (0 bytes).")
        target_sample_path.write_bytes(contents)

        # 1. Ingest file into normalized format
        try:
            ingested = ingest_file(target_sample_path)
        except Exception as e:
            print(f"[Upload Error] Ingest failed: {e}")
            raise HTTPException(status_code=500, detail=f"Failed to ingest file '{filename}': {e}")

        # 2. Extract structured fields with Gemini
        try:
            extraction_result = extract_invoice(ingested)
            if not extraction_result:
                raise HTTPException(status_code=500, detail="LLM extraction failed to produce valid structure")
        except Exception as e:
            print(f"[Upload Error] Extraction failed: {e}")
            raise HTTPException(status_code=500, detail=f"Extraction failed: {e}")

        # 3. Apply deterministic statutory validation
        try:
            existing_count = len(list(OUTPUT_DIR.glob("*.json"))) if OUTPUT_DIR.exists() else 0
            if not getattr(extraction_result, "document_id", None):
                extraction_result.document_id = f"DOC-{existing_count + 1:04d}"
            existing_index = _get_existing_invoices_index(exclude_id=target_sample_path.stem)
            issues, rule_results = validate_invoice_detailed(
                extraction_result.invoice,
                existing_invoices=existing_index,
                current_id=target_sample_path.stem,
                current_mtime=time.time(),
            )
            extraction_result.validation_issues = issues
            extraction_result.human_reviewed = False
            extraction_result.needs_review = compute_needs_review(
                extraction_result.validation_issues,
                extraction_result.field_confidences,
                extraction_result.human_reviewed,
                invoice=extraction_result.invoice,
            )
            if not extraction_result.imported_at:
                extraction_result.imported_at = datetime.now(timezone.utc).isoformat()

            # 4. Save to output/
            OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
            json_path = OUTPUT_DIR / f"{target_sample_path.stem}.json"
            json_path.write_text(extraction_result.model_dump_json(indent=2), encoding="utf-8")

            # 5. Record immutable audit events
            try:
                target_id = target_sample_path.stem
                append_event(
                    target_id,
                    "received",
                    actor="system",
                    payload={"source_file": filename},
                    ts=extraction_result.imported_at,
                )
                append_event(
                    target_id,
                    "extracted",
                    actor="system",
                    payload={"model_used": extraction_result.model_used},
                    ts=extraction_result.imported_at,
                )
                append_event(
                    target_id,
                    "validated",
                    actor="system",
                    payload={"rules": rule_results, "issues_count": len(issues)},
                    ts=extraction_result.imported_at,
                )
            except Exception as audit_err:
                print(f"[Upload Warning] Audit event logging failed: {audit_err}")

            # Return full detail matching get_invoice_detail
            return get_invoice_detail(target_sample_path.stem)
        except Exception as e:
            print(f"[Upload Error] Validation/Save failed: {e}")
            raise HTTPException(status_code=500, detail=f"Post-processing failed: {e}")

    except HTTPException:
        raise
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Server error: {e}")


class RejectRequest(BaseModel):
    reason: Optional[str] = None


@app.post("/api/invoices/{invoice_id}/reject")
def reject_invoice(invoice_id: str, body: RejectRequest = RejectRequest()):
    """
    Marks an invoice as rejected with an optional audit reason, removing it from
    active review and moving it to the Rejected tab. Also clears duplicate flags on
    both this invoice and surviving active copies.
    """
    from datetime import datetime, timezone

    json_path = OUTPUT_DIR / f"{invoice_id}.json"
    if not json_path.exists():
        raise HTTPException(status_code=404, detail="Invoice record not found")

    current_data = json.loads(json_path.read_text(encoding="utf-8"))
    res = ExtractionResult(**current_data)
    res.rejected = True
    
    # Enforce non-empty rejection reason
    rej_reason = (body.reason or "").strip()
    if not rej_reason:
        if any(getattr(i, "check", None) == "duplicate_invoice" for i in res.validation_issues):
            rej_reason = "Duplicate invoice"
        else:
            rej_reason = "Rejected during review"
    res.rejection_reason = rej_reason
    res.rejected_at = datetime.now(timezone.utc).isoformat()
    res.needs_review = False
    res.human_reviewed = False
    # Clear duplicate_invoice issues from this rejected document
    res.validation_issues = [i for i in res.validation_issues if getattr(i, "check", None) != "duplicate_invoice"]
    json_path.write_text(res.model_dump_json(indent=2), encoding="utf-8")

    # Record immutable audit event
    try:
        append_event(
            invoice_id,
            "rejected",
            actor="local user",
            payload={"reason": res.rejection_reason},
            ts=res.rejected_at,
        )
    except Exception as e:
        print(f"[Audit Warning] Failed to log reject event: {e}")

    # Re-evaluate remaining invoices so their duplicate warning disappears if all copies are resolved
    existing_index = _get_existing_invoices_index(exclude_id=invoice_id)
    for other_path in OUTPUT_DIR.glob("*.json"):
        if other_path.stem == invoice_id:
            continue
        try:
            o_data = json.loads(other_path.read_text(encoding="utf-8"))
            o_res = ExtractionResult(**o_data)
            if o_res.rejected:
                continue
            has_dup = any(getattr(i, "check", None) == "duplicate_invoice" for i in o_res.validation_issues)
            if has_dup:
                fresh = validate_invoice(
                    o_res.invoice,
                    existing_invoices=existing_index,
                    current_id=other_path.stem,
                    current_mtime=other_path.stat().st_mtime if other_path.exists() else None,
                )
                o_res.validation_issues = fresh
                o_res.needs_review = compute_needs_review(
                    fresh,
                    o_res.field_confidences,
                    o_res.human_reviewed,
                    invoice=o_res.invoice,
                )
                other_path.write_text(o_res.model_dump_json(indent=2), encoding="utf-8")
        except Exception:
            pass

    return get_invoice_detail(invoice_id)


@app.post("/api/invoices/{invoice_id}/restore")
def restore_invoice(invoice_id: str):
    """
    Restores a rejected invoice back to the active review queue and re-evaluates validation.
    """
    json_path = OUTPUT_DIR / f"{invoice_id}.json"
    if not json_path.exists():
        raise HTTPException(status_code=404, detail="Invoice record not found")

    current_data = json.loads(json_path.read_text(encoding="utf-8"))
    res = ExtractionResult(**current_data)
    res.rejected = False
    res.rejection_reason = None
    res.rejected_at = None
    res.human_reviewed = False

    existing_index = _get_existing_invoices_index(exclude_id=invoice_id)
    fresh_issues, fresh_rules = validate_invoice_detailed(
        res.invoice,
        existing_invoices=existing_index,
        current_id=invoice_id,
        current_mtime=json_path.stat().st_mtime if json_path.exists() else None,
    )
    res.validation_issues = fresh_issues
    res.needs_review = compute_needs_review(
        fresh_issues,
        res.field_confidences,
        res.human_reviewed,
        invoice=res.invoice,
    )
    json_path.write_text(res.model_dump_json(indent=2), encoding="utf-8")

    # Record immutable audit events
    try:
        append_event(
            invoice_id,
            "restored",
            actor="local user",
            payload={},
        )
        append_event(
            invoice_id,
            "validated",
            actor="system",
            payload={"rules": fresh_rules, "issues_count": len(fresh_issues)},
        )
    except Exception as e:
        print(f"[Audit Warning] Failed to log restore event: {e}")

    # Re-evaluate other active documents in case this restored invoice collides
    all_index = _get_existing_invoices_index()
    for other_path in OUTPUT_DIR.glob("*.json"):
        if other_path.stem == invoice_id:
            continue
        try:
            o_data = json.loads(other_path.read_text(encoding="utf-8"))
            o_res = ExtractionResult(**o_data)
            if o_res.rejected:
                continue
            fresh = validate_invoice(
                o_res.invoice,
                existing_invoices=all_index,
                current_id=other_path.stem,
                current_mtime=other_path.stat().st_mtime if other_path.exists() else None,
            )
            if len(fresh) != len(o_res.validation_issues):
                o_res.validation_issues = fresh
                o_res.needs_review = compute_needs_review(
                    fresh,
                    o_res.field_confidences,
                    o_res.human_reviewed,
                    invoice=o_res.invoice,
                )
                other_path.write_text(o_res.model_dump_json(indent=2), encoding="utf-8")
        except Exception:
            pass

    return get_invoice_detail(invoice_id)


@app.post("/api/invoices/{invoice_id}")
def update_invoice(invoice_id: str, payload: dict[str, Any]):
    """
    Persists reviewer corrections, re-validates with deterministic rules,
    and returns the freshly audited record.
    """
    json_path = OUTPUT_DIR / f"{invoice_id}.json"
    if not json_path.exists():
        raise HTTPException(status_code=404, detail="Invoice record not found")

    force_approve = payload.pop("__approve", False)
    confirmed_fields = payload.pop("confirmed_fields", [])
    if isinstance(confirmed_fields, list):
        confirmed_fields_set = set(confirmed_fields)
    else:
        confirmed_fields_set = set()

    current_data = json.loads(json_path.read_text(encoding="utf-8"))
    result = ExtractionResult(**current_data)
    old_inv = result.invoice

    # Reconstruct updated Invoice
    updated_inv = Invoice(**payload)
    result.invoice = updated_inv

    # Resolve low-confidence flags for fields that were edited or explicitly confirmed
    edited_fields: list[str] = []
    confirmed_logged: list[str] = []
    cleared_field_records: list[dict[str, Any]] = []
    for fc in result.field_confidences:
        if str(getattr(fc, "confidence", "")).lower() == "low":
            f_name = fc.field
            orig_conf = str(getattr(fc, "confidence", "")).lower()
            old_val = getattr(old_inv, f_name, None)
            old_str = old_val.isoformat() if hasattr(old_val, "isoformat") else (str(old_val) if old_val is not None else "")
            if f_name in confirmed_fields_set:
                fc.confidence = "high"
                fc.reason = "Confirmed by reviewer"
                confirmed_logged.append(f_name)
                cleared_field_records.append({
                    "name": f_name,
                    "action": "confirmed",
                    "before": old_str,
                    "after": old_str,
                    "confidence": orig_conf,
                })
            else:
                new_val = payload.get(f_name, None)
                new_str = new_val.isoformat() if hasattr(new_val, "isoformat") else (str(new_val) if new_val is not None else "")
                # If field value was changed, mark as corrected
                if str(old_val or "").strip() != str(new_val or "").strip():
                    fc.confidence = "high"
                    fc.reason = "Corrected by reviewer"
                    edited_fields.append(f_name)
                    cleared_field_records.append({
                        "name": f_name,
                        "action": "corrected",
                        "before": old_str,
                        "after": new_str,
                        "confidence": orig_conf,
                    })

    # human_reviewed becomes true only when no gating low-confidence flags remain
    has_remaining_gating = any(
        str(getattr(fc, "confidence", "")).lower() == "low" and fc.field in GATING_CONFIDENCE_FIELDS
        for fc in result.field_confidences
    )
    result.human_reviewed = not has_remaining_gating

    existing_index = _get_existing_invoices_index(exclude_id=invoice_id)
    saved_result = save_correction(json_path, result, existing_invoices=existing_index)
    if force_approve:
        saved_result.rejected = False
        saved_result.rejection_reason = None
        saved_result.rejected_at = None
        saved_result.needs_review = False
        saved_result.human_reviewed = True
        json_path.write_text(saved_result.model_dump_json(indent=2), encoding="utf-8")
        try:
            append_event(
                invoice_id,
                "approved",
                actor="local user",
                payload={},
            )
        except Exception as e:
            print(f"[Audit Warning] Failed to log approve event: {e}")
    else:
        # Audit event for cleared confidence flags if any were edited or confirmed
        if edited_fields or confirmed_logged:
            try:
                append_event(
                    invoice_id,
                    "confidence_cleared",
                    actor="local user",
                    payload={
                        "fields": cleared_field_records,
                        "edited_fields": edited_fields,
                        "confirmed_fields": confirmed_logged,
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                    },
                )
            except Exception as e:
                print(f"[Audit Warning] Failed to log confidence_cleared event: {e}")

        try:
            _, update_rules = validate_invoice_detailed(
                saved_result.invoice,
                existing_invoices=existing_index,
                current_id=invoice_id,
            )
            append_event(
                invoice_id,
                "validated",
                actor="system",
                payload={"rules": update_rules, "issues_count": len(saved_result.validation_issues)},
            )
        except Exception as e:
            print(f"[Audit Warning] Failed to log update validated event: {e}")

    humanized_issues = [humanize_issue(i, saved_result.invoice) for i in saved_result.validation_issues]
    confidence_notes = [
        humanize_confidence_warning(fc)
        for fc in saved_result.field_confidences
        if str(getattr(fc, "confidence", "")).lower() == "low"
    ]

    return {
        "status": "success",
        "needs_review": saved_result.needs_review,
        "human_reviewed": saved_result.human_reviewed,
        "invoice": saved_result.invoice.model_dump(),
        "field_confidences": [fc.model_dump() for fc in saved_result.field_confidences],
        "confidence_notes": confidence_notes,
        "humanized_issues": humanized_issues,
    }


@app.get("/api/invoices/{invoice_id}/events")
def get_invoice_events(invoice_id: str):
    """
    Returns the immutable audit event log for the invoice sorted by ts ascending.
    """
    json_path = OUTPUT_DIR / f"{invoice_id}.json"
    if not json_path.exists():
        raise HTTPException(status_code=404, detail="Invoice record not found")
    return get_events(invoice_id)


class NoteRequest(BaseModel):
    text: str


@app.post("/api/invoices/{invoice_id}/notes")
def add_invoice_note(invoice_id: str, body: NoteRequest):
    """
    Appends an immutable audit note event to the invoice's audit log.
    Trims whitespace, rejects empty notes, caps length at 2000 chars.
    """
    json_path = OUTPUT_DIR / f"{invoice_id}.json"
    if not json_path.exists():
        raise HTTPException(status_code=404, detail="Invoice record not found")

    text = (body.text or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="Note text cannot be empty.")
    if len(text) > 2000:
        raise HTTPException(status_code=400, detail="Note text cannot exceed 2000 characters.")

    event = append_event(
        invoice_id=invoice_id,
        event_type="note_added",
        actor="local user",
        payload={"text": text},
    )
    return event


@app.get("/api/invoices/{invoice_id}/preview")
def get_invoice_preview(
    invoice_id: str,
    page: int = Query(0, ge=0, description="Page index (0-based) for multi-page PDFs"),
):
    """
    Renders high-res PDF pages on-the-fly or streams raw image files.
    """
    src_path = find_sample_file(invoice_id)
    if not src_path or not src_path.exists():
        raise HTTPException(status_code=404, detail="Source document not found on disk")

    ext = src_path.suffix.lower()

    if ext == ".pdf":
        try:
            doc = fitz.open(src_path)
            if page >= len(doc):
                doc.close()
                raise HTTPException(status_code=400, detail="Page index out of bounds")

            pdf_page = doc[page]
            pix = pdf_page.get_pixmap(matrix=fitz.Matrix(200 / 72, 200 / 72))
            png_bytes = pix.tobytes("png")
            doc.close()
            return Response(content=png_bytes, media_type="image/png")
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Failed to render PDF page: {e}")

    elif ext in {".png", ".jpg", ".jpeg", ".webp"}:
        media_type = "image/png" if ext == ".png" else "image/jpeg"
        return FileResponse(src_path, media_type=media_type)

    else:
        raise HTTPException(status_code=400, detail="Preview not available as image for this document type")


@app.get("/api/export")
def download_export():
    """Generates and streams the 2-sheet batch accounting ZIP export."""
    results = load_results()
    if not results:
        raise HTTPException(status_code=400, detail="No extracted records to export")

    zip_bytes = generate_export_zip(results)
    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="invoices_batch_export.zip"'},
    )


class ExportExcelRequest(BaseModel):
    ids: Optional[list[str]] = None
    search: Optional[str] = None
    filters: Optional[dict[str, Any]] = None


@app.post("/api/export/excel")
def export_excel(req: Optional[ExportExcelRequest] = None):
    """
    Generates and streams the structured Microsoft Excel (.xlsx) accounting workbook.
    Accepts an optional list of invoice IDs to export in client-specified order.
    Validates IDs, removes duplicates, and logs an append-only audit event per exported document.
    """
    results = load_results()
    if not results:
        raise HTTPException(status_code=400, detail="No extracted records to export")

    result_map = {json_path.stem: (src_path, json_path, res) for src_path, json_path, res in results}

    is_filtered = False
    active_search = None
    active_filters_desc = None

    if req is not None and req.ids is not None:
        if len(req.ids) > 5000:
            raise HTTPException(status_code=400, detail="Export batch exceeds maximum limit of 5,000 invoices")

        # Drop duplicates while keeping client order
        seen = set()
        deduped_ids = []
        for doc_id in req.ids:
            if doc_id not in seen:
                seen.add(doc_id)
                deduped_ids.append(doc_id)

        if not deduped_ids:
            raise HTTPException(status_code=400, detail="No documents to export")

        # Reject unknown ids
        unknown_ids = [doc_id for doc_id in deduped_ids if doc_id not in result_map]
        if unknown_ids:
            raise HTTPException(status_code=400, detail=f"Unknown invoice ID(s): {', '.join(unknown_ids[:5])}")

        ordered_results = [result_map[doc_id] for doc_id in deduped_ids]
        is_client_order = True
        is_filtered = len(ordered_results) < len(results)
        active_search = req.search
        if req.filters:
            filter_parts = []
            for k, v in req.filters.items():
                if v:
                    filter_parts.append(f"{k}: {v}")
            active_filters_desc = "; ".join(filter_parts) if filter_parts else None
    else:
        ordered_results = results
        is_client_order = False

    if is_filtered:
        filename = f"invoices_export_filtered_{len(ordered_results)}_docs.xlsx"
    else:
        filename = "invoices_export.xlsx"

    export_info = {
        "export_time_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "export_time_local": datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z"),
        "document_count": len(ordered_results),
        "is_filtered": "Yes" if is_filtered else "No",
        "search": active_search if active_search else "None",
        "filters": active_filters_desc if active_filters_desc else "None",
    }

    excel_bytes = generate_export_excel(
        ordered_results,
        export_info=export_info,
        is_client_order=is_client_order,
    )

    # Append audit event per exported invoice
    for _, json_path, _ in ordered_results:
        inv_id = json_path.stem
        try:
            append_event(
                invoice_id=inv_id,
                event_type="exported",
                actor="user",
                payload={
                    "filename": filename,
                    "is_filtered": is_filtered,
                    "exported_count": len(ordered_results),
                },
            )
        except Exception:
            pass

    return Response(
        content=excel_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Access-Control-Expose-Headers": "Content-Disposition",
        },
    )


@app.get("/api/export/excel")
def download_export_excel():
    """Backward-compatible GET handler (exports all invoices)."""
    return export_excel(None)


# Mount pre-built React frontend if present
FRONTEND_DIST = Path(__file__).parent / "frontend" / "dist"
if FRONTEND_DIST.exists():
    from fastapi.staticfiles import StaticFiles
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIST), html=True), name="static")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("server:app", host="127.0.0.1", port=8000, reload=True)
