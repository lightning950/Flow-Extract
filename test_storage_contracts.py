"""
Shared repository contract tests for STORAGE_BACKEND='files' and 'postgres',
plus workspace cookie, limits, crash recovery, and prod requirements checks.
Synthetic fixtures only; dev data in samples/ and output/ is never touched.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

import jobs as invoice_jobs
from storage.ports import RepoBundle
import workspace_auth


class _SharedRepoContractMixin:
    repos: RepoBundle
    ws_a: str
    ws_b: str

    def test_workspace_isolation_and_doc_seq_never_reused(self):
        self.repos.workspaces.get_or_create(self.ws_a)
        self.repos.workspaces.get_or_create(self.ws_b)

        seq1 = self.repos.invoices.allocate_doc_seq(self.ws_a)
        seq2 = self.repos.invoices.allocate_doc_seq(self.ws_a)
        self.assertEqual((seq1, seq2), (1, 2))

        self.repos.invoices.create_queued(self.ws_a, "inv_a1", seq1, "hash_a1", "a1.pdf", "application/pdf")
        self.repos.invoices.create_queued(self.ws_a, "inv_a2", seq2, "hash_a2", "a2.pdf", "application/pdf")
        self.repos.blobs.put(self.ws_a, "inv_a1", b"%PDF-1.4 test", "a1.pdf")

        # ws_b cannot see ws_a's invoices, blobs, or chat
        self.assertEqual(self.repos.invoices.list_all(self.ws_b), [])
        self.assertIsNone(self.repos.invoices.get(self.ws_b, "inv_a1"))
        self.assertIsNone(self.repos.blobs.get(self.ws_b, "inv_a1"))
        self.assertFalse(self.repos.invoices.delete(self.ws_b, "inv_a1"))

        # Delete highest invoice in ws_a -> doc_seq must still advance to 3 (never reuse 2)
        self.assertTrue(self.repos.invoices.delete(self.ws_a, "inv_a2"))
        seq3 = self.repos.invoices.allocate_doc_seq(self.ws_a)
        self.assertEqual(seq3, 3)

        # Content hash idempotency within workspace
        found = self.repos.invoices.find_by_content_hash(self.ws_a, "hash_a1")
        self.assertIsNotNone(found)
        self.assertEqual(found.id, "inv_a1")

    def test_chunks_embed_model_isolation_and_chat_audit_persistence(self):
        self.repos.workspaces.get_or_create(self.ws_a)
        self.repos.workspaces.get_or_create(self.ws_b)
        seq1 = self.repos.invoices.allocate_doc_seq(self.ws_a)
        self.repos.invoices.create_queued(self.ws_a, "inv_c1", seq1, "hash_c1", "c1.pdf", "application/pdf")

        vec_a = [1.0, 0.0, 0.0] + [0.0] * 765
        self.repos.chunks.replace_invoice_chunks(self.ws_a, "inv_c1", [(0, "hello solar", vec_a)], "model-a")
        self.repos.chunks.replace_invoice_chunks(self.ws_a, "inv_c1", [(0, "hello solar", vec_a)], "model-a")
        # Querying with a different embed_model returns empty (never mixes models)
        self.assertEqual(self.repos.chunks.search(self.ws_a, vec_a, "model-b", k=5), [])
        hits = self.repos.chunks.search(self.ws_a, vec_a, "model-a", k=5)
        self.assertEqual(len(hits), 1)
        self.assertEqual(self.repos.chunks.search(self.ws_b, vec_a, "model-a", k=5), [])

        self.repos.chat.append_message(self.ws_a, {"role": "user", "content": "Hi Arc"})
        self.assertEqual(len(self.repos.chat.list_messages(self.ws_a)), 1)
        self.assertEqual(len(self.repos.chat.list_messages(self.ws_b)), 0)

        self.repos.audit.append_event(self.ws_a, "inv_c1", "received", actor="system")
        self.assertEqual(len(self.repos.audit.get_events(self.ws_a, "inv_c1")), 1)
        self.assertEqual(len(self.repos.audit.get_events(self.ws_b, "inv_c1")), 0)

    def test_job_crash_recovery_retries_and_usage_counters(self):
        self.repos.workspaces.get_or_create(self.ws_a)
        seq = self.repos.invoices.allocate_doc_seq(self.ws_a)
        self.repos.invoices.create_queued(self.ws_a, "inv_j1", seq, "hash_j1", "j1.pdf", "application/pdf")

        j = self.repos.jobs.enqueue(self.ws_a, "inv_j1")
        claimed = self.repos.jobs.claim_next()
        self.assertIsNotNone(claimed)
        self.assertEqual(claimed.status, "running")

        # Simulate server crash mid-job -> startup reset_stuck_running re-queues it
        reset_cnt = self.repos.jobs.reset_stuck_running()
        self.assertGreaterEqual(reset_cnt, 1)
        reclaimed = self.repos.jobs.claim_next()
        self.assertIsNotNone(reclaimed)
        self.assertEqual(reclaimed.id, j.id)

        # Retry up to 3 attempts then mark failed
        for _ in range(2):
            r = self.repos.jobs.mark_retry_or_failed(j.id, self.ws_a, "transient", max_attempts=3)
            self.assertEqual(r.status, "queued")
        r3 = self.repos.jobs.mark_retry_or_failed(j.id, self.ws_a, "final err", max_attempts=3)
        self.assertEqual(r3.status, "failed")

        # Usage counters
        c1 = self.repos.usage.increment("2026-12-24", f"ws:{self.ws_a}", "chat", 1)
        c2 = self.repos.usage.get_count("2026-12-24", f"ws:{self.ws_a}", "chat")
        self.assertEqual(c1, c2)


class TestFilesBackendContracts(unittest.TestCase, _SharedRepoContractMixin):
    def setUp(self):
        from storage.files_backend import build_files_repos

        self.repos = build_files_repos()
        self.ws_a = "ws_contract_test_a"
        self.ws_b = "ws_contract_test_b"
        self.repos.workspaces.delete_workspace(self.ws_a)
        self.repos.workspaces.delete_workspace(self.ws_b)

    def tearDown(self):
        self.repos.workspaces.delete_workspace(self.ws_a)
        self.repos.workspaces.delete_workspace(self.ws_b)

    def test_retention_sweep_removes_inactive_workspace(self):
        self.repos.workspaces.get_or_create(self.ws_a)
        from storage.files_backend import _ws_dirs

        mf = _ws_dirs(self.ws_a)["meta"] / "workspace.json"
        data = json.loads(mf.read_text(encoding="utf-8"))
        data["last_active_at"] = "2020-01-01T00:00:00+00:00"
        mf.write_text(json.dumps(data), encoding="utf-8")

        removed = self.repos.workspaces.delete_inactive_older_than(days=7)
        self.assertGreaterEqual(removed, 1)
        self.assertIsNone(self.repos.workspaces.get(self.ws_a))


@unittest.skipUnless(os.environ.get("DATABASE_URL_TEST"), "Set DATABASE_URL_TEST to run Postgres + RLS contract tests")
class TestPostgresBackendContracts(unittest.TestCase, _SharedRepoContractMixin):
    def setUp(self):
        from storage.postgres_backend import build_postgres_repos

        self.repos, self.pm = build_postgres_repos(os.environ["DATABASE_URL_TEST"])
        self.ws_a = "ws_pg_test_aaaaaaaaaaaaaaaa"
        self.ws_b = "ws_pg_test_bbbbbbbbbbbbbbbb"
        self.repos.workspaces.delete_workspace(self.ws_a)
        self.repos.workspaces.delete_workspace(self.ws_b)

    def tearDown(self):
        self.repos.workspaces.delete_workspace(self.ws_a)
        self.repos.workspaces.delete_workspace(self.ws_b)
        self.pm.close()

    def test_rls_blocks_unfiltered_and_cross_workspace_queries(self):
        self.repos.workspaces.get_or_create(self.ws_a)
        self.repos.workspaces.get_or_create(self.ws_b)
        seq = self.repos.invoices.allocate_doc_seq(self.ws_a)
        self.repos.invoices.create_queued(self.ws_a, "inv_rls", seq, "hash_rls", "rls.pdf", "application/pdf")

        # Superusers bypass FORCE ROW LEVEL SECURITY in Postgres; switch to a non-superuser role to verify RLS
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
                cur.execute("GRANT SELECT, DELETE ON TABLE invoices TO rls_tester")
            conn.commit()

        # Unfiltered SELECT under ws_b's RLS context must return 0 rows from ws_a
        with self.pm.tenant_tx(self.ws_b) as conn:
            with conn.cursor() as cur:
                cur.execute("SET LOCAL ROLE rls_tester")
                cur.execute("SELECT id FROM invoices")
                self.assertEqual(cur.fetchall(), [])
                cur.execute("DELETE FROM invoices WHERE id = %s", ("inv_rls",))
                self.assertEqual(cur.rowcount, 0)


class TestAuthLimitsAndRequirements(unittest.TestCase):
    def test_signed_workspace_cookie_validation(self):
        ws_id = workspace_auth.new_workspace_id()
        cookie = workspace_auth.sign_workspace_id(ws_id)
        self.assertEqual(workspace_auth.verify_signed_cookie(cookie), ws_id)
        self.assertIsNone(workspace_auth.verify_signed_cookie(cookie + "tamper"))
        self.assertIsNone(workspace_auth.verify_signed_cookie("invalid_id.abcdef"))

    def test_storage_limits_and_global_cap_message(self):
        from storage.files_backend import build_files_repos

        repos = build_files_repos()
        valid_png = b"\x89PNG\r\n\x1a\n" + b"123"
        with patch("jobs.get_repos", return_value=repos):
            err_big = invoice_jobs.check_upload_limits("default", 6 * 1024 * 1024, "big.png", valid_png)
            self.assertIn("5 MB", err_big)

        with patch("jobs.get_repos", return_value=repos), patch.object(
            repos.usage, "global_db_bytes", return_value=800 * 1024 * 1024
        ):
            err_cap = invoice_jobs.check_upload_limits("default", 1024, "ok.png", valid_png)
            self.assertIn("shared storage limit", err_cap)

    def test_prod_requirements_exclude_torch_and_sentence_transformers(self):
        prod = Path(__file__).parent / "requirements-prod.txt"
        txt = prod.read_text(encoding="utf-8").lower()
        self.assertNotIn("torch", txt)
        self.assertNotIn("sentence-transformers", txt)
        self.assertNotIn("chromadb", txt)


if __name__ == "__main__":
    unittest.main()
