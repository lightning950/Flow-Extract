"""
Day 1: Ingestion + classification for the invoice extraction pipeline.

Goal: point this at any file in samples/ and get back a normalized record
telling us (a) what kind of source it is, and (b) the raw content ready
for Day 2's LLM extraction step.

Design decision (this is the part worth understanding, not just copying):
- A text-based PDF (created digitally, e.g. exported from accounting
  software) has a real text layer. Pulling it with pdfplumber is O(pages)
  and needs no API call at all — free and instant.
- A scanned/photographed invoice has NO usable text layer. Trying to
  pdfplumber-extract it gives you garbage or nothing. Those need to go
  to a vision LLM as an image (that's Day 2's job, not today's).
- An RFC-822 email (.eml) receipt (Epic Games, Steam, Uber, SaaS billing)
  can contain either an attached invoice PDF/image OR an inline HTML/text
  body. If it's inline text/HTML, we extract headers + body text directly,
  skipping vision and OCR completely.
- So today's real output is a *routing decision* per file, made cheaply:
  we check if the first couple of pages yield meaningful text. If not,
  we classify it as "needs vision" instead of wasting time/tokens
  trying to force text extraction on it.

This keeps the pipeline honest about cost: you only pay for a vision
API call when the file actually needs one.
"""

from __future__ import annotations

import base64
import html
import io
import re
import sys
from dataclasses import dataclass, field
from email import policy
from email.parser import BytesParser
from pathlib import Path
from typing import Literal

import pdfplumber
from PIL import Image, ImageOps

SAMPLES_DIR = Path(__file__).parent / "samples"
OUTPUT_DIR = Path(__file__).parent / "output"

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
PDF_EXTENSIONS = {".pdf"}
EMAIL_EXTENSIONS = {".eml"}

# Below this many characters of extracted text, we treat a PDF page as
# "no real text layer" rather than trust a near-empty extraction.
MIN_CHARS_FOR_TEXT_PDF = 40
MAX_IMAGE_SIDE = 2048  # pixels, longest side


@dataclass
class IngestedFile:
    """Normalized result for one file, ready to hand to Day 2's extractor."""

    path: Path
    kind: Literal["text_pdf", "scanned_pdf", "image", "email"]
    text: str | None = None  # populated for text_pdf or text/html email
    image_b64: list[str] = field(
        default_factory=list
    )  # populated for scanned_pdf / image / image email


def classify_pdf(path: Path) -> tuple[Literal["text_pdf", "scanned_pdf"], str | None]:
    """
    Cheap O(1)-ish check: open the PDF, look at the first page's extracted
    text length. Avoids running expensive image rendering/OCR just to find
    out a PDF is scanned — we only fall back to treating it as an image
    once we've confirmed the fast text path failed.
    """
    with pdfplumber.open(path) as pdf:
        if not pdf.pages:
            return "scanned_pdf", None

        first_page_text = pdf.pages[0].extract_text() or ""
        if len(first_page_text.strip()) >= MIN_CHARS_FOR_TEXT_PDF:
            # Confirmed real text layer — extract all pages.
            # This is O(n) in page count, unavoidable and cheap (no API calls).
            full_text = "\n\n".join(
                page.extract_text() or "" for page in pdf.pages
            )
            return "text_pdf", full_text

        return "scanned_pdf", None


def pdf_pages_to_base64_images(path: Path, dpi: int = 200) -> list[str]:
    """
    Render each page of a scanned PDF to a base64 PNG, for Day 2's vision
    LLM call. Uses PyMuPDF (fitz) for rendering since pdfplumber doesn't
    rasterize pages itself.
    """
    import fitz  # PyMuPDF

    images_b64 = []
    doc = fitz.open(path)
    try:
        zoom = dpi / 72  # PDF default is 72 dpi
        matrix = fitz.Matrix(zoom, zoom)
        for page in doc:
            pix = page.get_pixmap(matrix=matrix)
            png_bytes = pix.tobytes("png")
            images_b64.append(base64.b64encode(png_bytes).decode("utf-8"))
    finally:
        doc.close()
    return images_b64


def image_file_to_base64(path: Path) -> str:
    """Load an image, fix its rotation, shrink it if large, re-encode as JPEG, return base64."""
    with Image.open(path) as img:
        img = ImageOps.exif_transpose(img)  # apply the phone's rotation flag
        img = img.convert("RGB")  # JPEG can't store transparency
        img.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))  # keeps aspect ratio, never upscales
        buffer = io.BytesIO()
        img.save(buffer, format="JPEG", quality=85)
    return base64.b64encode(buffer.getvalue()).decode("utf-8")


def html_to_clean_text(raw_html: str) -> str:
    """Strip tags, scripts, and styling to convert HTML email receipt into readable plain text."""
    # Strip HTML comments
    clean = re.sub(r"<!--.*?-->", "", raw_html, flags=re.DOTALL)
    # Strip javascript and CSS blocks
    clean = re.sub(r"<(script|style)[^>]*>.*?</\1>", "", clean, flags=re.DOTALL | re.IGNORECASE)
    # Turn block and break tags into newlines
    clean = re.sub(r"<(br|p|div|tr|h[1-6])[^>]*>", "\n", clean, flags=re.IGNORECASE)
    # Strip remaining HTML tags
    clean = re.sub(r"<[^>]+>", " ", clean)
    clean = html.unescape(clean)
    # Clean excessive whitespace while preserving line structure
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in clean.split("\n")]
    return "\n".join(line for line in lines if line)


def parse_eml_text(path: Path) -> str:
    """Extract headers (From, Date, Subject) and body text from an .eml file."""
    with open(path, "rb") as f:
        msg = BytesParser(policy=policy.default).parse(f)

    headers = []
    for h in ("From", "To", "Date", "Subject"):
        val = msg.get(h)
        if val:
            headers.append(f"{h}: {val}")
    header_block = "\n".join(headers)

    # Transactional emails (Epic Games, Steam, Uber, etc.) often put a stub in
    # text/plain ("open in browser") while the entire receipt table is in text/html.
    html_part = msg.get_body(preferencelist=("html",))
    plain_part = msg.get_body(preferencelist=("plain",))

    body_text = ""
    if html_part:
        html_clean = html_to_clean_text(html_part.get_content())
        if len(html_clean.strip()) > 80:
            body_text = html_clean

    if not body_text and plain_part:
        body_text = str(plain_part.get_content()).strip()

    if not body_text and html_part:
        body_text = html_to_clean_text(html_part.get_content())

    if header_block and body_text:
        return f"{header_block}\n\n--- Receipt Body ---\n{body_text}"
    return header_block or body_text



def parse_eml(path: Path) -> IngestedFile:
    """
    Ingest an RFC-822 .eml file.
    If the email has a PDF or image attachment, route to that attachment.
    Otherwise, extract the email headers and body text.
    """
    with open(path, "rb") as f:
        msg = BytesParser(policy=policy.default).parse(f)

    # 1. Check for PDF or image attachments first
    for part in msg.iter_attachments():
        filename = part.get_filename() or ""
        ext = Path(filename).suffix.lower()
        payload = part.get_payload(decode=True)
        if not payload:
            continue

        if ext in PDF_EXTENSIONS:
            import fitz
            doc = fitz.open(stream=payload, filetype="pdf")
            try:
                full_text = "\n\n".join(page.get_text() or "" for page in doc)
                if len(full_text.strip()) >= MIN_CHARS_FOR_TEXT_PDF:
                    return IngestedFile(path=path, kind="email", text=full_text)
                # Scanned PDF attachment: rasterize to base64 images
                images_b64 = []
                for page in doc:
                    pix = page.get_pixmap(matrix=fitz.Matrix(200 / 72, 200 / 72))
                    images_b64.append(base64.b64encode(pix.tobytes("png")).decode("utf-8"))
                return IngestedFile(path=path, kind="email", image_b64=images_b64)
            finally:
                doc.close()

        elif ext in IMAGE_EXTENSIONS:
            img = Image.open(io.BytesIO(payload))
            img = ImageOps.exif_transpose(img).convert("RGB")
            img.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))
            buffer = io.BytesIO()
            img.save(buffer, format="JPEG", quality=85)
            img_b64 = base64.b64encode(buffer.getvalue()).decode("utf-8")
            return IngestedFile(path=path, kind="email", image_b64=[img_b64])

    # 2. No attachment: extract headers + body text (HTML or plain)
    full_text = parse_eml_text(path)
    return IngestedFile(path=path, kind="email", text=full_text)


def ingest_file(path: Path) -> IngestedFile:
    """Route a single file to the right extraction path based on its type."""
    ext = path.suffix.lower()

    if ext in PDF_EXTENSIONS:
        kind, text = classify_pdf(path)
        if kind == "text_pdf":
            return IngestedFile(path=path, kind="text_pdf", text=text)
        else:
            images = pdf_pages_to_base64_images(path)
            return IngestedFile(path=path, kind="scanned_pdf", image_b64=images)

    elif ext in IMAGE_EXTENSIONS:
        img_b64 = image_file_to_base64(path)
        return IngestedFile(path=path, kind="image", image_b64=[img_b64])

    elif ext in EMAIL_EXTENSIONS:
        return parse_eml(path)

    else:
        raise ValueError(f"Unsupported file type: {path.name}")


def ingest_all_samples() -> list[IngestedFile]:
    """Walk samples/, ingest every supported file, and report what happened."""
    if not SAMPLES_DIR.exists() or not any(SAMPLES_DIR.iterdir()):
        print(f"No files found in {SAMPLES_DIR} — drop your sample invoices there first.")
        return []

    results = []
    for path in sorted(SAMPLES_DIR.iterdir()):
        if path.suffix.lower() not in (PDF_EXTENSIONS | IMAGE_EXTENSIONS | EMAIL_EXTENSIONS):
            continue
        try:
            ingested = ingest_file(path)
            results.append(ingested)
            if ingested.kind == "text_pdf":
                preview = (ingested.text or "")[:80].replace("\n", " ")
                print(f"[text_pdf]    {path.name:<35} → {len(ingested.text or '')} chars — \"{preview}...\"")
            elif ingested.kind == "scanned_pdf":
                print(f"[scanned_pdf] {path.name:<35} → {len(ingested.image_b64)} page image(s) rendered")
            elif ingested.kind == "email":
                preview = (ingested.text or "")[:80].replace("\n", " ")
                print(f"[email]       {path.name:<35} → {len(ingested.text or '')} chars — \"{preview}...\"")
            else:
                print(f"[image]       {path.name:<35} → 1 image ready")
        except Exception as e:
            print(f"[ERROR]       {path.name:<35} → {e}")

    return results


if __name__ == "__main__":
    print(f"Scanning {SAMPLES_DIR} ...\n")
    results = ingest_all_samples()
    print(f"\nDone. Ingested {len(results)} file(s).")
    print(f"  text_pdf: {sum(r.kind == 'text_pdf' for r in results)}")
    print(f"  scanned_pdf: {sum(r.kind == 'scanned_pdf' for r in results)}")
    print(f"  email: {sum(r.kind == 'email' for r in results)}")
    print(f"  image: {sum(r.kind == 'image' for r in results)}")

    if results:
        print("\n--- Full text of first file, for a sanity check ---\n")
        print(results[0].text or f"<{len(results[0].image_b64)} images>")