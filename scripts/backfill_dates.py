"""
scripts/backfill_dates.py - Phase 1 & 2 Date Normalization & imported_at Backfill.

Idempotent backfill script to:
1. Standardize invoice_date to ISO 8601 calendar date (YYYY-MM-DD).
2. Preserve original string in raw_invoice_date.
3. Record timezone-aware ISO 8601 imported_at timestamp based on file modification time.
4. Flag unparseable/missing dates for human review.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Optional, Tuple
from dateutil import parser as date_parser

# Configuration: Default assumption for ambiguous numeric dates (e.g. 03/04/2026)
# Under Indian commercial accounting standard, day comes first (DD/MM/YYYY).
DEFAULT_DATE_ASSUMPTION_DAY_FIRST = True

BASE_DIR = Path(__file__).resolve().parent.parent
OUTPUT_DIR = BASE_DIR / "output"
SAMPLES_DIR = BASE_DIR / "samples"


def parse_date_with_ambiguity(
    raw_str: Optional[str],
    day_first: bool = DEFAULT_DATE_ASSUMPTION_DAY_FIRST,
) -> Tuple[Optional[date], bool, Optional[str]]:
    """
    Parses a raw invoice date string.
    Returns: (parsed_date, is_ambiguous, reason)
    - If ambiguous (e.g. 02/06/2018 where day <= 12 and month <= 12 and day != month),
      is_ambiguous=True and day_first convention is used.
    - If unparseable or empty, returns (None, False, "unparseable/empty").
    """
    if not raw_str or not str(raw_str).strip():
        return None, False, "empty/missing"

    s = str(raw_str).strip()

    # 1. ISO format check (YYYY-MM-DD or YYYY/MM/DD): year is first, so format is strictly YYYY-MM-DD.
    # It is completely unambiguous and dayfirst must NOT be applied to it!
    iso_match = re.match(r"^(\d{4})[\/\-](\d{1,2})[\/\-](\d{1,2})(?:\s+.*)?$", s)
    if iso_match:
        year = int(iso_match.group(1))
        month = int(iso_match.group(2))
        day = int(iso_match.group(3))
        try:
            return date(year, month, day), False, None
        except ValueError as e:
            return None, False, f"invalid ISO date values ({e})"

    # 2. Check for ambiguous numeric format: A/B/YYYY, A-B-YYYY, A.B.YYYY where year is at the end
    num_match = re.match(r"^(\d{1,2})[\/\-\.](\d{1,2})[\/\-\.](\d{2,4})(?:\s+.*)?$", s)
    is_ambiguous = False

    if num_match:
        part1 = int(num_match.group(1))
        part2 = int(num_match.group(2))
        part3 = int(num_match.group(3))

        # Year at the end (4 digits or >= 100)
        if part3 >= 100 or len(num_match.group(3)) == 4:
            if part1 <= 12 and part2 <= 12 and part1 != part2:
                is_ambiguous = True

    try:
        dt = date_parser.parse(s, dayfirst=day_first)
        d = dt.date()
        # Plausibility check (2000 to 2035)
        if d.year < 2000 or d.year > 2035:
            return None, False, f"implausible year {d.year}"
        return d, is_ambiguous, None
    except (ValueError, OverflowError) as e:
        return None, False, f"parse error ({e})"


def backfill_invoices(dry_run: bool = True) -> list[dict]:
    """
    Inspects all JSON records in output/.
    If dry_run=False, copies output/ to output_backup_<timestamp>/ first,
    then updates the files idempotently.
    """
    if not OUTPUT_DIR.exists():
        print("Output directory does not exist.")
        return []

    files = sorted(OUTPUT_DIR.glob("*.json"))
    results = []

    ambiguous_count = 0
    missing_count = 0
    already_migrated = 0

    for json_path in files:
        data = json.loads(json_path.read_text(encoding="utf-8"))
        inv = data.get("invoice", {})

        current_date_val = inv.get("invoice_date")
        current_raw = inv.get("raw_invoice_date")
        current_imported_at = data.get("imported_at")

        # Idempotence check: if raw_invoice_date and imported_at both already exist, skip
        if current_raw is not None and current_imported_at is not None:
            already_migrated += 1
            results.append({
                "file": json_path.name,
                "status": "ALREADY_MIGRATED",
                "invoice_date": current_date_val,
                "raw_invoice_date": current_raw,
                "imported_at": current_imported_at,
                "is_ambiguous": False,
            })
            continue

        raw_to_parse = current_raw if current_raw is not None else current_date_val
        parsed_d, is_ambig, reason = parse_date_with_ambiguity(raw_to_parse)

        if is_ambig:
            ambiguous_count += 1
        if parsed_d is None:
            missing_count += 1

        # Determine imported_at from file mtime (timezone-aware UTC ISO 8601)
        # Note: mtime is an approximation of real ingestion time.
        sample_path = None
        for ext in [".pdf", ".png", ".jpg", ".jpeg", ".webp", ".eml"]:
            cand = SAMPLES_DIR / f"{json_path.stem}{ext}"
            if cand.exists():
                sample_path = cand
                break

        ref_file = sample_path if sample_path and sample_path.exists() else json_path
        mtime = ref_file.stat().st_mtime
        imported_at_iso = datetime.fromtimestamp(mtime, tz=timezone.utc).isoformat()

        # Build update record
        iso_date_str = parsed_d.isoformat() if parsed_d else None
        stored_raw = str(raw_to_parse).strip() if raw_to_parse is not None else None

        results.append({
            "file": json_path.name,
            "status": "NEEDS_UPDATE",
            "old_date": current_date_val,
            "parsed_iso_date": iso_date_str,
            "raw_invoice_date": stored_raw,
            "imported_at": imported_at_iso,
            "is_ambiguous": is_ambig,
            "reason": reason,
        })

    return results


def main():
    parser = argparse.ArgumentParser(description="Backfill invoice dates and imported_at")
    parser.add_argument("--dry-run", action="store_true", default=False, help="Print plan without modifying files")
    parser.add_argument("--apply", action="store_true", default=False, help="Execute the backfill after backing up")
    args = parser.parse_args()

    # Default to dry-run if neither or --dry-run is given
    is_dry = not args.apply

    print("=" * 80)
    print(f"FLOWEXTRACT BACKFILL: {'DRY RUN (No files will be modified)' if is_dry else 'APPLYING CHANGES'}")
    print(f"Default Ambiguity Rule: DD/MM/YYYY (Day-first = {DEFAULT_DATE_ASSUMPTION_DAY_FIRST})")
    print("=" * 80)

    results = backfill_invoices(dry_run=is_dry)

    print(f"\nTotal files analyzed: {len(results)}\n")
    print(f"{'File':<36} | {'Old Raw Date':<22} -> {'Parsed ISO':<12} | {'Ambiguous':<9} | {'Imported At'}")
    print("-" * 115)

    ambiguous_files = []
    missing_files = []

    for r in results:
        f_name = r["file"][:35]
        old_d = str(r.get("old_date", ""))[:21]
        new_d = str(r.get("parsed_iso_date", "null"))
        ambig_str = "YES" if r.get("is_ambiguous") else "NO"
        imp = r.get("imported_at", "")[:19] + "Z"

        if r.get("is_ambiguous"):
            ambiguous_files.append((r["file"], r.get("old_date"), r.get("parsed_iso_date")))
        if r.get("parsed_iso_date") is None:
            missing_files.append((r["file"], r.get("old_date"), r.get("reason")))

        print(f"{f_name:<36} | {old_d:<22} -> {new_d:<12} | {ambig_str:<9} | {imp}")

    print("\n" + "=" * 80)
    print("AMBIGUOUS DATES REPORT (DD/MM/YYYY assumed per Indian convention):")
    print("=" * 80)
    if ambiguous_files:
        for f, old, new in ambiguous_files:
            print(f"  • {f:<40} : '{old}' parsed as {new} (Day <= 12, Month <= 12)")
    else:
        print("  None detected.")

    print("\n" + "=" * 80)
    print("UNPARSEABLE / MISSING DATES REPORT (Set to null, flagged for review):")
    print("=" * 80)
    if missing_files:
        for f, old, reason in missing_files:
            print(f"  • {f:<40} : '{old}' -> null ({reason})")
    else:
        print("  None detected.")

    if not is_dry:
        # Create backup directory
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_dir = BASE_DIR / f"output_backup_{ts}"
        print(f"\nBacking up {OUTPUT_DIR} -> {backup_dir} ...")
        shutil.copytree(OUTPUT_DIR, backup_dir)
        print("Backup created successfully.")

        # Apply updates
        applied_count = 0
        for r in results:
            if r["status"] == "ALREADY_MIGRATED":
                continue
            json_path = OUTPUT_DIR / r["file"]
            data = json.loads(json_path.read_text(encoding="utf-8"))
            inv = data.setdefault("invoice", {})

            inv["invoice_date"] = r["parsed_iso_date"]
            inv["raw_invoice_date"] = r["raw_invoice_date"]
            data["imported_at"] = r["imported_at"]

            # If date could not be parsed, ensure flagged for review
            if r["parsed_iso_date"] is None:
                data["needs_review"] = True
                issues = data.setdefault("validation_issues", [])
                if not any(i.get("check") == "date_sanity" for i in issues):
                    issues.append({
                        "check": "date_sanity",
                        "severity": "error",
                        "field": "invoice_date",
                        "message": f"Invoice date '{r['raw_invoice_date']}' is missing or unparseable.",
                    })

            json_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
            applied_count += 1

        print(f"\nApplied updates to {applied_count} files successfully.")


if __name__ == "__main__":
    main()
