"""Interface lưu trữ. core.py chỉ gọi các hàm dưới đây.

Quy ước:
- Các hàm không tự mở transaction; người gọi bọc chúng trong store.transaction().
- transaction() gọi lồng được: lớp ngoài cùng mới BEGIN/COMMIT/ROLLBACK.
- Nhãn context không được lưu riêng: L = min(label) trong context_reads, T nếu chưa đọc gì.
"""
from __future__ import annotations

from datetime import datetime
from typing import ContextManager, Literal, Protocol

import numpy as np

from memgate.labels import Label
from memgate.models import AgentContext, AuditEvent, Edge, MemoryItem, ReviewTask, Source, Version

ReadKind = Literal["source", "version"]

TX_CONFLICTS = ("40P01", "40001")       # deadlock_detected, serialization_failure


def is_tx_conflict(exc: BaseException) -> bool:
    """PostgreSQL huỷ transaction vì tranh chấp với transaction khác: chạy lại nguyên transaction là đúng.
    pg8000 ném DatabaseError với args[0] là dict các trường lỗi, 'C' là mã SQLSTATE."""
    info = exc.args[0] if exc.args else None
    return isinstance(info, dict) and info.get("C") in TX_CONFLICTS


class Store(Protocol):
    def transaction(self) -> ContextManager[None]: ...
    def close(self) -> None: ...

    # nguồn
    def add_source(self, src: Source) -> None: ...                    # bỏ qua nếu source_id đã có
    def get_sources(self, ids: list[str]) -> list[Source]: ...        # giữ thứ tự của ids

    # memory
    def create_item(self, item: MemoryItem) -> None: ...
    def get_item(self, item_id: str) -> MemoryItem | None: ...
    def set_item_scope(self, item_id: str, scope: str) -> None: ...         # share/promote (việc 6)
    def set_item_status(self, item_id: str, status: str) -> None: ...       # vòng đời (việc 7, 13)
    def set_item_expires(self, item_id: str, expires_at: datetime | None) -> None: ...  # retention
    def add_edges(self, edges: list[Edge]) -> None: ...                   # cạnh corroborates/contradicts (việc 10)
    def related(self, version_id: str, relation: str) -> list[str]: ...   # version nối bằng `relation`, hai chiều
    def set_trust_score(self, version_id: str, score: float) -> None: ... # spec 7.3, tính lại khi có cạnh mới
    def has_dependents(self, item_id: str) -> bool: ...                   # mục khác dẫn xuất từ mục này
    def delete_item(self, item_id: str) -> None: ...                      # short-term hết session
    def add_version(self, v: Version, edges: list[Edge]) -> None: ...   # version + cạnh + current_version_id
    def get_version(self, version_id: str) -> Version | None: ...
    def list_versions(self, item_id: str) -> list[Version]: ...         # cũ -> mới
    def active_versions(self, scopes: list[str], min_label: Label = Label.U, agent: str | None = None,
                        now: datetime | None = None) -> list[Version]: ...  # private chỉ của chính agent;
                                                                            # now: bỏ mục quá expires_at
    def nearest(self, model: str, query: "np.ndarray", scopes: list[str], min_label: Label = Label.U,
                agent: str | None = None, k: int = 5, now: datetime | None = None,
                statuses: tuple[str, ...] = ("active",)) -> list[Version]: ...  # top-k cosine, chỉ mục có
                                                    # embedding; statuses: trạng thái mục được xét (mặc định active)
    def expired_items(self, now: datetime, status: str = "active") -> list[str]: ...  # item `status` có
                                                                                       # expires_at <= now
    def sources_by_locator(self, locator: str) -> list[Source]: ...     # mọi lần observe cùng locator (việc 11b)
    def derived_items(self, source_ids: list[str]) -> list[str]: ...    # mục có version hiện hành dẫn xuất từ
                                                                        # các source (cạnh lineage)
    def unembedded_versions(self, model: str, scopes: list[str], min_label: Label = Label.U,
                            agent: str | None = None, now: datetime | None = None) -> list[Version]: ...
                                                    # như active_versions nhưng chỉ version chưa có embedding
                                                    # của `model` (việc 19: retrieve không quét mọi mục)
    def get_embeddings(self, model: str, hashes: list[str]) -> dict[str, bytes]: ...
    def put_embeddings(self, model: str, vectors: dict[str, bytes]) -> None: ...
    def parents(self, version_id: str) -> list[Edge]: ...
    def roots(self, version_id: str) -> list[Source]: ...               # mọi Source gốc truy được

    # policy (việc 6): YAML là nơi viết, các bảng roles/agents/policies là bản lưu
    def save_policy(self, policy: dict) -> None: ...                      # thay toàn bộ
    def load_policy(self) -> dict | None: ...                             # None nếu chưa lưu

    # audit (append-only, hash chain: memgate/audit.py)
    def append_audit(self, event: AuditEvent) -> AuditEvent: ...          # trả về event có seq, prev_hash, hash
    def list_audit(self, actor: str | None = None, decision: str | None = None) -> list[AuditEvent]: ...
    def rehash_audit(self) -> int: ...                                    # DB cũ chưa có hash

    # review (việc 8): hàng đợi human review
    def add_review_task(self, task: ReviewTask) -> None: ...
    def get_review_task(self, task_id: str) -> ReviewTask | None: ...
    def list_review_tasks(self, status: str | None = None, target_kind: str | None = None,
                          target_id: str | None = None) -> list[ReviewTask]: ...   # cũ -> mới
    def decide_review_task(self, task_id: str, status: str, reviewer: str,
                           decided_at: datetime) -> bool: ...   # chỉ task open; False nếu đã quyết

    # jobs của worker (inline ở việc 7, chạy nền ở việc 9)
    def add_job(self, job_id: str, kind: str, ref_id: str, created_at: datetime) -> None: ...
    def queued_jobs(self, limit: int = 100) -> list[dict]: ...           # cũ -> mới
    def set_job_status(self, job_id: str, status: str) -> None: ...      # done | failed
    # worker nền (việc 9): nhận job theo lease; PostgreSQL FOR UPDATE SKIP LOCKED, SQLite BEGIN IMMEDIATE
    def claim_jobs(self, worker: str, limit: int, now: datetime,
                   lease_s: float) -> list[dict]: ...                     # queued, chưa nhận hoặc lease quá hạn
    def release_jobs(self, worker: str) -> int: ...                       # trả lại job queued đã nhận

    # context
    def append_context_read(self, agent: str, session: str, kind: ReadKind, ref_id: str, label: Label) -> None: ...
    def load_context(self, agent: str, session: str) -> AgentContext: ...

    # workspace (việc 15, spec 7.7): mỗi lần ghi file một dòng; nhãn file = min mọi dòng
    def append_workspace_write(self, workspace: str, path: str, label: Label, source_id: str, writer: str,
                               ts: datetime) -> None: ...
    def workspace_files(self, workspace: str) -> dict[str, tuple[Label, str]]: ...   # path -> (nhãn, source mới nhất)
