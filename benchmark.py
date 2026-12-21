"""
Evaluation script for invoice extraction & deterministic validation.
Run: python benchmark.py [--ground-truth path/to/gt_dir]
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

from ui_logic import load_results


def _close_num(a, b, tol=0.05) -> bool:
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    return abs(float(a) - float(b)) <= tol


def run_benchmark(gt_dir: Path | None = None) -> None:
    results = load_results()
    total = len(results)
    print(f"=== FlowExtract Benchmark ({total} extracted records) ===")
    if total == 0:
        print("No extracted JSON files found in output/.")
        return

    fields_to_check = [
        "vendor_name",
        "invoice_date",
        "invoice_number",
        "subtotal",
        "tax",
        "total",
        "vendor_gstin",
    ]
    present_counts = Counter()
    reconciled_count = 0
    needs_review_count = 0
    issue_counts = Counter()

    for _, _, res in results:
        inv = res.invoice
        for f in fields_to_check:
            val = getattr(inv, f, None)
            if val is not None and str(val).strip() != "":
                present_counts[f] += 1
        if inv.line_items:
            present_counts["line_items"] += 1

        diff = (
            (inv.subtotal or 0.0)
            - (getattr(inv, "discount", 0.0) or 0.0)
            + (inv.tax or 0.0)
            + (getattr(inv, "rounding_or_fees", 0.0) or 0.0)
            - (inv.total or 0.0)
        )
        if abs(diff) <= 0.01:
            reconciled_count += 1
        if res.needs_review:
            needs_review_count += 1
        for iss in res.validation_issues:
            issue_counts[iss.check] += 1

    print(f"Math reconciled (abs(Difference) <= 0.01): {reconciled_count}/{total} ({reconciled_count / total * 100:.1f}%)")
    print(f"Flagged needs_review: {needs_review_count}/{total}")
    print("\nField completeness:")
    for f in fields_to_check + ["line_items"]:
        c = present_counts[f]
        print(f"  {f:<16}: {c}/{total} ({c / total * 100:.1f}%)")

    if issue_counts:
        print("\nValidation issues triggered:")
        for chk, cnt in issue_counts.most_common():
            print(f"  {chk:<28}: {cnt}")

    if gt_dir:
        if not gt_dir.exists():
            print(f"\nGround truth directory not found: {gt_dir}")
            return
        matched = 0
        exact = Counter()
        for _, jp, res in results:
            gt_path = gt_dir / jp.name
            if not gt_path.exists():
                continue
            matched += 1
            gt = json.loads(gt_path.read_text(encoding="utf-8"))
            gt_inv = gt.get("invoice", gt)
            inv = res.invoice
            if str(inv.vendor_name or "").strip().lower() == str(gt_inv.get("vendor_name") or "").strip().lower():
                exact["vendor_name"] += 1
            if str(inv.invoice_date or "") == str(gt_inv.get("invoice_date") or ""):
                exact["invoice_date"] += 1
            if str(inv.invoice_number or "").strip().lower() == str(gt_inv.get("invoice_number") or "").strip().lower():
                exact["invoice_number"] += 1
            if _close_num(inv.subtotal, gt_inv.get("subtotal")):
                exact["subtotal"] += 1
            if _close_num(inv.tax, gt_inv.get("tax")):
                exact["tax"] += 1
            if _close_num(inv.total, gt_inv.get("total")):
                exact["total"] += 1

        print(f"\nGround truth comparison ({matched} matched files):")
        if matched > 0:
            for f in ["vendor_name", "invoice_date", "invoice_number", "subtotal", "tax", "total"]:
                print(f"  {f:<16}: {exact[f]}/{matched} ({exact[f] / matched * 100:.1f}%)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Benchmark extracted invoices and validation checks.")
    parser.add_argument("--ground-truth", type=Path, default=None, help="Optional ground truth JSON directory.")
    args = parser.parse_args()
    run_benchmark(args.ground_truth)
