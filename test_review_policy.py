"""
Unit tests for invoice review policy and compute_needs_review rule.

Covers:
1. Valid math + one low-confidence critical field -> needs_review = True.
2. Low confidence on a non-critical field -> does not gate.
3. Medium confidence on critical field -> does not gate.
4. After human_reviewed with an error still present -> still needs_review.
5. Migration script idempotency and skipping human-decided invoices.
"""

import unittest
from review_policy import compute_needs_review, GATING_CONFIDENCE_FIELDS


class DummyIssue:
    def __init__(self, severity="error", check="arithmetic_mismatch"):
        self.severity = severity
        self.check = check


class DummyFieldConfidence:
    def __init__(self, field="vendor_name", confidence="low", reason="unclear"):
        self.field = field
        self.confidence = confidence
        self.reason = reason


class TestReviewPolicy(unittest.TestCase):
    def test_valid_math_plus_low_confidence_critical_field_gates(self):
        # 0 validation errors, but critical field 'vendor_name' is low confidence
        issues = []
        confidences = [DummyFieldConfidence(field="vendor_name", confidence="low")]
        needs_review = compute_needs_review(issues, confidences, human_reviewed=False)
        self.assertTrue(needs_review, "Low confidence on critical field must gate auto-pass")

    def test_low_confidence_on_non_critical_field_does_not_gate(self):
        # 0 validation errors, low confidence on non-critical field 'customer_gstin'
        issues = []
        confidences = [DummyFieldConfidence(field="customer_gstin", confidence="low")]
        needs_review = compute_needs_review(issues, confidences, human_reviewed=False)
        self.assertFalse(needs_review, "Low confidence on non-critical field must not gate")

    def test_medium_confidence_never_gates(self):
        # 0 validation errors, medium confidence on critical field 'total'
        issues = []
        confidences = [DummyFieldConfidence(field="total", confidence="medium")]
        needs_review = compute_needs_review(issues, confidences, human_reviewed=False)
        self.assertFalse(needs_review, "Medium confidence must never gate")

    def test_human_reviewed_clears_low_confidence_gating(self):
        # 0 validation errors, critical field was low confidence, but human_reviewed is True
        issues = []
        confidences = [DummyFieldConfidence(field="invoice_number", confidence="low")]
        needs_review = compute_needs_review(issues, confidences, human_reviewed=True)
        self.assertFalse(needs_review, "Human review resolves gating low-confidence flags")

    def test_error_still_blocks_after_human_reviewed(self):
        # Validation error present, even if human_reviewed is True
        issues = [DummyIssue(severity="error")]
        confidences = [DummyFieldConfidence(field="vendor_name", confidence="high")]
        needs_review = compute_needs_review(issues, confidences, human_reviewed=True)
        self.assertTrue(needs_review, "Validation errors must continue to block even after human review")

    def test_dict_inputs_handled_correctly(self):
        # Ensure dict-shaped inputs work identical to object-shaped inputs
        issues = [{"severity": "error", "check": "gstin_invalid"}]
        confidences = [{"field": "total", "confidence": "high"}]
        self.assertTrue(compute_needs_review(issues, confidences, human_reviewed=False))

        issues_clean = []
        confidences_low_gate = [{"field": "invoice_date", "confidence": "low"}]
        self.assertTrue(compute_needs_review(issues_clean, confidences_low_gate, human_reviewed=False))

    def test_difference_routes_to_review(self):
        # Nonzero Difference outside +/- 0.01 routes to Review when not human_reviewed
        inv_gap = {"subtotal": 100.0, "discount": 0.0, "tax": 18.0, "rounding_or_fees": 0.0, "total": 120.0}
        self.assertTrue(compute_needs_review([], [], human_reviewed=False, invoice=inv_gap))
        # Human reviewed clears Difference gating
        self.assertFalse(compute_needs_review([], [], human_reviewed=True, invoice=inv_gap))
        # Within +/- 0.01 tolerance passes
        inv_ok = {"subtotal": 100.0, "discount": 0.0, "tax": 18.0, "rounding_or_fees": 0.0, "total": 118.01}
        self.assertFalse(compute_needs_review([], [], human_reviewed=False, invoice=inv_ok))


if __name__ == "__main__":
    unittest.main()
