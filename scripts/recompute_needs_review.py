"""
One-time idempotent migration script to recompute needs_review for auto-passed invoices.

Rules:
- Skips invoices that a human approved/reviewed (human_reviewed == True) or rejected (rejected == True).
- Evaluates auto-passed invoices under compute_needs_review (zero errors AND zero gating low-confidence).
- Moves any auto-passed invoice with gating low-confidence to Review (needs_review = True).
- Idempotent: running multiple times does not corrupt or duplicate state.
"""

import json
from pathlib import Path
import sys

# Add project root to sys.path
ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from review_policy import compute_needs_review, GATING_CONFIDENCE_FIELDS
from validate import validate_invoice

OUTPUT_DIR = ROOT_DIR / "output"


def run_migration():
    if not OUTPUT_DIR.exists():
        print(f"Output directory {OUTPUT_DIR} does not exist.")
        return

    json_files = sorted(OUTPUT_DIR.glob("*.json"))
    total_files = len(json_files)
    skipped_human = 0
    skipped_rejected = 0
    moved_passed_to_review = 0
    kept_in_review = 0
    kept_in_passed = 0

    print(f"\n=======================================================")
    print(f"Recomputing needs_review for {total_files} invoices in output/")
    print(f"=======================================================\n")

    for jpath in json_files:
        try:
            data = json.loads(jpath.read_text(encoding="utf-8"))
        except Exception as e:
            print(f"Error reading {jpath.name}: {e}")
            continue

        is_human = bool(data.get("human_reviewed", False))
        is_rejected = bool(data.get("rejected", False))
        old_needs_review = bool(data.get("needs_review", False))

        if is_rejected:
            skipped_rejected += 1
            continue

        if is_human:
            skipped_human += 1
            continue

        # Extract issues and confidences
        issues = data.get("validation_issues", [])
        field_confidences = data.get("field_confidences", [])

        # Recompute needs_review under the single source of truth
        new_needs_review = compute_needs_review(
            issues=issues,
            field_confidences=field_confidences,
            human_reviewed=False,
        )

        if not old_needs_review and new_needs_review:
            # Invoice was auto-passed, but fails the new gating low-confidence rule!
            moved_passed_to_review += 1
            data["needs_review"] = True
            jpath.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
            print(f"  [MOVED TO REVIEW] {jpath.name} (had gating low-confidence or validation issues)")
        elif old_needs_review and not new_needs_review:
            # (Unlikely, but for completeness)
            data["needs_review"] = False
            jpath.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
            kept_in_passed += 1
        elif old_needs_review:
            kept_in_review += 1
        else:
            kept_in_passed += 1

    print("\n---------------- Migration Summary ----------------")
    print(f"Total invoices examined:             {total_files}")
    print(f"Skipped (Human reviewed/approved):   {skipped_human}")
    print(f"Skipped (Rejected):                  {skipped_rejected}")
    print(f"Moved from Passed -> Review:         {moved_passed_to_review}")
    print(f"Remained in Review:                  {kept_in_review}")
    print(f"Remained in Passed:                  {kept_in_passed}")
    print("---------------------------------------------------\n")


if __name__ == "__main__":
    run_migration()
