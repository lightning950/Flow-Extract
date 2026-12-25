"""
Tests for deterministic usage memory (ask_events, visit_snapshots), suggestion engine
(no repeats, delta labels, affinity, limits, 1-invoice/empty, follow-ups), controls, and RLS.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import tempfile
import unittest

import suggestions
from extract import ExtractionResult, Invoice
from storage import files_backend, get_repos, reset_repos_cache


def _make_entries(n: int, needs_review_n: int = 0, vendor: str = "Clicktech") -> list[tuple]:
    entries = []
    for i in range(1, n + 1):
        res = ExtractionResult(
            document_id=f"DOC-{i:04d}",
            invoice=Invoice(
                vendor_name=vendor if i <= 2 else f"Vendor {i}",
                invoice_number=f"INV-{i}",
                subtotal=100.0,
                tax=18.0,
                total=118.0,
                gl_category="IT Hardware",
            ),
            needs_review=(i <= needs_review_n),
        )
        entries.append((None, Path(f"{i}.json"), res))
    return entries


class TestSuggestionsAndMemory(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_backend = os.environ.get("STORAGE_BACKEND")
        self._orig_root = files_backend.ROOT_DIR
        os.environ["STORAGE_BACKEND"] = "files"
        files_backend.ROOT_DIR = Path(self._tmp.name)
        reset_repos_cache()
        self.repos = get_repos()
        self.ws = "ws_memory_test_0001"
        self.repos.workspaces.get_or_create(self.ws)

    def tearDown(self) -> None:
        reset_repos_cache()
        files_backend.ROOT_DIR = self._orig_root
        if self._orig_backend is None:
            os.environ.pop("STORAGE_BACKEND", None)
        else:
            os.environ["STORAGE_BACKEND"] = self._orig_backend
        self._tmp.cleanup()

    def test_intent_extraction_and_dedupe(self) -> None:
        self.assertEqual(suggestions.extract_intent([{"name": "run_ap_audit", "args": {}}]), ("audit", {}))
        self.assertEqual(
            suggestions.extract_intent([{"name": "get_tax_breakdown", "args": {"vendor": "Clicktech"}}]),
            ("gst_breakdown", {"vendor": "Clicktech"}),
        )
        self.assertEqual(
            suggestions.extract_intent([{"name": "get_spend_summary", "args": {"group_by": "vendor"}}]),
            ("spend_summary", {"group_by": "vendor"}),
        )

        # Dedupe by intent_key + params in same conv & data_version
        self.repos.memory.record_ask_event(self.ws, "c1", "review_status", {}, "v1")
        self.repos.memory.record_ask_event(self.ws, "c1", "review_status", {}, "v1")
        self.assertEqual(len(self.repos.memory.list_ask_events(self.ws)), 1)

    def test_no_repeats_delta_reoffer_affinity_and_limits(self) -> None:
        entries = _make_entries(6, needs_review_n=2, vendor="Clicktech")
        snap = {"taken_at": "2026-12-24T10:00:00+00:00", "invoice_count": 4, "needs_review_count": 1, "mismatch_count": 0}
        facts = suggestions.compute_workspace_facts(entries, latest_snapshot=snap)
        self.assertIsNotNone(facts["since_last_visit"])
        self.assertEqual(facts["since_last_visit"]["invoice_delta"], 2)
        self.assertEqual(facts["since_last_visit"]["review_delta"], 1)

        now = datetime(2026, 12, 25, 12, 0, 0, tzinfo=timezone.utc)

        # 1. Same conv & same data_version -> review_status is NOT repeated
        events_same = [{
            "conversation_id": "c1",
            "intent_key": "review_status",
            "params": {},
            "data_version": "v2",
            "asked_at": (now - timedelta(minutes=5)).isoformat(),
        }]
        s1 = suggestions.compute_suggestions(facts, events_same, current_conv_id="c1", data_version="v2", now_dt=now)
        self.assertLessEqual(len(s1["start_chips"]), 3)
        self.assertFalse(any(c["intent_key"] == "review_status" for c in s1["start_chips"]))

        # 2. Data version changed -> review_status re-offered with delta label
        events_old_ver = [{
            "conversation_id": "c1",
            "intent_key": "review_status",
            "params": {},
            "data_version": "v1",
            "asked_at": (now - timedelta(minutes=5)).isoformat(),
        }]
        s2 = suggestions.compute_suggestions(facts, events_old_ver, current_conv_id="c1", data_version="v2", now_dt=now)
        rev_chips = [c for c in s2["start_chips"] if c["intent_key"] == "review_status"]
        self.assertEqual(len(rev_chips), 1)
        self.assertIn("Re-check", rev_chips[0]["label"])

        # 3. Affinity boosts frequent intent from earlier conversations
        events_affinity = [
            {"conversation_id": "c_old1", "intent_key": "audit", "params": {}, "data_version": "v1", "asked_at": (now - timedelta(days=3)).isoformat()},
            {"conversation_id": "c_old2", "intent_key": "audit", "params": {}, "data_version": "v1", "asked_at": (now - timedelta(days=2)).isoformat()},
            {"conversation_id": "c_old3", "intent_key": "audit", "params": {}, "data_version": "v1", "asked_at": (now - timedelta(days=2)).isoformat()},
        ]
        s3 = suggestions.compute_suggestions(facts, events_affinity, current_conv_id="c_new", data_version="v2", personalization_enabled=True, now_dt=now)
        audit_chip = next(c for c in s3["start_chips"] if c["intent_key"] == "audit")
        self.assertGreater(audit_chip["score"], 1.0)

    def test_empty_and_single_invoice_and_followups(self) -> None:
        empty_facts = suggestions.compute_workspace_facts([])
        s_empty = suggestions.compute_suggestions(empty_facts, [], data_version="v0")
        self.assertEqual(s_empty["start_chips"], [])

        one_entry = _make_entries(1, needs_review_n=0)
        one_facts = suggestions.compute_workspace_facts(one_entry)
        s_one = suggestions.compute_suggestions(
            one_facts,
            [],
            last_outcome={"kind": "spend_summary"},
            data_version="v1",
        )
        # With 1 invoice, no comparisons ("Show the top vendor", "Break it down by month", "Run an audit")
        labels = [c["label"] for c in s_one["start_chips"] + s_one["followups"]]
        self.assertNotIn("Show the top vendor", labels)
        self.assertNotIn("Break it down by month", labels)
        self.assertNotIn("Run an audit", labels)

        # Follow-ups per outcome
        many_facts = suggestions.compute_workspace_facts(_make_entries(6, needs_review_n=1))
        s_rev = suggestions.compute_suggestions(
            many_facts, [], last_outcome={"type": "review", "doc_ids": ["DOC-0001"]}, data_version="v1"
        )
        self.assertEqual([c["label"] for c in s_rev["followups"]], ["Open DOC-0001", "Why was it flagged?", "Check GST on it"])

        s_audit = suggestions.compute_suggestions(
            many_facts, [], last_outcome={"kind": "audit"}, data_version="v1"
        )
        self.assertTrue(any(c["label"] == "Export the audit" for c in s_audit["followups"]))

    def test_clear_memory_and_personalization_off_switch(self) -> None:
        self.repos.memory.set_personalization_enabled(self.ws, False)
        self.repos.memory.record_ask_event(self.ws, "c1", "audit", {}, "v1")
        self.repos.memory.record_visit_snapshot(self.ws, "v1", 5, 1, 0)
        self.assertEqual(self.repos.memory.list_ask_events(self.ws), [])
        self.assertIsNone(self.repos.memory.get_latest_snapshot(self.ws))

        self.repos.memory.set_personalization_enabled(self.ws, True)
        self.repos.memory.record_ask_event(self.ws, "c1", "audit", {}, "v1")
        self.repos.memory.record_visit_snapshot(self.ws, "v1", 5, 1, 0)
        self.assertEqual(len(self.repos.memory.list_ask_events(self.ws)), 1)
        self.repos.memory.clear_memory(self.ws)
        self.assertEqual(self.repos.memory.list_ask_events(self.ws), [])
        self.assertIsNone(self.repos.memory.get_latest_snapshot(self.ws))


@unittest.skipUnless(os.environ.get("DATABASE_URL_TEST"), "Set DATABASE_URL_TEST to run Postgres RLS tests")
class TestMemoryPostgresRLS(unittest.TestCase):
    def setUp(self) -> None:
        from storage.postgres_backend import build_postgres_repos

        self.repos, self.pm = build_postgres_repos(os.environ["DATABASE_URL_TEST"])
        self.ws_a = "ws_mem_rls_aaaaaaaaaaaaaaa"
        self.ws_b = "ws_mem_rls_bbbbbbbbbbbbbbb"
        self.repos.workspaces.delete_workspace(self.ws_a)
        self.repos.workspaces.delete_workspace(self.ws_b)
        self.repos.workspaces.get_or_create(self.ws_a)
        self.repos.workspaces.get_or_create(self.ws_b)

    def tearDown(self) -> None:
        self.repos.workspaces.delete_workspace(self.ws_a)
        self.repos.workspaces.delete_workspace(self.ws_b)
        self.pm.close()

    def test_rls_isolates_ask_events_and_visit_snapshots(self) -> None:
        self.repos.memory.record_ask_event(self.ws_a, "c1", "audit", {}, "v1")
        self.repos.memory.record_visit_snapshot(self.ws_a, "v1", 3, 1, 0)

        with self.pm.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    DO $$
                    BEGIN
                        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'rls_tester') THEN
                            CREATE ROLE rls_tester NOSUPERUSER NOBYPASSRLS NOLOGIN;
                        END IF;
                    END $$;
                    """
                )
                cur.execute("GRANT USAGE ON SCHEMA public TO rls_tester")
                cur.execute("GRANT SELECT, DELETE ON TABLE ask_events, visit_snapshots TO rls_tester")
            conn.commit()

        with self.pm.tenant_tx(self.ws_b) as conn:
            with conn.cursor() as cur:
                cur.execute("SET LOCAL ROLE rls_tester")
                cur.execute("SELECT id FROM ask_events")
                self.assertEqual(cur.fetchall(), [])
                cur.execute("SELECT id FROM visit_snapshots")
                self.assertEqual(cur.fetchall(), [])


if __name__ == "__main__":
    unittest.main()
