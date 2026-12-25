"""
Postgres + pgvector implementation of FlowExtract storage ports ('postgres' backend).
Enforces tenant isolation at both application (workspace_id) and DB RLS (SET LOCAL app.workspace_id) layers.
"""

from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
from typing import Any, Optional
import uuid

from migrations.runner import apply_migrations
from storage.ports import (
    ConversationRecord,
    InvoiceRecord,
    JobRecord,
    RepoBundle,
    WorkspaceRecord,
)


def _format_vector(vec: list[float]) -> str:
    return "[" + ",".join(f"{float(x):.8f}" for x in vec) + "]"


class PostgresPoolManager:
    def __init__(self, dsn: str) -> None:
        import psycopg
        from psycopg_pool import ConnectionPool

        self.dsn = dsn
        self.pool = ConnectionPool(conninfo=dsn, min_size=1, max_size=8, open=True)
        with self.pool.connection() as conn:
            apply_migrations(conn)

    @contextmanager
    def tenant_tx(self, workspace_id: str):
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT set_config('app.workspace_id', %s, true)", (workspace_id,))
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise

    @contextmanager
    def worker_tx(self):
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT set_config('app.system_role', 'worker', true)")
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise

    def close(self) -> None:
        self.pool.close()


class PostgresWorkspaceRepo:
    def __init__(self, pm: PostgresPoolManager) -> None:
        self.pm = pm

    def get_or_create(self, workspace_id: str) -> WorkspaceRecord:
        with self.pm.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO workspaces (id) VALUES (%s)
                    ON CONFLICT (id) DO NOTHING
                    """,
                    (workspace_id,),
                )
                cur.execute(
                    "SELECT id, created_at::text, last_active_at::text FROM workspaces WHERE id = %s",
                    (workspace_id,),
                )
                row = cur.fetchone()
            conn.commit()
            return WorkspaceRecord(id=row[0], created_at=row[1], last_active_at=row[2])

    def get(self, workspace_id: str) -> Optional[WorkspaceRecord]:
        with self.pm.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT id, created_at::text, last_active_at::text FROM workspaces WHERE id = %s",
                    (workspace_id,),
                )
                row = cur.fetchone()
                if not row:
                    return None
                return WorkspaceRecord(id=row[0], created_at=row[1], last_active_at=row[2])

    def touch_last_active(self, workspace_id: str, min_interval_seconds: int = 600) -> bool:
        with self.pm.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE workspaces
                    SET last_active_at = NOW()
                    WHERE id = %s
                      AND last_active_at < NOW() - (%s || ' seconds')::interval
                    """,
                    (workspace_id, int(min_interval_seconds)),
                )
                updated = cur.rowcount > 0
            conn.commit()
            return updated

    def delete_workspace(self, workspace_id: str) -> bool:
        with self.pm.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM workspaces WHERE id = %s", (workspace_id,))
                deleted = cur.rowcount > 0
            conn.commit()
            return deleted

    def delete_inactive_older_than(self, days: int = 7) -> int:
        with self.pm.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM workspaces WHERE last_active_at < NOW() - (%s || ' days')::interval",
                    (int(days),),
                )
                cnt = cur.rowcount
            conn.commit()
            return cnt


class PostgresInvoiceRepo:
    def __init__(self, pm: PostgresPoolManager) -> None:
        self.pm = pm

    def allocate_doc_seq(self, workspace_id: str) -> int:
        with self.pm.tenant_tx(workspace_id) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO doc_counters (workspace_id, next_seq) VALUES (%s, 2)
                    ON CONFLICT (workspace_id) DO UPDATE
                    SET next_seq = doc_counters.next_seq + 1
                    RETURNING next_seq - 1
                    """,
                    (workspace_id,),
                )
                return int(cur.fetchone()[0])

    def _row_to_record(self, row: tuple[Any, ...]) -> InvoiceRecord:
        doc_seq = int(row[2])
        return InvoiceRecord(
            id=row[0],
            workspace_id=row[1],
            doc_seq=doc_seq,
            document_id=f"DOC-{doc_seq:04d}",
            content_hash=row[3],
            status=row[4],
            extracted=row[5],
            raw_text=row[6] or "",
            file_name=row[7],
            mime=row[8],
            last_error=row[9],
            created_at=str(row[10]),
        )

    def find_by_content_hash(self, workspace_id: str, content_hash: str) -> Optional[InvoiceRecord]:
        with self.pm.tenant_tx(workspace_id) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, workspace_id, doc_seq, content_hash, status, extracted,
                           raw_text, file_name, mime, last_error, created_at::text
                    FROM invoices
                    WHERE workspace_id = %s AND content_hash = %s
                    """,
                    (workspace_id, content_hash),
                )
                row = cur.fetchone()
                return self._row_to_record(row) if row else None

    def create_queued(
        self,
        workspace_id: str,
        invoice_id: str,
        doc_seq: int,
        content_hash: str,
        file_name: str,
        mime: str,
    ) -> InvoiceRecord:
        with self.pm.tenant_tx(workspace_id) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO invoices (id, workspace_id, doc_seq, content_hash, status, file_name, mime)
                    VALUES (%s, %s, %s, %s, 'queued', %s, %s)
                    RETURNING id, workspace_id, doc_seq, content_hash, status, extracted,
                              raw_text, file_name, mime, last_error, created_at::text
                    """,
                    (invoice_id, workspace_id, doc_seq, content_hash, file_name, mime),
                )
                return self._row_to_record(cur.fetchone())

    def save_extracted(
        self,
        workspace_id: str,
        invoice_id: str,
        extracted: dict[str, Any],
        raw_text: str = "",
        status: str = "ready",
        last_error: Optional[str] = None,
    ) -> Optional[InvoiceRecord]:
        with self.pm.tenant_tx(workspace_id) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE invoices
                    SET extracted = %s::jsonb, raw_text = %s, status = %s, last_error = %s
                    WHERE workspace_id = %s AND id = %s
                    RETURNING id, workspace_id, doc_seq, content_hash, status, extracted,
                              raw_text, file_name, mime, last_error, created_at::text
                    """,
                    (json.dumps(extracted), raw_text, status, last_error, workspace_id, invoice_id),
                )
                row = cur.fetchone()
                return self._row_to_record(row) if row else None

    def set_status(
        self,
        workspace_id: str,
        invoice_id: str,
        status: str,
        last_error: Optional[str] = None,
    ) -> None:
        with self.pm.tenant_tx(workspace_id) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE invoices SET status = %s, last_error = %s WHERE workspace_id = %s AND id = %s",
                    (status, last_error, workspace_id, invoice_id),
                )

    def get(self, workspace_id: str, invoice_id: str) -> Optional[InvoiceRecord]:
        with self.pm.tenant_tx(workspace_id) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, workspace_id, doc_seq, content_hash, status, extracted,
                           raw_text, file_name, mime, last_error, created_at::text
                    FROM invoices
                    WHERE workspace_id = %s AND id = %s
                    """,
                    (workspace_id, invoice_id),
                )
                row = cur.fetchone()
                return self._row_to_record(row) if row else None

    def list_all(self, workspace_id: str) -> list[InvoiceRecord]:
        with self.pm.tenant_tx(workspace_id) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, workspace_id, doc_seq, content_hash, status, extracted,
                           raw_text, file_name, mime, last_error, created_at::text
                    FROM invoices
                    WHERE workspace_id = %s
                    ORDER BY doc_seq ASC
                    """,
                    (workspace_id,),
                )
                return [self._row_to_record(r) for r in cur.fetchall()]

    def delete(self, workspace_id: str, invoice_id: str) -> bool:
        with self.pm.tenant_tx(workspace_id) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM invoices WHERE workspace_id = %s AND id = %s",
                    (workspace_id, invoice_id),
                )
                return cur.rowcount > 0

    def count_and_bytes(self, workspace_id: str) -> tuple[int, int]:
        with self.pm.tenant_tx(workspace_id) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) FROM invoices WHERE workspace_id = %s", (workspace_id,))
                cnt = int(cur.fetchone()[0])
                cur.execute(
                    "SELECT COALESCE(SUM(octet_length(bytes)), 0) FROM blobs WHERE workspace_id = %s",
                    (workspace_id,),
                )
                b = int(cur.fetchone()[0])
                return cnt, b

    def data_version(self, workspace_id: str) -> str:
        with self.pm.tenant_tx(workspace_id) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT COUNT(*), COALESCE(MAX(doc_seq), 0), COALESCE(MAX(created_at)::text, '')
                    FROM invoices WHERE workspace_id = %s
                    """,
                    (workspace_id,),
                )
                row = cur.fetchone()
                return hashlib.sha1(repr(row).encode("utf-8")).hexdigest()


class PostgresChunkRepo:
    def __init__(self, pm: PostgresPoolManager) -> None:
        self.pm = pm

    def replace_invoice_chunks(
        self,
        workspace_id: str,
        invoice_id: str,
        chunks: list[tuple[int, str, list[float]]],
        embed_model: str,
    ) -> int:
        with self.pm.tenant_tx(workspace_id) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM chunks WHERE workspace_id = %s AND invoice_id = %s",
                    (workspace_id, invoice_id),
                )
                for ord_idx, text, vec in chunks:
                    cur.execute(
                        """
                        INSERT INTO chunks (workspace_id, invoice_id, ord, text, embedding, embed_model)
                        VALUES (%s, %s, %s, %s, %s::vector, %s)
                        """,
                        (workspace_id, invoice_id, ord_idx, text, _format_vector(vec), embed_model),
                    )
            return len(chunks)

    def search(
        self,
        workspace_id: str,
        query_embedding: list[float],
        embed_model: str,
        k: int = 10,
    ) -> list[dict[str, Any]]:
        vec_lit = _format_vector(query_embedding)
        with self.pm.tenant_tx(workspace_id) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT invoice_id, ord, text, 1 - (embedding <=> %s::vector) AS score, embed_model
                    FROM chunks
                    WHERE workspace_id = %s AND embed_model = %s
                    ORDER BY embedding <=> %s::vector ASC
                    LIMIT %s
                    """,
                    (vec_lit, workspace_id, embed_model, vec_lit, int(k)),
                )
                return [
                    {
                        "invoice_id": r[0],
                        "ord": int(r[1]),
                        "text": r[2],
                        "score": round(float(r[3]), 4),
                        "embed_model": r[4],
                    }
                    for r in cur.fetchall()
                ]

    def delete_by_invoice(self, workspace_id: str, invoice_id: str) -> None:
        with self.pm.tenant_tx(workspace_id) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM chunks WHERE workspace_id = %s AND invoice_id = %s",
                    (workspace_id, invoice_id),
                )


MAX_CONVERSATIONS_PER_WORKSPACE = 30
MAX_MESSAGES_PER_CHAT = 200
MAX_CACHE_ROWS_PER_WORKSPACE = 200


class PostgresConversationRepo:
    def __init__(self, pm: PostgresPoolManager) -> None:
        self.pm = pm

    def _row_to_rec(self, r: tuple[Any, ...]) -> ConversationRecord:
        return ConversationRecord(
            id=r[0],
            workspace_id=r[1],
            title=r[2],
            title_source=r[3],
            created_at=str(r[4]),
            updated_at=str(r[5]),
            deleted_at=str(r[6]) if r[6] else None,
            message_count=int(r[7] or 0),
            preview=(str(r[8] or "").strip().replace("\n", " "))[:60],
        )

    def _select_sql(self, where_clause: str) -> str:
        return f"""
            SELECT
                c.id, c.workspace_id, c.title, c.title_source,
                c.created_at::text, c.updated_at::text, c.deleted_at::text,
                (SELECT COUNT(*) FROM chat_messages m WHERE m.workspace_id = c.workspace_id AND m.conversation_id = c.id) AS msg_count,
                (SELECT m.content FROM chat_messages m WHERE m.workspace_id = c.workspace_id AND m.conversation_id = c.id ORDER BY m.created_at DESC LIMIT 1) AS preview
            FROM conversations c
            {where_clause}
        """

    def list_conversations(self, workspace_id: str) -> list[ConversationRecord]:
        with self.pm.tenant_tx(workspace_id) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    self._select_sql("WHERE c.workspace_id = %s AND c.deleted_at IS NULL ORDER BY c.updated_at DESC"),
                    (workspace_id,),
                )
                return [self._row_to_rec(r) for r in cur.fetchall()]

    def get(self, workspace_id: str, conversation_id: str) -> Optional[ConversationRecord]:
        with self.pm.tenant_tx(workspace_id) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    self._select_sql("WHERE c.workspace_id = %s AND c.id = %s AND c.deleted_at IS NULL"),
                    (workspace_id, conversation_id),
                )
                row = cur.fetchone()
                return self._row_to_rec(row) if row else None

    def get_active(self, workspace_id: str) -> Optional[ConversationRecord]:
        with self.pm.tenant_tx(workspace_id) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    self._select_sql("WHERE c.workspace_id = %s AND c.deleted_at IS NULL ORDER BY c.updated_at DESC LIMIT 1"),
                    (workspace_id,),
                )
                row = cur.fetchone()
                return self._row_to_rec(row) if row else None

    def create_or_reuse_empty(self, workspace_id: str, title: str = "New chat") -> tuple[ConversationRecord, Optional[str]]:
        with self.pm.tenant_tx(workspace_id) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    self._select_sql("WHERE c.workspace_id = %s AND c.deleted_at IS NULL ORDER BY c.updated_at DESC"),
                    (workspace_id,),
                )
                active = [self._row_to_rec(r) for r in cur.fetchall()]
                if active and active[0].message_count == 0:
                    return active[0], None

                evicted_title: Optional[str] = None
                if len(active) >= MAX_CONVERSATIONS_PER_WORKSPACE:
                    oldest = active[-1]
                    evicted_title = oldest.title
                    cur.execute("DELETE FROM chat_messages WHERE workspace_id = %s AND conversation_id = %s", (workspace_id, oldest.id))
                    cur.execute("DELETE FROM conversations WHERE workspace_id = %s AND id = %s", (workspace_id, oldest.id))

                cid = f"conv_{uuid.uuid4().hex[:12]}"
                cur.execute(
                    """
                    INSERT INTO conversations (id, workspace_id, title, title_source)
                    VALUES (%s, %s, %s, 'auto')
                    RETURNING id, workspace_id, title, title_source, created_at::text, updated_at::text, deleted_at::text
                    """,
                    (cid, workspace_id, title),
                )
                r = cur.fetchone()
                return ConversationRecord(
                    id=r[0],
                    workspace_id=r[1],
                    title=r[2],
                    title_source=r[3],
                    created_at=r[4],
                    updated_at=r[5],
                    deleted_at=r[6],
                    message_count=0,
                    preview="",
                ), evicted_title

    def rename(self, workspace_id: str, conversation_id: str, title: str, title_source: str = "user") -> Optional[ConversationRecord]:
        clean = (title or "New chat").strip()[:120] or "New chat"
        with self.pm.tenant_tx(workspace_id) as conn:
            with conn.cursor() as cur:
                if title_source == "auto":
                    cur.execute(
                        "UPDATE conversations SET title = %s WHERE workspace_id = %s AND id = %s AND deleted_at IS NULL AND title_source = 'auto'",
                        (clean, workspace_id, conversation_id),
                    )
                else:
                    cur.execute(
                        "UPDATE conversations SET title = %s, title_source = 'user' WHERE workspace_id = %s AND id = %s AND deleted_at IS NULL",
                        (clean, workspace_id, conversation_id),
                    )
                cur.execute(
                    self._select_sql("WHERE c.workspace_id = %s AND c.id = %s AND c.deleted_at IS NULL"),
                    (workspace_id, conversation_id),
                )
                row = cur.fetchone()
                return self._row_to_rec(row) if row else None

    def soft_delete(self, workspace_id: str, conversation_id: str) -> bool:
        with self.pm.tenant_tx(workspace_id) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE conversations SET deleted_at = NOW() WHERE workspace_id = %s AND id = %s AND deleted_at IS NULL",
                    (workspace_id, conversation_id),
                )
                return cur.rowcount > 0

    def restore(self, workspace_id: str, conversation_id: str) -> Optional[ConversationRecord]:
        with self.pm.tenant_tx(workspace_id) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE conversations SET deleted_at = NULL, updated_at = NOW() WHERE workspace_id = %s AND id = %s",
                    (workspace_id, conversation_id),
                )
                cur.execute(
                    self._select_sql("WHERE c.workspace_id = %s AND c.id = %s AND c.deleted_at IS NULL"),
                    (workspace_id, conversation_id),
                )
                row = cur.fetchone()
                return self._row_to_rec(row) if row else None

    def touch(self, workspace_id: str, conversation_id: str) -> None:
        with self.pm.tenant_tx(workspace_id) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE conversations SET updated_at = NOW() WHERE workspace_id = %s AND id = %s",
                    (workspace_id, conversation_id),
                )

    def purge_deleted(self, older_than_seconds: int = 30) -> int:
        with self.pm.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM conversations WHERE deleted_at IS NOT NULL AND deleted_at < NOW() - (%s || ' seconds')::interval",
                    (int(older_than_seconds),),
                )
                cnt = cur.rowcount
            conn.commit()
            return cnt


class PostgresAnswerCacheRepo:
    def __init__(self, pm: PostgresPoolManager) -> None:
        self.pm = pm

    def get(self, workspace_id: str, key_hash: str, data_version: str) -> Optional[dict[str, Any]]:
        with self.pm.tenant_tx(workspace_id) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT response, data_version, (created_at > NOW() - INTERVAL '7 days') AS valid_ttl
                    FROM answer_cache
                    WHERE workspace_id = %s AND key_hash = %s
                    """,
                    (workspace_id, key_hash),
                )
                row = cur.fetchone()
                if not row:
                    return None
                resp, stored_ver, valid_ttl = row
                if stored_ver != data_version or not valid_ttl:
                    cur.execute(
                        "DELETE FROM answer_cache WHERE workspace_id = %s AND key_hash = %s",
                        (workspace_id, key_hash),
                    )
                    return None
                cur.execute(
                    """
                    UPDATE answer_cache
                    SET hits = hits + 1, last_hit_at = NOW()
                    WHERE workspace_id = %s AND key_hash = %s
                    """,
                    (workspace_id, key_hash),
                )
                return dict(resp) if isinstance(resp, dict) else resp

    def put(
        self,
        workspace_id: str,
        key_hash: str,
        data_version: str,
        response: dict[str, Any],
        max_rows: int = MAX_CACHE_ROWS_PER_WORKSPACE,
    ) -> None:
        with self.pm.tenant_tx(workspace_id) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO answer_cache (workspace_id, key_hash, data_version, response, hits, created_at, last_hit_at)
                    VALUES (%s, %s, %s, %s::jsonb, 1, NOW(), NOW())
                    ON CONFLICT (workspace_id, key_hash) DO UPDATE
                    SET data_version = EXCLUDED.data_version,
                        response = EXCLUDED.response,
                        hits = 1,
                        created_at = NOW(),
                        last_hit_at = NOW()
                    """,
                    (workspace_id, key_hash, data_version, json.dumps(response)),
                )
                cur.execute(
                    """
                    DELETE FROM answer_cache
                    WHERE workspace_id = %s
                      AND key_hash IN (
                        SELECT key_hash FROM answer_cache
                        WHERE workspace_id = %s
                        ORDER BY last_hit_at DESC
                        OFFSET %s
                      )
                    """,
                    (workspace_id, workspace_id, int(max_rows)),
                )

    def invalidate_workspace(self, workspace_id: str) -> None:
        with self.pm.tenant_tx(workspace_id) as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM answer_cache WHERE workspace_id = %s", (workspace_id,))


class PostgresChatRepo:
    def __init__(self, pm: PostgresPoolManager) -> None:
        self.pm = pm

    def append_message(
        self, workspace_id: str, msg: dict[str, Any], conversation_id: Optional[str] = None
    ) -> dict[str, Any]:
        mid = msg.get("id") or str(uuid.uuid4())
        cid = conversation_id or msg.get("conversation_id")
        if not cid:
            conv_repo = PostgresConversationRepo(self.pm)
            active = conv_repo.get_active(workspace_id)
            if active is None:
                active, _ = conv_repo.create_or_reuse_empty(workspace_id)
            cid = active.id
        with self.pm.tenant_tx(workspace_id) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO chat_messages (id, workspace_id, conversation_id, role, content, payload)
                    VALUES (%s, %s, %s, %s, %s, %s::jsonb)
                    RETURNING created_at::text
                    """,
                    (mid, workspace_id, cid, msg.get("role", "user"), msg.get("content", ""), json.dumps(msg.get("payload") or {})),
                )
                created_at = cur.fetchone()[0]
                cur.execute(
                    """
                    DELETE FROM chat_messages
                    WHERE workspace_id = %s AND conversation_id = %s
                      AND id IN (
                        SELECT id FROM chat_messages
                        WHERE workspace_id = %s AND conversation_id = %s
                        ORDER BY created_at DESC
                        OFFSET %s
                      )
                    """,
                    (workspace_id, cid, workspace_id, cid, MAX_MESSAGES_PER_CHAT),
                )
                cur.execute(
                    "UPDATE conversations SET updated_at = NOW() WHERE workspace_id = %s AND id = %s",
                    (workspace_id, cid),
                )
            return {
                "id": mid,
                "conversation_id": cid,
                "role": msg.get("role", "user"),
                "content": msg.get("content", ""),
                "payload": msg.get("payload") or {},
                "created_at": created_at,
            }

    def list_messages(
        self, workspace_id: str, limit: int = MAX_MESSAGES_PER_CHAT, conversation_id: Optional[str] = None
    ) -> list[dict[str, Any]]:
        cid = conversation_id
        if cid is None:
            active = PostgresConversationRepo(self.pm).get_active(workspace_id)
            if active is None:
                return []
            cid = active.id
        with self.pm.tenant_tx(workspace_id) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, conversation_id, role, content, payload, created_at::text
                    FROM chat_messages
                    WHERE workspace_id = %s AND conversation_id = %s
                    ORDER BY created_at ASC
                    LIMIT %s
                    """,
                    (workspace_id, cid, int(limit)),
                )
                return [
                    {"id": r[0], "conversation_id": r[1], "role": r[2], "content": r[3], "payload": r[4] or {}, "created_at": r[5]}
                    for r in cur.fetchall()
                ]

    def list_recent_user_questions(self, workspace_id: str, limit: int = 50) -> list[str]:
        with self.pm.tenant_tx(workspace_id) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT content FROM (
                        SELECT content, created_at FROM chat_messages
                        WHERE workspace_id = %s AND role = 'user' AND content <> ''
                        ORDER BY created_at DESC
                        LIMIT %s
                    ) sub ORDER BY created_at ASC
                    """,
                    (workspace_id, int(limit)),
                )
                return [str(r[0]).strip() for r in cur.fetchall() if str(r[0]).strip()]

    def clear(self, workspace_id: str, conversation_id: Optional[str] = None) -> None:
        with self.pm.tenant_tx(workspace_id) as conn:
            with conn.cursor() as cur:
                if conversation_id is not None:
                    cur.execute(
                        "DELETE FROM chat_messages WHERE workspace_id = %s AND conversation_id = %s",
                        (workspace_id, conversation_id),
                    )
                else:
                    cur.execute("DELETE FROM chat_messages WHERE workspace_id = %s", (workspace_id,))


class PostgresAuditRepo:
    def __init__(self, pm: PostgresPoolManager) -> None:
        self.pm = pm

    def append_event(
        self,
        workspace_id: str,
        invoice_id: str,
        event_type: str,
        actor: str = "system",
        payload: Optional[dict[str, Any]] = None,
        ts: Optional[str] = None,
        event_id: Optional[str] = None,
    ) -> dict[str, Any]:
        eid = event_id or str(uuid.uuid4())
        with self.pm.tenant_tx(workspace_id) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO audit_events (id, workspace_id, invoice_id, type, ts, actor, payload)
                    VALUES (%s, %s, %s, %s, COALESCE(%s::timestamptz, NOW()), %s, %s::jsonb)
                    RETURNING ts::text
                    """,
                    (eid, workspace_id, invoice_id, event_type, ts, actor, json.dumps(payload or {})),
                )
                actual_ts = cur.fetchone()[0]
            return {
                "id": eid,
                "invoice_id": invoice_id,
                "type": event_type,
                "ts": actual_ts,
                "actor": actor,
                "payload": payload or {},
            }

    def get_events(self, workspace_id: str, invoice_id: str) -> list[dict[str, Any]]:
        with self.pm.tenant_tx(workspace_id) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, invoice_id, type, ts::text, actor, payload
                    FROM audit_events
                    WHERE workspace_id = %s AND invoice_id = %s
                    ORDER BY ts ASC
                    """,
                    (workspace_id, invoice_id),
                )
                return [
                    {"id": r[0], "invoice_id": r[1], "type": r[2], "ts": r[3], "actor": r[4], "payload": r[5] or {}}
                    for r in cur.fetchall()
                ]


class PostgresJobRepo:
    def __init__(self, pm: PostgresPoolManager) -> None:
        self.pm = pm

    def _row(self, r: tuple[Any, ...]) -> JobRecord:
        return JobRecord(
            id=r[0],
            workspace_id=r[1],
            invoice_id=r[2],
            status=r[3],
            attempts=int(r[4]),
            last_error=r[5],
            locked_at=str(r[6]) if r[6] else None,
            created_at=str(r[7]),
        )

    def enqueue(self, workspace_id: str, invoice_id: str) -> JobRecord:
        jid = str(uuid.uuid4())
        with self.pm.tenant_tx(workspace_id) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO jobs (id, workspace_id, invoice_id, status)
                    VALUES (%s, %s, %s, 'queued')
                    RETURNING id, workspace_id, invoice_id, status, attempts, last_error, locked_at, created_at
                    """,
                    (jid, workspace_id, invoice_id),
                )
                return self._row(cur.fetchone())

    def claim_next(self) -> Optional[JobRecord]:
        with self.pm.worker_tx() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    WITH next_job AS (
                        SELECT id FROM jobs
                        WHERE status = 'queued'
                        ORDER BY created_at ASC
                        FOR UPDATE SKIP LOCKED
                        LIMIT 1
                    )
                    UPDATE jobs
                    SET status = 'running', locked_at = NOW()
                    FROM next_job
                    WHERE jobs.id = next_job.id
                    RETURNING jobs.id, jobs.workspace_id, jobs.invoice_id, jobs.status,
                              jobs.attempts, jobs.last_error, jobs.locked_at, jobs.created_at
                    """
                )
                row = cur.fetchone()
                return self._row(row) if row else None

    def mark_done(self, job_id: str, workspace_id: str) -> None:
        with self.pm.tenant_tx(workspace_id) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE jobs SET status = 'done', locked_at = NULL WHERE id = %s AND workspace_id = %s",
                    (job_id, workspace_id),
                )

    def mark_retry_or_failed(self, job_id: str, workspace_id: str, error: str, max_attempts: int = 3) -> JobRecord:
        with self.pm.tenant_tx(workspace_id) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE jobs
                    SET attempts = attempts + 1,
                        last_error = %s,
                        locked_at = NULL,
                        status = CASE WHEN attempts + 1 >= %s THEN 'failed' ELSE 'queued' END
                    WHERE id = %s AND workspace_id = %s
                    RETURNING id, workspace_id, invoice_id, status, attempts, last_error, locked_at, created_at
                    """,
                    (error, int(max_attempts), job_id, workspace_id),
                )
                return self._row(cur.fetchone())

    def reset_stuck_running(self) -> int:
        with self.pm.worker_tx() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE jobs SET status = 'queued', locked_at = NULL WHERE status = 'running'")
                return cur.rowcount

    def list_jobs(self, workspace_id: str) -> list[JobRecord]:
        with self.pm.tenant_tx(workspace_id) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, workspace_id, invoice_id, status, attempts, last_error, locked_at, created_at
                    FROM jobs WHERE workspace_id = %s ORDER BY created_at ASC
                    """,
                    (workspace_id,),
                )
                return [self._row(r) for r in cur.fetchall()]

    def get(self, workspace_id: str, job_id: str) -> Optional[JobRecord]:
        with self.pm.tenant_tx(workspace_id) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, workspace_id, invoice_id, status, attempts, last_error, locked_at, created_at
                    FROM jobs WHERE workspace_id = %s AND id = %s
                    """,
                    (workspace_id, job_id),
                )
                row = cur.fetchone()
                return self._row(row) if row else None

    def retry_failed(self, workspace_id: str, job_id: str) -> Optional[JobRecord]:
        with self.pm.tenant_tx(workspace_id) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE jobs
                    SET status = 'queued', attempts = 0, last_error = NULL
                    WHERE workspace_id = %s AND id = %s AND status = 'failed'
                    RETURNING id, workspace_id, invoice_id, status, attempts, last_error, locked_at, created_at
                    """,
                    (workspace_id, job_id),
                )
                row = cur.fetchone()
                return self._row(row) if row else None


class PostgresUsageRepo:
    def __init__(self, pm: PostgresPoolManager) -> None:
        self.pm = pm

    def increment(self, day: str, scope: str, key: str, delta: int = 1) -> int:
        with self.pm.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO usage_counters (day, scope, key, count)
                    VALUES (%s::date, %s, %s, %s)
                    ON CONFLICT (day, scope, key) DO UPDATE
                    SET count = usage_counters.count + EXCLUDED.count
                    RETURNING count
                    """,
                    (day, scope, key, int(delta)),
                )
                val = int(cur.fetchone()[0])
            conn.commit()
            return val

    def get_count(self, day: str, scope: str, key: str) -> int:
        with self.pm.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT count FROM usage_counters WHERE day = %s::date AND scope = %s AND key = %s",
                    (day, scope, key),
                )
                row = cur.fetchone()
                return int(row[0]) if row else 0

    def global_db_bytes(self) -> int:
        with self.pm.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT pg_database_size(current_database())")
                return int(cur.fetchone()[0])


class PostgresBlobStore:
    def __init__(self, pm: PostgresPoolManager) -> None:
        self.pm = pm

    def put(self, workspace_id: str, invoice_id: str, data: bytes, file_name: str = "") -> None:
        with self.pm.tenant_tx(workspace_id) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO blobs (workspace_id, invoice_id, bytes)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (workspace_id, invoice_id) DO UPDATE SET bytes = EXCLUDED.bytes
                    """,
                    (workspace_id, invoice_id, data),
                )

    def get(self, workspace_id: str, invoice_id: str) -> Optional[bytes]:
        with self.pm.tenant_tx(workspace_id) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT bytes FROM blobs WHERE workspace_id = %s AND invoice_id = %s",
                    (workspace_id, invoice_id),
                )
                row = cur.fetchone()
                return bytes(row[0]) if row else None

    def delete(self, workspace_id: str, invoice_id: str) -> None:
        with self.pm.tenant_tx(workspace_id) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM blobs WHERE workspace_id = %s AND invoice_id = %s",
                    (workspace_id, invoice_id),
                )


class PostgresMemoryRepo:
    def __init__(self, pm: PostgresPoolManager) -> None:
        self.pm = pm

    def record_ask_event(
        self,
        workspace_id: str,
        conversation_id: Optional[str],
        intent_key: str,
        params: dict[str, Any],
        data_version: str,
    ) -> None:
        if not self.get_personalization_enabled(workspace_id):
            return
        norm_params = params or {}
        with self.pm.tenant_tx(workspace_id) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id FROM ask_events
                    WHERE workspace_id = %s
                      AND conversation_id IS NOT DISTINCT FROM %s
                      AND intent_key = %s
                      AND params = %s::jsonb
                      AND data_version = %s
                    LIMIT 1
                    """,
                    (workspace_id, conversation_id, intent_key, json.dumps(norm_params), data_version),
                )
                row = cur.fetchone()
                if row:
                    cur.execute(
                        "UPDATE ask_events SET asked_at = NOW() WHERE workspace_id = %s AND id = %s",
                        (workspace_id, row[0]),
                    )
                else:
                    cur.execute(
                        """
                        INSERT INTO ask_events (id, workspace_id, conversation_id, intent_key, params, data_version)
                        VALUES (%s, %s, %s, %s, %s::jsonb, %s)
                        """,
                        (str(uuid.uuid4()), workspace_id, conversation_id, intent_key, json.dumps(norm_params), data_version),
                    )

    def list_ask_events(self, workspace_id: str, limit: int = 200) -> list[dict[str, Any]]:
        with self.pm.tenant_tx(workspace_id) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, conversation_id, intent_key, params, data_version, asked_at::text
                    FROM ask_events
                    WHERE workspace_id = %s
                    ORDER BY asked_at DESC
                    LIMIT %s
                    """,
                    (workspace_id, int(limit)),
                )
                return [
                    {
                        "id": r[0],
                        "conversation_id": r[1],
                        "intent_key": r[2],
                        "params": r[3] or {},
                        "data_version": r[4],
                        "asked_at": r[5],
                    }
                    for r in cur.fetchall()
                ]

    def record_visit_snapshot(
        self,
        workspace_id: str,
        data_version: str,
        invoice_count: int,
        needs_review_count: int,
        mismatch_count: int,
    ) -> dict[str, Any]:
        if not self.get_personalization_enabled(workspace_id):
            return {}
        sid = str(uuid.uuid4())
        with self.pm.tenant_tx(workspace_id) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO visit_snapshots (id, workspace_id, data_version, invoice_count, needs_review_count, mismatch_count)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    RETURNING taken_at::text
                    """,
                    (sid, workspace_id, data_version, int(invoice_count), int(needs_review_count), int(mismatch_count)),
                )
                taken_at = cur.fetchone()[0]
            return {
                "id": sid,
                "taken_at": taken_at,
                "data_version": data_version,
                "invoice_count": int(invoice_count),
                "needs_review_count": int(needs_review_count),
                "mismatch_count": int(mismatch_count),
            }

    def get_latest_snapshot(self, workspace_id: str) -> Optional[dict[str, Any]]:
        with self.pm.tenant_tx(workspace_id) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, taken_at::text, data_version, invoice_count, needs_review_count, mismatch_count
                    FROM visit_snapshots
                    WHERE workspace_id = %s
                    ORDER BY taken_at DESC
                    LIMIT 1
                    """,
                    (workspace_id,),
                )
                r = cur.fetchone()
                if not r:
                    return None
                return {
                    "id": r[0],
                    "taken_at": r[1],
                    "data_version": r[2],
                    "invoice_count": int(r[3]),
                    "needs_review_count": int(r[4]),
                    "mismatch_count": int(r[5]),
                }

    def get_personalization_enabled(self, workspace_id: str) -> bool:
        with self.pm.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT personalization_enabled FROM workspaces WHERE id = %s",
                    (workspace_id,),
                )
                row = cur.fetchone()
                return bool(row[0]) if row else True

    def set_personalization_enabled(self, workspace_id: str, enabled: bool) -> bool:
        with self.pm.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE workspaces SET personalization_enabled = %s WHERE id = %s",
                    (bool(enabled), workspace_id),
                )
            conn.commit()
            return bool(enabled)

    def clear_memory(self, workspace_id: str) -> None:
        with self.pm.tenant_tx(workspace_id) as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM ask_events WHERE workspace_id = %s", (workspace_id,))
                cur.execute("DELETE FROM visit_snapshots WHERE workspace_id = %s", (workspace_id,))

    def get_memory_summary(self, workspace_id: str) -> dict[str, Any]:
        from storage.files_backend import _summarize_usage_memory

        events = self.list_ask_events(workspace_id, limit=500)
        latest = self.get_latest_snapshot(workspace_id)
        snaps = [latest] if latest else []
        enabled = self.get_personalization_enabled(workspace_id)
        return _summarize_usage_memory(events, snaps, enabled)


def build_postgres_repos(dsn: str) -> tuple[RepoBundle, PostgresPoolManager]:
    pm = PostgresPoolManager(dsn)
    bundle = RepoBundle(
        workspaces=PostgresWorkspaceRepo(pm),
        invoices=PostgresInvoiceRepo(pm),
        chunks=PostgresChunkRepo(pm),
        conversations=PostgresConversationRepo(pm),
        chat=PostgresChatRepo(pm),
        answer_cache=PostgresAnswerCacheRepo(pm),
        memory=PostgresMemoryRepo(pm),
        audit=PostgresAuditRepo(pm),
        jobs=PostgresJobRepo(pm),
        usage=PostgresUsageRepo(pm),
        blobs=PostgresBlobStore(pm),
    )
    return bundle, pm
