"""
Tests for multi-conversation persistence, deterministic titling, follow-up context,
persistent answer cache (hit/miss/invalidation/normalization), limits, and RLS isolation.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import chat
from extract import ExtractionResult, Invoice
from storage import files_backend, get_repos, reset_repos_cache


class TestConversationsAndCache(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_backend = os.environ.get("STORAGE_BACKEND")
        self._orig_root = files_backend.ROOT_DIR
        os.environ["STORAGE_BACKEND"] = "files"
        files_backend.ROOT_DIR = Path(self._tmp.name)
        reset_repos_cache()
        chat.invalidate_answer_cache()
        self.repos = get_repos()
        self.ws = "ws_conv_test_0001"
        self.repos.workspaces.get_or_create(self.ws)

    def tearDown(self) -> None:
        reset_repos_cache()
        chat.invalidate_answer_cache()
        files_backend.ROOT_DIR = self._orig_root
        if self._orig_backend is None:
            os.environ.pop("STORAGE_BACKEND", None)
        else:
            os.environ["STORAGE_BACKEND"] = self._orig_backend
        self._tmp.cleanup()

    def test_legacy_chat_migration_rename_delete_undo_and_limits(self) -> None:
        # Write legacy chat_history.jsonl without conversation_id
        from storage.files_backend import _ws_dirs
        meta = _ws_dirs(self.ws)["meta"]
        meta.mkdir(parents=True, exist_ok=True)
        (meta / "chat_history.jsonl").write_text(
            json.dumps({"id": "m1", "role": "user", "content": "Old question", "created_at": "2026-12-20T10:00:00+00:00"}) + "\n",
            encoding="utf-8",
        )

        convs = self.repos.conversations.list_conversations(self.ws)
        self.assertEqual(len(convs), 1)
        self.assertEqual(convs[0].title, "Earlier chat")
        self.assertEqual(convs[0].message_count, 1)

        # Reuse empty conversation instead of creating another
        c_new, evicted = self.repos.conversations.create_or_reuse_empty(self.ws)
        self.assertIsNone(evicted)
        self.assertNotEqual(c_new.id, convs[0].id)
        c_reused, _ = self.repos.conversations.create_or_reuse_empty(self.ws)
        self.assertEqual(c_reused.id, c_new.id)

        # User rename is preserved against auto-title overwrite
        renamed = self.repos.conversations.rename(self.ws, c_new.id, "Q4 Tax Audit", title_source="user")
        self.assertEqual(renamed.title, "Q4 Tax Audit")
        still_user = self.repos.conversations.rename(self.ws, c_new.id, "Auto Title", title_source="auto")
        self.assertEqual(still_user.title, "Q4 Tax Audit")

        # Soft delete + undo restore
        self.assertTrue(self.repos.conversations.soft_delete(self.ws, c_new.id))
        self.assertIsNone(self.repos.conversations.get(self.ws, c_new.id))
        restored = self.repos.conversations.restore(self.ws, c_new.id)
        self.assertIsNotNone(restored)

        # 30-chat cap evicts oldest non-active conversation
        self.repos.chat.append_message(self.ws, {"role": "user", "content": "hello"}, conversation_id=c_new.id)
        for i in range(30):
            c_i, _ = self.repos.conversations.create_or_reuse_empty(self.ws, title=f"Chat {i}")
            self.repos.chat.append_message(self.ws, {"role": "user", "content": f"q {i}"}, conversation_id=c_i.id)
        all_convs = self.repos.conversations.list_conversations(self.ws)
        self.assertEqual(len(all_convs), 30)

    def test_deterministic_titles(self) -> None:
        self.assertEqual(chat.generate_conversation_title("What still needs review?"), "Review status")
        self.assertEqual(chat.generate_conversation_title("Show GST for Clicktech", [{"name": "get_tax_breakdown", "args": {"vendor": "Clicktech"}}]), "GST: Clicktech")
        self.assertEqual(chat.generate_conversation_title("Total spend by category"), "Spend by category")
        self.assertEqual(chat.generate_conversation_title("Run a full AP audit"), "Audit")
        long_q = "Which invoice had the weird service charge from last month?"
        self.assertEqual(chat.generate_conversation_title(long_q), long_q[:40].rstrip())

    def test_followup_context_resolution_and_used_context_flag(self) -> None:
        fake_valid = [(None, Path("1.json"), ExtractionResult(document_id="DOC-0001", invoice=Invoice(vendor_name="Clicktech", total=500.0)))]
        fc = SimpleNamespace(name="list_exceptions", args={"kind": "needs_review"})
        turn1_tool = SimpleNamespace(candidates=[SimpleNamespace(content=SimpleNamespace(parts=[SimpleNamespace(function_call=fc)]))], text=None)
        turn1_ans = SimpleNamespace(candidates=[SimpleNamespace(content=SimpleNamespace(parts=[]))], text="DOC-0001 needs review.")

        # Follow-up question with compact context resolves DOC-0001 without calling unrelated tools
        captured_contents = []

        def fake_model_turn(contents, config):
            captured_contents.append(contents)
            if len(captured_contents) == 1:
                return turn1_tool
            if len(captured_contents) == 2:
                return turn1_ans
            return SimpleNamespace(candidates=[SimpleNamespace(content=SimpleNamespace(parts=[]))], text="DOC-0001 was flagged for a total mismatch.")

        with patch("chat.load_results", return_value=fake_valid), patch(
            "analytics.load_results", return_value=fake_valid
        ), patch("chat._call_model_turn", side_effect=fake_model_turn), patch(
            "chat.get_output_version", return_value="v1"
        ):
            r1 = chat.ask_invoices("What still needs review?", workspace_id=self.ws)
            self.assertFalse(r1["used_context"])
            self.assertIn("DOC-0001", r1["answer"])

            history = [
                {"role": "user", "content": "What still needs review?"},
                {"role": "assistant", "content": r1["answer"], "tool_calls": r1["tool_calls"], "sources": r1["sources"]},
            ]
            r2 = chat.ask_invoices("Why was it flagged?", history=history, workspace_id=self.ws)
            self.assertTrue(r2["used_context"])
            self.assertIn("DOC-0001", r2["answer"])
            # Verify prior conversation context was sent to the model
            ctx_blob = str(captured_contents[-1][0])
            self.assertIn("DOC-0001", ctx_blob)

    def test_persistent_answer_cache_hit_miss_and_invalidation(self) -> None:
        fake_valid = [(None, Path("1.json"), ExtractionResult(document_id="DOC-0001", invoice=Invoice(vendor_name="Clicktech", total=500.0)))]
        ans_resp = SimpleNamespace(candidates=[SimpleNamespace(content=SimpleNamespace(parts=[]))], text="Total spend is INR 500.00.")

        calls = 0

        def fake_turn(contents, config):
            nonlocal calls
            calls += 1
            return ans_resp

        with patch("chat.load_results", return_value=fake_valid), patch(
            "analytics.load_results", return_value=fake_valid
        ), patch("chat._call_model_turn", side_effect=fake_turn), patch(
            "chat.get_output_version", return_value="v1"
        ):
            r1 = chat.ask_invoices("Total   spend?", workspace_id=self.ws)
            self.assertFalse(r1["cached"])
            self.assertEqual(calls, 1)

            # Clear in-memory cache so hit must come from persistent AnswerCacheRepo; whitespace normalized
            chat.invalidate_answer_cache()
            r2 = chat.ask_invoices("  total spend? ", workspace_id=self.ws)
            self.assertTrue(r2["cached"])
            self.assertEqual(calls, 1)

        # Data version change invalidates cached row
        with patch("chat.load_results", return_value=fake_valid), patch(
            "analytics.load_results", return_value=fake_valid
        ), patch("chat._call_model_turn", side_effect=fake_turn), patch(
            "chat.get_output_version", return_value="v2"
        ):
            chat.invalidate_answer_cache()
            r3 = chat.ask_invoices("Total spend?", workspace_id=self.ws)
            self.assertFalse(r3["cached"])
            self.assertEqual(calls, 2)


@unittest.skipUnless(os.environ.get("DATABASE_URL_TEST"), "Set DATABASE_URL_TEST to run Postgres RLS tests")
class TestConversationsPostgresRLS(unittest.TestCase):
    def setUp(self) -> None:
        from storage.postgres_backend import build_postgres_repos

        self.repos, self.pm = build_postgres_repos(os.environ["DATABASE_URL_TEST"])
        self.ws_a = "ws_conv_rls_aaaaaaaaaaaaaa"
        self.ws_b = "ws_conv_rls_bbbbbbbbbbbbbb"
        self.repos.workspaces.delete_workspace(self.ws_a)
        self.repos.workspaces.delete_workspace(self.ws_b)
        self.repos.workspaces.get_or_create(self.ws_a)
        self.repos.workspaces.get_or_create(self.ws_b)

    def tearDown(self) -> None:
        self.repos.workspaces.delete_workspace(self.ws_a)
        self.repos.workspaces.delete_workspace(self.ws_b)
        self.pm.close()

    def test_rls_isolates_conversations_and_answer_cache(self) -> None:
        conv_a, _ = self.repos.conversations.create_or_reuse_empty(self.ws_a, title="Secret A")
        self.repos.answer_cache.put(self.ws_a, "hash_a", "v1", {"answer": "Secret"})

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
                cur.execute("GRANT SELECT, DELETE ON TABLE conversations, answer_cache TO rls_tester")
            conn.commit()

        with self.pm.tenant_tx(self.ws_b) as conn:
            with conn.cursor() as cur:
                cur.execute("SET LOCAL ROLE rls_tester")
                cur.execute("SELECT id FROM conversations WHERE id = %s", (conv_a.id,))
                self.assertEqual(cur.fetchall(), [])
                cur.execute("SELECT key_hash FROM answer_cache")
                self.assertEqual(cur.fetchall(), [])


if __name__ == "__main__":
    unittest.main()
