"""
Local filesystem implementation of FlowExtract storage ports ('files' backend).
Preserves exact existing directory layout for 'default' workspace and isolates
named workspaces under .workspaces/<workspace_id>/ for contract tests & local multi-tenancy.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import threading
import uuid
from typing import Any, Optional

from storage.ports import (
    AuditRepo,
    BlobStore,
    ChatRepo,
    ChunkRepo,
    ConversationRecord,
    InvoiceRecord,
    InvoiceRepo,
    JobRecord,
    JobRepo,
    RepoBundle,
    UsageRepo,
    WorkspaceRecord,
    WorkspaceRepo,
)

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_WORKSPACE_ID = "default"
_LOCK = threading.RLock()


def _ws_dirs(workspace_id: str) -> dict[str, Path]:
    if workspace_id == DEFAULT_WORKSPACE_ID:
        return {
            "base": ROOT_DIR,
            "samples": Path(os.environ.get("FLOWEXTRACT_SAMPLES_DIR", str(ROOT_DIR / "samples"))),
            "output": Path(os.environ.get("FLOWEXTRACT_OUTPUT_DIR", str(ROOT_DIR / "output"))),
            "audit": Path(os.environ.get("INVOICE_AUDIT_DIR", str(ROOT_DIR / "audit"))),
            "meta": ROOT_DIR / ".local_state",
        }
    base = ROOT_DIR / ".workspaces" / workspace_id
    return {
        "base": base,
        "samples": base / "samples",
        "output": base / "output",
        "audit": base / "audit",
        "meta": base / ".meta",
    }


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _cosine_sim(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return -1.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0 or nb == 0:
        return -1.0
    return dot / (na * nb)


class FilesWorkspaceRepo:
    def _meta_file(self, workspace_id: str) -> Path:
        return _ws_dirs(workspace_id)["meta"] / "workspace.json"

    def get_or_create(self, workspace_id: str) -> WorkspaceRecord:
        with _LOCK:
            mf = self._meta_file(workspace_id)
            if mf.exists():
                d = json.loads(mf.read_text(encoding="utf-8"))
                return WorkspaceRecord(**d)
            mf.parent.mkdir(parents=True, exist_ok=True)
            now = _now_iso()
            rec = WorkspaceRecord(id=workspace_id, created_at=now, last_active_at=now)
            mf.write_text(json.dumps(rec.__dict__), encoding="utf-8")
            return rec

    def get(self, workspace_id: str) -> Optional[WorkspaceRecord]:
        with _LOCK:
            mf = self._meta_file(workspace_id)
            if not mf.exists():
                return None
            return WorkspaceRecord(**json.loads(mf.read_text(encoding="utf-8")))

    def touch_last_active(self, workspace_id: str, min_interval_seconds: int = 600) -> bool:
        with _LOCK:
            rec = self.get_or_create(workspace_id)
            last_dt = datetime.fromisoformat(rec.last_active_at)
            now_dt = datetime.now(timezone.utc)
            if (now_dt - last_dt).total_seconds() < min_interval_seconds:
                return False
            rec.last_active_at = now_dt.isoformat()
            self._meta_file(workspace_id).write_text(json.dumps(rec.__dict__), encoding="utf-8")
            return True

    def delete_workspace(self, workspace_id: str) -> bool:
        with _LOCK:
            if workspace_id == DEFAULT_WORKSPACE_ID:
                return False
            base = _ws_dirs(workspace_id)["base"]
            if base.exists():
                shutil.rmtree(base, ignore_errors=True)
                return True
            return False

    def delete_inactive_older_than(self, days: int = 7) -> int:
        with _LOCK:
            ws_root = ROOT_DIR / ".workspaces"
            if not ws_root.exists():
                return 0
            cutoff = datetime.now(timezone.utc) - timedelta(days=days)
            deleted = 0
            for d in list(ws_root.iterdir()):
                if not d.is_dir():
                    continue
                mf = d / ".meta" / "workspace.json"
                if not mf.exists():
                    continue
                try:
                    data = json.loads(mf.read_text(encoding="utf-8"))
                    if datetime.fromisoformat(data["last_active_at"]) < cutoff:
                        shutil.rmtree(d, ignore_errors=True)
                        deleted += 1
                except Exception:
                    continue
            return deleted


class FilesInvoiceRepo:
    def allocate_doc_seq(self, workspace_id: str) -> int:
        with _LOCK:
            out_dir = _ws_dirs(workspace_id)["output"]
            out_dir.mkdir(parents=True, exist_ok=True)
            seq_file = out_dir / ".doc_seq"
            max_seq = 0
            if seq_file.exists():
                try:
                    max_seq = int(seq_file.read_text(encoding="utf-8").strip() or "0")
                except Exception:
                    max_seq = 0
            max_disk = 0
            for p in out_dir.glob("*.json"):
                try:
                    did = str(json.loads(p.read_text(encoding="utf-8")).get("document_id") or "")
                    if did.startswith("DOC-") and did[4:].isdigit():
                        max_disk = max(max_disk, int(did[4:]))
                except Exception:
                    continue
            nxt = max(max_seq, max_disk) + 1
            seq_file.write_text(str(nxt), encoding="utf-8")
            return nxt

    def _meta_index_path(self, workspace_id: str) -> Path:
        return _ws_dirs(workspace_id)["meta"] / "invoices_meta.json"

    def _load_meta(self, workspace_id: str) -> dict[str, dict[str, Any]]:
        p = self._meta_index_path(workspace_id)
        if not p.exists():
            return {}
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _save_meta(self, workspace_id: str, meta: dict[str, dict[str, Any]]) -> None:
        p = self._meta_index_path(workspace_id)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(meta, indent=2), encoding="utf-8")

    def find_by_content_hash(self, workspace_id: str, content_hash: str) -> Optional[InvoiceRecord]:
        with _LOCK:
            for rec in self.list_all(workspace_id):
                if rec.content_hash == content_hash:
                    return rec
            return None

    def create_queued(
        self,
        workspace_id: str,
        invoice_id: str,
        doc_seq: int,
        content_hash: str,
        file_name: str,
        mime: str,
    ) -> InvoiceRecord:
        with _LOCK:
            meta = self._load_meta(workspace_id)
            now = _now_iso()
            doc_id = f"DOC-{doc_seq:04d}"
            entry = {
                "id": invoice_id,
                "workspace_id": workspace_id,
                "doc_seq": doc_seq,
                "document_id": doc_id,
                "content_hash": content_hash,
                "status": "queued",
                "file_name": file_name,
                "mime": mime,
                "created_at": now,
                "last_error": None,
            }
            meta[invoice_id] = entry
            self._save_meta(workspace_id, meta)
            return InvoiceRecord(extracted=None, raw_text="", **entry)

    def save_extracted(
        self,
        workspace_id: str,
        invoice_id: str,
        extracted: dict[str, Any],
        raw_text: str = "",
        status: str = "ready",
        last_error: Optional[str] = None,
    ) -> Optional[InvoiceRecord]:
        with _LOCK:
            dirs = _ws_dirs(workspace_id)
            dirs["output"].mkdir(parents=True, exist_ok=True)
            jp = dirs["output"] / f"{invoice_id}.json"
            jp.write_text(json.dumps(extracted, indent=2), encoding="utf-8")
            if raw_text:
                (dirs["output"] / f"{invoice_id}.txt").write_text(raw_text, encoding="utf-8")
            meta = self._load_meta(workspace_id)
            if invoice_id in meta:
                meta[invoice_id]["status"] = status
                meta[invoice_id]["last_error"] = last_error
                self._save_meta(workspace_id, meta)
            return self.get(workspace_id, invoice_id)

    def set_status(
        self,
        workspace_id: str,
        invoice_id: str,
        status: str,
        last_error: Optional[str] = None,
    ) -> None:
        with _LOCK:
            meta = self._load_meta(workspace_id)
            if invoice_id in meta:
                meta[invoice_id]["status"] = status
                meta[invoice_id]["last_error"] = last_error
                self._save_meta(workspace_id, meta)

    def get(self, workspace_id: str, invoice_id: str) -> Optional[InvoiceRecord]:
        with _LOCK:
            dirs = _ws_dirs(workspace_id)
            meta = self._load_meta(workspace_id)
            jp = dirs["output"] / f"{invoice_id}.json"
            tp = dirs["output"] / f"{invoice_id}.txt"
            extracted = json.loads(jp.read_text(encoding="utf-8")) if jp.exists() else None
            raw_text = tp.read_text(encoding="utf-8") if tp.exists() else ""
            m = meta.get(invoice_id)
            if not m and extracted is None:
                return None
            if m:
                return InvoiceRecord(
                    id=invoice_id,
                    workspace_id=workspace_id,
                    doc_seq=m["doc_seq"],
                    document_id=m["document_id"],
                    content_hash=m["content_hash"],
                    status=m["status"],
                    extracted=extracted,
                    raw_text=raw_text,
                    file_name=m["file_name"],
                    mime=m["mime"],
                    created_at=m["created_at"],
                    last_error=m.get("last_error"),
                )
            did = str((extracted or {}).get("document_id") or f"DOC-{invoice_id}")
            seq = int(did[4:]) if did.startswith("DOC-") and did[4:].isdigit() else 0
            return InvoiceRecord(
                id=invoice_id,
                workspace_id=workspace_id,
                doc_seq=seq,
                document_id=did,
                content_hash="",
                status="ready",
                extracted=extracted,
                raw_text=raw_text,
                file_name=f"{invoice_id}.pdf",
                mime="application/pdf",
                created_at=(extracted or {}).get("imported_at") or _now_iso(),
            )

    def list_all(self, workspace_id: str) -> list[InvoiceRecord]:
        with _LOCK:
            dirs = _ws_dirs(workspace_id)
            meta = self._load_meta(workspace_id)
            ids: set[str] = set(meta.keys())
            if dirs["output"].exists():
                for p in dirs["output"].glob("*.json"):
                    ids.add(p.stem)
            out: list[InvoiceRecord] = []
            for iid in sorted(ids):
                rec = self.get(workspace_id, iid)
                if rec is not None:
                    out.append(rec)
            return out

    def delete(self, workspace_id: str, invoice_id: str) -> bool:
        with _LOCK:
            dirs = _ws_dirs(workspace_id)
            meta = self._load_meta(workspace_id)
            existed = invoice_id in meta
            meta.pop(invoice_id, None)
            self._save_meta(workspace_id, meta)
            for ext in (".json", ".txt"):
                p = dirs["output"] / f"{invoice_id}{ext}"
                if p.exists():
                    p.unlink(missing_ok=True)
                    existed = True
            return existed

    def count_and_bytes(self, workspace_id: str) -> tuple[int, int]:
        with _LOCK:
            recs = self.list_all(workspace_id)
            dirs = _ws_dirs(workspace_id)
            total_bytes = 0
            for d in (dirs["samples"], dirs["output"]):
                if d.exists():
                    for p in d.iterdir():
                        if p.is_file():
                            total_bytes += p.stat().st_size
            return len(recs), total_bytes

    def data_version(self, workspace_id: str) -> str:
        with _LOCK:
            dirs = _ws_dirs(workspace_id)
            snap = []
            if dirs["output"].exists():
                for p in sorted(dirs["output"].glob("*.json")):
                    snap.append((p.name, p.stat().st_mtime_ns))
            meta_p = self._meta_index_path(workspace_id)
            if meta_p.exists():
                snap.append((meta_p.name, meta_p.stat().st_mtime_ns))
            return hashlib.sha1(repr(snap).encode("utf-8")).hexdigest()


class FilesChunkRepo:
    def _path(self, workspace_id: str) -> Path:
        return _ws_dirs(workspace_id)["meta"] / "chunks.json"

    def _load(self, workspace_id: str) -> list[dict[str, Any]]:
        p = self._path(workspace_id)
        if not p.exists():
            return []
        return json.loads(p.read_text(encoding="utf-8"))

    def _save(self, workspace_id: str, items: list[dict[str, Any]]) -> None:
        p = self._path(workspace_id)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(items), encoding="utf-8")

    def replace_invoice_chunks(
        self,
        workspace_id: str,
        invoice_id: str,
        chunks: list[tuple[int, str, list[float]]],
        embed_model: str,
    ) -> int:
        with _LOCK:
            items = [c for c in self._load(workspace_id) if c["invoice_id"] != invoice_id]
            for ord_idx, text, vec in chunks:
                items.append({
                    "workspace_id": workspace_id,
                    "invoice_id": invoice_id,
                    "ord": ord_idx,
                    "text": text,
                    "embedding": vec,
                    "embed_model": embed_model,
                })
            self._save(workspace_id, items)
            return len(chunks)

    def search(
        self,
        workspace_id: str,
        query_embedding: list[float],
        embed_model: str,
        k: int = 10,
    ) -> list[dict[str, Any]]:
        with _LOCK:
            items = [
                c
                for c in self._load(workspace_id)
                if c.get("embed_model") == embed_model
            ]
            scored = []
            for c in items:
                sim = _cosine_sim(query_embedding, c["embedding"])
                scored.append((sim, c))
            scored.sort(key=lambda x: -x[0])
            return [
                {
                    "invoice_id": c["invoice_id"],
                    "ord": c["ord"],
                    "text": c["text"],
                    "score": round(sim, 4),
                    "embed_model": c["embed_model"],
                }
                for sim, c in scored[:k]
            ]

    def delete_by_invoice(self, workspace_id: str, invoice_id: str) -> None:
        with _LOCK:
            items = [c for c in self._load(workspace_id) if c["invoice_id"] != invoice_id]
            self._save(workspace_id, items)


MAX_CONVERSATIONS_PER_WORKSPACE = 30
MAX_MESSAGES_PER_CHAT = 200
MAX_CACHE_ROWS_PER_WORKSPACE = 200
CACHE_TTL_DAYS = 7


class FilesConversationRepo:
    def _path(self, workspace_id: str) -> Path:
        return _ws_dirs(workspace_id)["meta"] / "conversations.json"

    def _msg_path(self, workspace_id: str) -> Path:
        return _ws_dirs(workspace_id)["meta"] / "chat_history.jsonl"

    def _load_convs(self, workspace_id: str) -> dict[str, dict[str, Any]]:
        p = self._path(workspace_id)
        if not p.exists():
            return {}
        return json.loads(p.read_text(encoding="utf-8"))

    def _save_convs(self, workspace_id: str, data: dict[str, dict[str, Any]]) -> None:
        p = self._path(workspace_id)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def _load_msgs(self, workspace_id: str) -> list[dict[str, Any]]:
        mp = self._msg_path(workspace_id)
        if not mp.exists():
            return []
        return [json.loads(ln) for ln in mp.read_text(encoding="utf-8").splitlines() if ln.strip()]

    def _migrate_legacy_if_needed(self, workspace_id: str, convs: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
        msgs = self._load_msgs(workspace_id)
        legacy = [m for m in msgs if not m.get("conversation_id")]
        if legacy:
            cid = f"conv_earlier_{hashlib.md5(workspace_id.encode('utf-8')).hexdigest()[:12]}"
            if cid not in convs:
                convs[cid] = {
                    "id": cid,
                    "workspace_id": workspace_id,
                    "title": "Earlier chat",
                    "title_source": "auto",
                    "created_at": legacy[0].get("created_at") or _now_iso(),
                    "updated_at": legacy[-1].get("created_at") or _now_iso(),
                    "deleted_at": None,
                }
                self._save_convs(workspace_id, convs)
            changed = False
            for m in msgs:
                if not m.get("conversation_id"):
                    m["conversation_id"] = cid
                    changed = True
            if changed:
                mp = self._msg_path(workspace_id)
                mp.write_text("\n".join(json.dumps(m, ensure_ascii=False) for m in msgs) + "\n", encoding="utf-8")
        return convs

    def _to_record(self, raw: dict[str, Any], msgs: list[dict[str, Any]]) -> ConversationRecord:
        cid = raw["id"]
        c_msgs = [m for m in msgs if m.get("conversation_id") == cid]
        preview = ""
        for m in reversed(c_msgs):
            txt = (m.get("content") or "").strip().replace("\n", " ")
            if txt:
                preview = txt[:60]
                break
        return ConversationRecord(
            id=cid,
            workspace_id=raw["workspace_id"],
            title=raw.get("title", "New chat"),
            title_source=raw.get("title_source", "auto"),
            created_at=raw["created_at"],
            updated_at=raw["updated_at"],
            deleted_at=raw.get("deleted_at"),
            message_count=len(c_msgs),
            preview=preview,
        )

    def list_conversations(self, workspace_id: str) -> list[ConversationRecord]:
        with _LOCK:
            convs = self._migrate_legacy_if_needed(workspace_id, self._load_convs(workspace_id))
            msgs = self._load_msgs(workspace_id)
            active = [self._to_record(c, msgs) for c in convs.values() if not c.get("deleted_at")]
            active.sort(key=lambda r: r.updated_at, reverse=True)
            return active

    def get(self, workspace_id: str, conversation_id: str) -> Optional[ConversationRecord]:
        with _LOCK:
            convs = self._migrate_legacy_if_needed(workspace_id, self._load_convs(workspace_id))
            c = convs.get(conversation_id)
            if not c or c.get("deleted_at"):
                return None
            return self._to_record(c, self._load_msgs(workspace_id))

    def get_active(self, workspace_id: str) -> Optional[ConversationRecord]:
        items = self.list_conversations(workspace_id)
        return items[0] if items else None

    def create_or_reuse_empty(self, workspace_id: str, title: str = "New chat") -> tuple[ConversationRecord, Optional[str]]:
        with _LOCK:
            convs = self._migrate_legacy_if_needed(workspace_id, self._load_convs(workspace_id))
            msgs = self._load_msgs(workspace_id)
            active = [self._to_record(c, msgs) for c in convs.values() if not c.get("deleted_at")]
            active.sort(key=lambda r: r.updated_at, reverse=True)
            if active and active[0].message_count == 0:
                return active[0], None

            evicted_title: Optional[str] = None
            if len(active) >= MAX_CONVERSATIONS_PER_WORKSPACE:
                # Remove oldest non-active conversation
                oldest = active[-1]
                evicted_title = oldest.title
                convs.pop(oldest.id, None)
                remaining_msgs = [m for m in msgs if m.get("conversation_id") != oldest.id]
                mp = self._msg_path(workspace_id)
                if mp.exists():
                    mp.write_text(
                        ("\n".join(json.dumps(m, ensure_ascii=False) for m in remaining_msgs) + "\n") if remaining_msgs else "",
                        encoding="utf-8",
                    )

            now = _now_iso()
            cid = f"conv_{uuid.uuid4().hex[:12]}"
            convs[cid] = {
                "id": cid,
                "workspace_id": workspace_id,
                "title": title,
                "title_source": "auto",
                "created_at": now,
                "updated_at": now,
                "deleted_at": None,
            }
            self._save_convs(workspace_id, convs)
            return self._to_record(convs[cid], msgs), evicted_title

    def rename(self, workspace_id: str, conversation_id: str, title: str, title_source: str = "user") -> Optional[ConversationRecord]:
        with _LOCK:
            convs = self._load_convs(workspace_id)
            c = convs.get(conversation_id)
            if not c or c.get("deleted_at"):
                return None
            if title_source == "auto" and c.get("title_source") == "user":
                return self._to_record(c, self._load_msgs(workspace_id))
            c["title"] = (title or "New chat").strip()[:120] or "New chat"
            c["title_source"] = title_source
            self._save_convs(workspace_id, convs)
            return self._to_record(c, self._load_msgs(workspace_id))

    def soft_delete(self, workspace_id: str, conversation_id: str) -> bool:
        with _LOCK:
            convs = self._load_convs(workspace_id)
            c = convs.get(conversation_id)
            if not c or c.get("deleted_at"):
                return False
            c["deleted_at"] = _now_iso()
            self._save_convs(workspace_id, convs)
            return True

    def restore(self, workspace_id: str, conversation_id: str) -> Optional[ConversationRecord]:
        with _LOCK:
            convs = self._load_convs(workspace_id)
            c = convs.get(conversation_id)
            if not c:
                return None
            c["deleted_at"] = None
            c["updated_at"] = _now_iso()
            self._save_convs(workspace_id, convs)
            return self._to_record(c, self._load_msgs(workspace_id))

    def touch(self, workspace_id: str, conversation_id: str) -> None:
        with _LOCK:
            convs = self._load_convs(workspace_id)
            c = convs.get(conversation_id)
            if c:
                c["updated_at"] = _now_iso()
                self._save_convs(workspace_id, convs)

    def purge_deleted(self, older_than_seconds: int = 30) -> int:
        return 0


class FilesAnswerCacheRepo:
    def _path(self, workspace_id: str) -> Path:
        return _ws_dirs(workspace_id)["meta"] / "answer_cache.json"

    def _load(self, workspace_id: str) -> dict[str, dict[str, Any]]:
        p = self._path(workspace_id)
        if not p.exists():
            return {}
        return json.loads(p.read_text(encoding="utf-8"))

    def _save(self, workspace_id: str, data: dict[str, dict[str, Any]]) -> None:
        p = self._path(workspace_id)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data), encoding="utf-8")

    def get(self, workspace_id: str, key_hash: str, data_version: str) -> Optional[dict[str, Any]]:
        with _LOCK:
            data = self._load(workspace_id)
            row = data.get(key_hash)
            if not row:
                return None
            if row.get("data_version") != data_version:
                data.pop(key_hash, None)
                self._save(workspace_id, data)
                return None
            created = datetime.fromisoformat(row["created_at"])
            if datetime.now(timezone.utc) - created > timedelta(days=CACHE_TTL_DAYS):
                data.pop(key_hash, None)
                self._save(workspace_id, data)
                return None
            row["hits"] = int(row.get("hits", 1)) + 1
            row["last_hit_at"] = _now_iso()
            self._save(workspace_id, data)
            return dict(row["response"])

    def put(self, workspace_id: str, key_hash: str, data_version: str, response: dict[str, Any], max_rows: int = MAX_CACHE_ROWS_PER_WORKSPACE) -> None:
        with _LOCK:
            data = self._load(workspace_id)
            now = _now_iso()
            data[key_hash] = {
                "data_version": data_version,
                "response": response,
                "hits": 1,
                "created_at": now,
                "last_hit_at": now,
            }
            if len(data) > max_rows:
                ordered = sorted(data.items(), key=lambda kv: kv[1].get("last_hit_at", ""))
                for k, _ in ordered[: len(data) - max_rows]:
                    data.pop(k, None)
            self._save(workspace_id, data)

    def invalidate_workspace(self, workspace_id: str) -> None:
        with _LOCK:
            p = self._path(workspace_id)
            if p.exists():
                p.unlink(missing_ok=True)


class FilesChatRepo:
    def _path(self, workspace_id: str) -> Path:
        return _ws_dirs(workspace_id)["meta"] / "chat_history.jsonl"

    def append_message(
        self, workspace_id: str, msg: dict[str, Any], conversation_id: Optional[str] = None
    ) -> dict[str, Any]:
        with _LOCK:
            conv_repo = FilesConversationRepo()
            cid = conversation_id or msg.get("conversation_id")
            if not cid:
                active = conv_repo.get_active(workspace_id)
                if active is None:
                    active, _ = conv_repo.create_or_reuse_empty(workspace_id)
                cid = active.id
            p = self._path(workspace_id)
            p.parent.mkdir(parents=True, exist_ok=True)
            rows = [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()] if p.exists() else []
            entry = {
                "id": msg.get("id") or str(uuid.uuid4()),
                "conversation_id": cid,
                "role": msg.get("role", "user"),
                "content": msg.get("content", ""),
                "payload": msg.get("payload") or {},
                "created_at": msg.get("created_at") or _now_iso(),
            }
            rows.append(entry)
            # Enforce max 200 messages per conversation
            c_rows = [r for r in rows if r.get("conversation_id") == cid]
            if len(c_rows) > MAX_MESSAGES_PER_CHAT:
                drop_ids = {r["id"] for r in c_rows[: len(c_rows) - MAX_MESSAGES_PER_CHAT]}
                rows = [r for r in rows if r.get("id") not in drop_ids]
            p.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
            conv_repo.touch(workspace_id, cid)
            return entry

    def list_messages(
        self, workspace_id: str, limit: int = MAX_MESSAGES_PER_CHAT, conversation_id: Optional[str] = None
    ) -> list[dict[str, Any]]:
        with _LOCK:
            conv_repo = FilesConversationRepo()
            conv_repo.list_conversations(workspace_id)  # triggers legacy migration if needed
            p = self._path(workspace_id)
            if not p.exists():
                return []
            rows = [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]
            if conversation_id is not None:
                rows = [r for r in rows if r.get("conversation_id") == conversation_id]
            else:
                active = conv_repo.get_active(workspace_id)
                if active is not None:
                    rows = [r for r in rows if r.get("conversation_id") == active.id]
            return rows[-limit:]

    def list_recent_user_questions(self, workspace_id: str, limit: int = 50) -> list[str]:
        with _LOCK:
            p = self._path(workspace_id)
            if not p.exists():
                return []
            rows = [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]
            qs = [str(r.get("content") or "").strip() for r in rows if r.get("role") == "user" and str(r.get("content") or "").strip()]
            return qs[-limit:]

    def clear(self, workspace_id: str, conversation_id: Optional[str] = None) -> None:
        with _LOCK:
            p = self._path(workspace_id)
            if not p.exists():
                return
            if conversation_id is None:
                p.unlink(missing_ok=True)
                return
            rows = [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]
            kept = [r for r in rows if r.get("conversation_id") != conversation_id]
            p.write_text(("\n".join(json.dumps(r, ensure_ascii=False) for r in kept) + "\n") if kept else "", encoding="utf-8")


class FilesAuditRepo:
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
        with _LOCK:
            audit_dir = _ws_dirs(workspace_id)["audit"]
            audit_dir.mkdir(parents=True, exist_ok=True)
            target = audit_dir / f"{invoice_id}.jsonl"
            event = {
                "id": event_id or str(uuid.uuid4()),
                "invoice_id": invoice_id,
                "type": event_type,
                "ts": ts or _now_iso(),
                "actor": actor,
                "payload": payload or {},
            }
            with open(target, "a", encoding="utf-8") as f:
                f.write(json.dumps(event, ensure_ascii=False) + "\n")
            return event

    def get_events(self, workspace_id: str, invoice_id: str) -> list[dict[str, Any]]:
        with _LOCK:
            target = _ws_dirs(workspace_id)["audit"] / f"{invoice_id}.jsonl"
            if not target.exists():
                return []
            events = [json.loads(l) for l in target.read_text(encoding="utf-8").splitlines() if l.strip()]
            events.sort(key=lambda e: e.get("ts", ""))
            return events


class FilesJobRepo:
    def _path(self) -> Path:
        return ROOT_DIR / ".local_state" / "jobs.json"

    def _load(self) -> list[dict[str, Any]]:
        p = self._path()
        if not p.exists():
            return []
        return json.loads(p.read_text(encoding="utf-8"))

    def _save(self, items: list[dict[str, Any]]) -> None:
        p = self._path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(items, indent=2), encoding="utf-8")

    def enqueue(self, workspace_id: str, invoice_id: str) -> JobRecord:
        with _LOCK:
            items = self._load()
            for j in items:
                if j["workspace_id"] == workspace_id and j["invoice_id"] == invoice_id and j["status"] in {"queued", "running"}:
                    return JobRecord(**j)
            rec = {
                "id": str(uuid.uuid4()),
                "workspace_id": workspace_id,
                "invoice_id": invoice_id,
                "status": "queued",
                "attempts": 0,
                "last_error": None,
                "locked_at": None,
                "created_at": _now_iso(),
            }
            items.append(rec)
            self._save(items)
            return JobRecord(**rec)

    def claim_next(self) -> Optional[JobRecord]:
        with _LOCK:
            items = self._load()
            for j in items:
                if j["status"] == "queued":
                    j["status"] = "running"
                    j["locked_at"] = _now_iso()
                    self._save(items)
                    return JobRecord(**j)
            return None

    def mark_done(self, job_id: str, workspace_id: str) -> None:
        with _LOCK:
            items = self._load()
            for j in items:
                if j["id"] == job_id and j["workspace_id"] == workspace_id:
                    j["status"] = "done"
                    j["locked_at"] = None
            self._save(items)

    def mark_retry_or_failed(self, job_id: str, workspace_id: str, error: str, max_attempts: int = 3) -> JobRecord:
        with _LOCK:
            items = self._load()
            for j in items:
                if j["id"] == job_id and j["workspace_id"] == workspace_id:
                    j["attempts"] = int(j.get("attempts", 0)) + 1
                    j["last_error"] = error
                    j["locked_at"] = None
                    j["status"] = "failed" if j["attempts"] >= max_attempts else "queued"
                    self._save(items)
                    return JobRecord(**j)
            raise KeyError(job_id)

    def reset_stuck_running(self) -> int:
        with _LOCK:
            items = self._load()
            cnt = 0
            for j in items:
                if j["status"] == "running":
                    j["status"] = "queued"
                    j["locked_at"] = None
                    cnt += 1
            if cnt:
                self._save(items)
            return cnt

    def list_jobs(self, workspace_id: str) -> list[JobRecord]:
        with _LOCK:
            return [JobRecord(**j) for j in self._load() if j["workspace_id"] == workspace_id]

    def get(self, workspace_id: str, job_id: str) -> Optional[JobRecord]:
        with _LOCK:
            for j in self._load():
                if j["workspace_id"] == workspace_id and j["id"] == job_id:
                    return JobRecord(**j)
            return None

    def retry_failed(self, workspace_id: str, job_id: str) -> Optional[JobRecord]:
        with _LOCK:
            items = self._load()
            for j in items:
                if j["workspace_id"] == workspace_id and j["id"] == job_id and j["status"] == "failed":
                    j["status"] = "queued"
                    j["attempts"] = 0
                    j["last_error"] = None
                    self._save(items)
                    return JobRecord(**j)
            return None


class FilesUsageRepo:
    def _path(self) -> Path:
        return ROOT_DIR / ".local_state" / "usage.json"

    def _load(self) -> dict[str, int]:
        p = self._path()
        if not p.exists():
            return {}
        return json.loads(p.read_text(encoding="utf-8"))

    def _save(self, data: dict[str, int]) -> None:
        p = self._path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data), encoding="utf-8")

    def increment(self, day: str, scope: str, key: str, delta: int = 1) -> int:
        with _LOCK:
            data = self._load()
            k = f"{day}|{scope}|{key}"
            data[k] = int(data.get(k, 0)) + delta
            self._save(data)
            return data[k]

    def get_count(self, day: str, scope: str, key: str) -> int:
        with _LOCK:
            return int(self._load().get(f"{day}|{scope}|{key}", 0))

    def global_db_bytes(self) -> int:
        return 0


class FilesBlobStore:
    def put(self, workspace_id: str, invoice_id: str, data: bytes, file_name: str = "") -> None:
        with _LOCK:
            samp_dir = _ws_dirs(workspace_id)["samples"]
            samp_dir.mkdir(parents=True, exist_ok=True)
            ext = Path(file_name).suffix if file_name else ".bin"
            (samp_dir / f"{invoice_id}{ext}").write_bytes(data)

    def get(self, workspace_id: str, invoice_id: str) -> Optional[bytes]:
        with _LOCK:
            samp_dir = _ws_dirs(workspace_id)["samples"]
            if not samp_dir.exists():
                return None
            for p in samp_dir.glob(f"{invoice_id}.*"):
                if p.is_file():
                    return p.read_bytes()
            return None

    def delete(self, workspace_id: str, invoice_id: str) -> None:
        with _LOCK:
            samp_dir = _ws_dirs(workspace_id)["samples"]
            if samp_dir.exists():
                for p in samp_dir.glob(f"{invoice_id}.*"):
                    p.unlink(missing_ok=True)


class FilesMemoryRepo:
    def _path(self, workspace_id: str) -> Path:
        return _ws_dirs(workspace_id)["meta"] / "usage_memory.json"

    def _load(self, workspace_id: str) -> dict[str, Any]:
        p = self._path(workspace_id)
        if not p.exists():
            return {"personalization_enabled": True, "ask_events": [], "visit_snapshots": []}
        return json.loads(p.read_text(encoding="utf-8"))

    def _save(self, workspace_id: str, data: dict[str, Any]) -> None:
        p = self._path(workspace_id)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data), encoding="utf-8")

    def record_ask_event(
        self,
        workspace_id: str,
        conversation_id: Optional[str],
        intent_key: str,
        params: dict[str, Any],
        data_version: str,
    ) -> None:
        with _LOCK:
            data = self._load(workspace_id)
            if not data.get("personalization_enabled", True):
                return
            events: list[dict[str, Any]] = data.get("ask_events") or []
            norm_params = params or {}
            # Dedupe by (conversation_id, intent_key, params, data_version)
            for ev in events:
                if (
                    ev.get("conversation_id") == conversation_id
                    and ev.get("intent_key") == intent_key
                    and (ev.get("params") or {}) == norm_params
                    and ev.get("data_version") == data_version
                ):
                    ev["asked_at"] = _now_iso()
                    self._save(workspace_id, data)
                    return
            events.append({
                "id": str(uuid.uuid4()),
                "conversation_id": conversation_id,
                "intent_key": intent_key,
                "params": norm_params,
                "data_version": data_version,
                "asked_at": _now_iso(),
            })
            data["ask_events"] = events[-500:]
            self._save(workspace_id, data)

    def list_ask_events(self, workspace_id: str, limit: int = 200) -> list[dict[str, Any]]:
        with _LOCK:
            events = list(self._load(workspace_id).get("ask_events") or [])
            events.sort(key=lambda e: e.get("asked_at", ""), reverse=True)
            return events[:limit]

    def record_visit_snapshot(
        self,
        workspace_id: str,
        data_version: str,
        invoice_count: int,
        needs_review_count: int,
        mismatch_count: int,
    ) -> dict[str, Any]:
        with _LOCK:
            data = self._load(workspace_id)
            if not data.get("personalization_enabled", True):
                return {}
            snaps: list[dict[str, Any]] = data.get("visit_snapshots") or []
            snap = {
                "id": str(uuid.uuid4()),
                "taken_at": _now_iso(),
                "data_version": data_version,
                "invoice_count": int(invoice_count),
                "needs_review_count": int(needs_review_count),
                "mismatch_count": int(mismatch_count),
            }
            snaps.append(snap)
            data["visit_snapshots"] = snaps[-50:]
            self._save(workspace_id, data)
            return snap

    def get_latest_snapshot(self, workspace_id: str) -> Optional[dict[str, Any]]:
        with _LOCK:
            snaps = list(self._load(workspace_id).get("visit_snapshots") or [])
            return snaps[-1] if snaps else None

    def get_personalization_enabled(self, workspace_id: str) -> bool:
        with _LOCK:
            return bool(self._load(workspace_id).get("personalization_enabled", True))

    def set_personalization_enabled(self, workspace_id: str, enabled: bool) -> bool:
        with _LOCK:
            data = self._load(workspace_id)
            data["personalization_enabled"] = bool(enabled)
            self._save(workspace_id, data)
            return bool(enabled)

    def clear_memory(self, workspace_id: str) -> None:
        with _LOCK:
            data = self._load(workspace_id)
            data["ask_events"] = []
            data["visit_snapshots"] = []
            self._save(workspace_id, data)

    def get_memory_summary(self, workspace_id: str) -> dict[str, Any]:
        with _LOCK:
            data = self._load(workspace_id)
            return _summarize_usage_memory(
                list(data.get("ask_events") or []),
                list(data.get("visit_snapshots") or []),
                bool(data.get("personalization_enabled", True)),
            )


def _summarize_usage_memory(
    events: list[dict[str, Any]],
    snaps: list[dict[str, Any]],
    personalization_enabled: bool,
) -> dict[str, Any]:
    intent_counts: dict[str, int] = {}
    vendor_counts: dict[str, int] = {}
    category_counts: dict[str, int] = {}
    for ev in events:
        ik = str(ev.get("intent_key") or "")
        if ik:
            intent_counts[ik] = intent_counts.get(ik, 0) + 1
        p = ev.get("params") or {}
        if p.get("vendor"):
            v = str(p["vendor"])
            vendor_counts[v] = vendor_counts.get(v, 0) + 1
        if p.get("gl_category"):
            c = str(p["gl_category"])
            category_counts[c] = category_counts.get(c, 0) + 1

    top_intents = sorted(intent_counts.items(), key=lambda x: x[1], reverse=True)[:5]
    top_vendors = sorted(vendor_counts.items(), key=lambda x: x[1], reverse=True)[:5]
    top_categories = sorted(category_counts.items(), key=lambda x: x[1], reverse=True)[:5]
    last_visit = snaps[-1]["taken_at"] if snaps else (events[0].get("asked_at") if events else None)
    return {
        "personalization_enabled": personalization_enabled,
        "top_intents": [{"intent": k, "count": v} for k, v in top_intents],
        "frequent_vendors": [{"vendor": k, "count": v} for k, v in top_vendors],
        "frequent_categories": [{"category": k, "count": v} for k, v in top_categories],
        "last_visit_at": last_visit,
        "event_count": len(events),
    }


def build_files_repos() -> RepoBundle:
    return RepoBundle(
        workspaces=FilesWorkspaceRepo(),
        invoices=FilesInvoiceRepo(),
        chunks=FilesChunkRepo(),
        conversations=FilesConversationRepo(),
        chat=FilesChatRepo(),
        answer_cache=FilesAnswerCacheRepo(),
        memory=FilesMemoryRepo(),
        audit=FilesAuditRepo(),
        jobs=FilesJobRepo(),
        usage=FilesUsageRepo(),
        blobs=FilesBlobStore(),
    )
