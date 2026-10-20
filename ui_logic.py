"""
Non-UI logic for the review app: matching each sample to its output JSON,
loading all results, and saving a human correction back to disk.
Kept separate from app.py so it can be tested without launching Streamlit.
"""

from __future__ import annotations

import json
from pathlib import Path

from extract import ExtractionResult
from validate import validate_invoice

SAMPLES_DIR = Path("samples")
OUTPUT_DIR = Path("output")

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
PDF_EXTENSIONS = {".pdf"}
EMAIL_EXTENSIONS = {".eml"}


def find_sample_file(stem: str) -> Path | None:
    """An output JSON is named '<stem>.json'. Find the matching source
    file by stem, regardless of which extension it originally had."""
    for ext in IMAGE_EXTENSIONS | PDF_EXTENSIONS | EMAIL_EXTENSIONS:
        candidate = SAMPLES_DIR / f"{stem}{ext}"
        if candidate.exists():
            return candidate
    return None


def load_results() -> list[tuple[Path | None, Path, ExtractionResult]]:
    """Load every output JSON, paired with its source file. A result with
    no matching source (file renamed/deleted) still loads, with
    source_path=None, rather than being silently dropped."""
    results = []
    for json_path in sorted(OUTPUT_DIR.glob("*.json")):
        data = json.loads(json_path.read_text())
        result = ExtractionResult(**data)
        source_path = find_sample_file(json_path.stem)
        results.append((source_path, json_path, result))
    return results

def save_correction(json_path: Path, corrected_result: ExtractionResult) -> ExtractionResult:
    """
    Persist a human-edited ExtractionResult. Re-runs validation on the
    corrected data (the human might introduce a new typo), and marks the
    file as human-reviewed. needs_review becomes true only if the
    corrected data still fails a hard arithmetic check — a human
    confirming a field clears the old low-confidence flag, but doesn't
    get to silently override arithmetic that still doesn't add up.
    """
    corrected_result.validation_issues = validate_invoice(corrected_result.invoice)
    corrected_result.human_reviewed = True
    corrected_result.needs_review = any(
        i.severity == "error" for i in corrected_result.validation_issues
    )
    json_path.write_text(corrected_result.model_dump_json(indent=2))
    return corrected_result