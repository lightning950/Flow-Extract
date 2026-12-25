"""
Repository & BlobStore port interfaces for FlowExtract persistence.
Both 'files' (local dev) and 'postgres' (production) implement these protocols.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional, Protocol


@dataclass
class WorkspaceRecord:
    id: str
    created_at: str
    last_active_at: str


@dataclass
class InvoiceRecord:
    id: str
    workspace_id: str
    doc_seq: int
    document_id: str
    content_hash: str
    status: str  # queued | running | ready | failed
    extracted: Optional[dict[str, Any]]
    raw_text: str
    file_name: str
    mime: str
    created_at: str
    last_error: Optional[str] = None


@dataclass
class JobRecord:
    id: str
    workspace_id: str
    invoice_id: str
    status: str  # queued | running | done | failed
    attempts: int
    last_error: Optional[str]
    locked_at: Optional[str]
    created_at: str


@dataclass
class ConversationRecord:
    id: str
    workspace_id: str
    title: str
    title_source: str  # 'auto' | 'user'
    created_at: str
    updated_at: str
    deleted_at: Optional[str] = None
    message_count: int = 0
    preview: str = ""


class WorkspaceRepo(Protocol):
    def get_or_create(self, workspace_id: str) -> WorkspaceRecord: ...
    def get(self, workspace_id: str) -> Optional[WorkspaceRecord]: ...
    def touch_last_active(self, workspace_id: str, min_interval_seconds: int = 600) -> bool: ...
    def delete_workspace(self, workspace_id: str) -> bool: ...
    def delete_inactive_older_than(self, days: int = 7) -> int: ...


class InvoiceRepo(Protocol):
    def allocate_doc_seq(self, workspace_id: str) -> int: ...
    def find_by_content_hash(self, workspace_id: str, content_hash: str) -> Optional[InvoiceRecord]: ...
    def create_queued(
        self,
        workspace_id: str,
        invoice_id: str,
        doc_seq: int,
        content_hash: str,
        file_name: str,
        mime: str,
    ) -> InvoiceRecord: ...
    def save_extracted(
        self,
        workspace_id: str,
        invoice_id: str,
        extracted: dict[str, Any],
        raw_text: str = "",
        status: str = "ready",
        last_error: Optional[str] = None,
    ) -> Optional[InvoiceRecord]: ...
    def set_status(
        self,
        workspace_id: str,
        invoice_id: str,
        status: str,
        last_error: Optional[str] = None,
    ) -> None: ...
    def get(self, workspace_id: str, invoice_id: str) -> Optional[InvoiceRecord]: ...
    def list_all(self, workspace_id: str) -> list[InvoiceRecord]: ...
    def delete(self, workspace_id: str, invoice_id: str) -> bool: ...
    def count_and_bytes(self, workspace_id: str) -> tuple[int, int]: ...
    def data_version(self, workspace_id: str) -> str: ...


class ChunkRepo(Protocol):
    def replace_invoice_chunks(
        self,
        workspace_id: str,
        invoice_id: str,
        chunks: list[tuple[int, str, list[float]]],
        embed_model: str,
    ) -> int: ...
    def search(
        self,
        workspace_id: str,
        query_embedding: list[float],
        embed_model: str,
        k: int = 10,
    ) -> list[dict[str, Any]]: ...
    def delete_by_invoice(self, workspace_id: str, invoice_id: str) -> None: ...


class ConversationRepo(Protocol):
    def list_conversations(self, workspace_id: str) -> list[ConversationRecord]: ...
    def get(self, workspace_id: str, conversation_id: str) -> Optional[ConversationRecord]: ...
    def get_active(self, workspace_id: str) -> Optional[ConversationRecord]: ...
    def create_or_reuse_empty(self, workspace_id: str, title: str = "New chat") -> tuple[ConversationRecord, Optional[str]]: ...
    def rename(self, workspace_id: str, conversation_id: str, title: str, title_source: str = "user") -> Optional[ConversationRecord]: ...
    def soft_delete(self, workspace_id: str, conversation_id: str) -> bool: ...
    def restore(self, workspace_id: str, conversation_id: str) -> Optional[ConversationRecord]: ...
    def touch(self, workspace_id: str, conversation_id: str) -> None: ...
    def purge_deleted(self, older_than_seconds: int = 30) -> int: ...


class AnswerCacheRepo(Protocol):
    def get(self, workspace_id: str, key_hash: str, data_version: str) -> Optional[dict[str, Any]]: ...
    def put(self, workspace_id: str, key_hash: str, data_version: str, response: dict[str, Any], max_rows: int = 200) -> None: ...
    def invalidate_workspace(self, workspace_id: str) -> None: ...


class MemoryRepo(Protocol):
    def record_ask_event(
        self,
        workspace_id: str,
        conversation_id: Optional[str],
        intent_key: str,
        params: dict[str, Any],
        data_version: str,
    ) -> None: ...
    def list_ask_events(self, workspace_id: str, limit: int = 200) -> list[dict[str, Any]]: ...
    def record_visit_snapshot(
        self,
        workspace_id: str,
        data_version: str,
        invoice_count: int,
        needs_review_count: int,
        mismatch_count: int,
    ) -> dict[str, Any]: ...
    def get_latest_snapshot(self, workspace_id: str) -> Optional[dict[str, Any]]: ...
    def get_personalization_enabled(self, workspace_id: str) -> bool: ...
    def set_personalization_enabled(self, workspace_id: str, enabled: bool) -> bool: ...
    def clear_memory(self, workspace_id: str) -> None: ...
    def get_memory_summary(self, workspace_id: str) -> dict[str, Any]: ...


class ChatRepo(Protocol):
    def append_message(
        self, workspace_id: str, msg: dict[str, Any], conversation_id: Optional[str] = None
    ) -> dict[str, Any]: ...
    def list_messages(
        self, workspace_id: str, limit: int = 200, conversation_id: Optional[str] = None
    ) -> list[dict[str, Any]]: ...
    def list_recent_user_questions(self, workspace_id: str, limit: int = 50) -> list[str]: ...
    def clear(self, workspace_id: str, conversation_id: Optional[str] = None) -> None: ...


class AuditRepo(Protocol):
    def append_event(
        self,
        workspace_id: str,
        invoice_id: str,
        event_type: str,
        actor: str = "system",
        payload: Optional[dict[str, Any]] = None,
        ts: Optional[str] = None,
        event_id: Optional[str] = None,
    ) -> dict[str, Any]: ...
    def get_events(self, workspace_id: str, invoice_id: str) -> list[dict[str, Any]]: ...


class JobRepo(Protocol):
    def enqueue(self, workspace_id: str, invoice_id: str) -> JobRecord: ...
    def claim_next(self) -> Optional[JobRecord]: ...
    def mark_done(self, job_id: str, workspace_id: str) -> None: ...
    def mark_retry_or_failed(self, job_id: str, workspace_id: str, error: str, max_attempts: int = 3) -> JobRecord: ...
    def reset_stuck_running(self) -> int: ...
    def list_jobs(self, workspace_id: str) -> list[JobRecord]: ...
    def get(self, workspace_id: str, job_id: str) -> Optional[JobRecord]: ...
    def retry_failed(self, workspace_id: str, job_id: str) -> Optional[JobRecord]: ...


class UsageRepo(Protocol):
    def increment(self, day: str, scope: str, key: str, delta: int = 1) -> int: ...
    def get_count(self, day: str, scope: str, key: str) -> int: ...
    def global_db_bytes(self) -> int: ...


class BlobStore(Protocol):
    def put(self, workspace_id: str, invoice_id: str, data: bytes, file_name: str = "") -> None: ...
    def get(self, workspace_id: str, invoice_id: str) -> Optional[bytes]: ...
    def delete(self, workspace_id: str, invoice_id: str) -> None: ...


@dataclass
class RepoBundle:
    workspaces: WorkspaceRepo
    invoices: InvoiceRepo
    chunks: ChunkRepo
    conversations: ConversationRepo
    chat: ChatRepo
    answer_cache: AnswerCacheRepo
    memory: MemoryRepo
    audit: AuditRepo
    jobs: JobRepo
    usage: UsageRepo
    blobs: BlobStore
