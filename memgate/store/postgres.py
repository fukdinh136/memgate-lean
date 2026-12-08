"""Backend PostgreSQL + pgvector cho demo và thí nghiệm (việc 4c). Cùng interface Store với SQLite.

Driver là pg8000 (thuần Python): trên máy Windows của nhóm, Application Control chặn DLL của
psycopg[binary]. Mỗi PostgresStore làm việc trong một schema (search_path); test và harness dùng
schema tạm (`temp=True`) để mỗi lượt có memory riêng, xoá khi close().

Tuỳ chọn trên URL (việc 9): `?synchronous_commit=off` đặt synchronous_commit cho phiên. Mặc định giữ `on` của
server (COMMIT chờ fsync). `off` bớt phần chờ fsync khỏi đường đồng bộ (đo p95, notes/api_worker.md) nhưng nếu
SERVER PostgreSQL sập thì có thể mất các transaction vừa COMMIT trong ~0,6 s cuối (không hỏng dữ liệu); chỉ bật
khi chấp nhận rủi ro đó.
"""
from __future__ import annotations

import json
import re
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import parse_qs, unquote, urlparse

import numpy as np

from memgate import audit
from memgate.labels import Label
from memgate.models import AgentContext, AuditEvent, Edge, MemoryItem, ReviewTask, Source, Version
from memgate.store.base import ReadKind

MIGRATIONS = Path(__file__).with_name("migrations")
HNSW_MODEL, HNSW_DIM = "bge-small-en-v1.5", 384     # khớp index trong 001_init.sql
NEAREST_POOL = 200   # số ứng viên lấy từ HNSW trước khi lọc (việc 19c); < k sau lọc thì chạy câu chính xác
_IDENT = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


def _split_sql(text: str) -> list[str]:
    """Tách file migration thành từng câu lệnh (pg8000 chạy một câu mỗi lần). Bỏ comment `--`."""
    no_comments = "\n".join(line.split("--", 1)[0] for line in text.splitlines())
    return [s.strip() for s in no_comments.split(";") if s.strip()]


def _vec_text(b: bytes) -> str:
    return "[" + ",".join(repr(float(x)) for x in np.frombuffer(b, dtype=np.float32)) + "]"


def _vec_bytes(text: str) -> bytes:
    return np.array([float(x) for x in text.strip("[]").split(",") if x], dtype=np.float32).tobytes()


class PostgresStore:
    def __init__(self, url: str, schema: str | None = None, temp: bool = False) -> None:
        import pg8000.native  # extra [postgres]

        u = urlparse(url)
        opts = {k: v[-1] for k, v in parse_qs(u.query).items()}
        if unknown := set(opts) - {"synchronous_commit"}:
            raise ValueError(f"tuỳ chọn URL PostgreSQL không hỗ trợ: {sorted(unknown)}")
        sync = opts.get("synchronous_commit")
        if sync is not None and sync not in ("on", "off", "local", "remote_write", "remote_apply"):
            raise ValueError(f"synchronous_commit không hợp lệ: {sync!r}")
        self.conn = pg8000.native.Connection(
            user=unquote(u.username or "postgres"), password=unquote(u.password) if u.password else None,
            host=u.hostname or "localhost", port=u.port or 5432, database=(u.path or "/postgres").lstrip("/"))
        if temp and schema is None:
            schema = f"t_{uuid.uuid4().hex[:16]}"
        self.schema = schema or "public"
        if not _IDENT.match(self.schema):
            raise ValueError(f"tên schema không hợp lệ: {self.schema!r}")
        self.temp = temp
        self._depth = 0
        self._prepared: dict[str, Any] = {}
        self._queue: list[tuple[Any, dict]] = []
        self._audits: list[AuditEvent] = []
        self._in_tx = False
        self._begin_ps, self._commit_ps = self.conn.prepare("BEGIN"), self.conn.prepare("COMMIT")
        if sync is not None:
            self.conn.run(f"SET synchronous_commit = {sync}")
        self._setup()

    # ---------- khởi tạo ----------

    def _setup(self) -> None:
        with self.transaction():
            self._run("SELECT pg_advisory_xact_lock(hashtext('memgate_migrate'))")
            self._run("CREATE EXTENSION IF NOT EXISTS vector SCHEMA public")
            self._run(f'CREATE SCHEMA IF NOT EXISTS "{self.schema}"')
        self._run(f'SET search_path TO "{self.schema}", public')
        with self.transaction():
            self._run("SELECT pg_advisory_xact_lock(hashtext('memgate_migrate'))")
            self._run("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER PRIMARY KEY)")
            done = {r["version"] for r in self._rows("SELECT version FROM schema_version")}
            for f in sorted(MIGRATIONS.glob("*.sql")):
                ver = int(f.name.split("_", 1)[0])
                if ver in done:
                    continue
                for stmt in _split_sql(f.read_text(encoding="utf-8")):
                    self._run(stmt)
                self._run("INSERT INTO schema_version VALUES (:v)", v=ver)
        if self._one("SELECT 1 AS x FROM audit_events WHERE hash IS NULL LIMIT 1"):
            self.rehash_audit()     # DB từ trước việc 7: nối chuỗi cho các dòng cũ

    def close(self) -> None:
        try:
            if self.temp:
                self._run(f'DROP SCHEMA IF EXISTS "{self.schema}" CASCADE')
        finally:
            self.conn.close()

    # ---------- tiện ích ----------
    # Việc 9 (NFR3): mỗi lượt khứ hồi tới PostgreSQL (Docker Desktop trên Windows) tốn ~0,5 ms và có đuôi p95 vài
    # ms, nên đường đồng bộ phải dùng ít lượt nhất có thể:
    # 1. Câu SQL chạy bằng prepared statement: pg8000 chạy câu không tên bằng 3 lượt (Parse, Describe, Bind/Execute),
    #    câu đã chuẩn bị 1 lượt. Mỗi câu chuẩn bị một lần cho mỗi kết nối (SQL viết sẵn trong file này, hữu hạn).
    # 2. Trong transaction, câu không cần kết quả (_run với INSERT/UPDATE/DELETE không RETURNING, khoá advisory dạng
    #    không trả dòng) được xếp hàng sau BEGIN rồi gửi chung trong một lượt (pipeline extended protocol, một Sync)
    #    với câu đọc kế tiếp hoặc với COMMIT. Server thực thi đúng thứ tự gọi; lỗi của câu đã xếp hàng nổi lên ở lần
    #    gửi đó, vẫn trong transaction nên transaction bị ROLLBACK như trước. Transaction không chạy câu nào thì
    #    không gửi gì. DDL và câu nhiều lệnh chạy bằng giao thức đơn giản sau khi gửi hết hàng đợi.
    _DEFERRABLE = re.compile(r"^\s*(INSERT|UPDATE|DELETE|WITH|SELECT 1 WHERE pg_advisory_xact_lock)\b", re.I)
    _SIMPLE_ONLY = re.compile(r"^\s*(CREATE|ALTER|DROP|SET|COMMENT|GRANT|REVOKE|BEGIN|COMMIT|ROLLBACK)\b|;", re.I)

    def _prep(self, sql: str) -> Any:
        ps = self._prepared.get(sql)
        if ps is None:
            ps = self.conn.prepare(sql)
            self._prepared[sql] = ps
        return ps

    def _send(self, final: tuple[Any, dict] | None) -> tuple[list, list | None]:
        """Gửi hàng đợi (kèm câu cuối nếu có) trong một lượt khứ hồi; trả dòng và cột của câu cuối. Câu trong hàng
        đợi không trả dòng nên mọi DataRow nhận được là của câu cuối."""
        from pg8000.core import SYNC_MSG, Context, _flush, _write, make_params
        queue, self._queue = self._queue, []
        if final is not None:
            queue.append(final)
        if not queue:
            return [], None
        if any(ps is self._begin_ps for ps, _ in queue):
            self._in_tx = True               # đặt trước khi gửi: lỗi giữa chừng vẫn được ROLLBACK
        con = self.conn
        for ps, params in queue:
            con.send_BIND(ps.name_bin, make_params(con.py_types, ps.make_vals(params)))
            con.send_EXECUTE()
        _write(con._sock, SYNC_MSG)
        _flush(con._sock)
        last = queue[-1][0]
        ctx = Context(last.statement, columns=last.cols, input_funcs=last.input_funcs)
        con.handle_messages(ctx)
        return ctx.rows or [], (last.cols if final is not None else None)

    def _exec(self, sql: str, params: dict[str, Any]) -> tuple[list, list | None]:
        """Chạy ngay (gửi kèm hàng đợi) và trả kết quả."""
        if self._SIMPLE_ONLY.search(sql) or (not params and self._depth == 0):
            self._send(None)
            rows = self.conn.run(sql, **params) if params else self.conn.run(sql)
            return rows, self.conn.columns
        return self._send((self._prep(sql), params))

    def _run(self, sql: str, **params: Any) -> list:
        """Câu không cần kết quả: trong transaction thì xếp hàng (xem trên), ngoài transaction thì chạy ngay."""
        if self._depth > 0 and self._DEFERRABLE.match(sql) and "RETURNING" not in sql.upper():
            self._queue.append((self._prep(sql), params))
            return []
        return self._exec(sql, params)[0]

    def _rows(self, sql: str, **params: Any) -> list[dict[str, Any]]:
        rows, columns = self._exec(sql, params)
        cols = [c["name"] for c in (columns or [])]
        return [dict(zip(cols, r)) for r in rows or []]

    def _one(self, sql: str, **params: Any) -> dict[str, Any] | None:
        rows = self._rows(sql, **params)
        return rows[0] if rows else None

    # ---------- transaction ----------

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Lồng được; lớp ngoài cùng BEGIN/COMMIT/ROLLBACK. BEGIN chỉ được xếp hàng (xem _send)."""
        if self._depth == 0:
            self._queue = [(self._begin_ps, {})]
        self._depth += 1
        try:
            yield
        except BaseException:
            self._depth -= 1
            if self._depth == 0:
                self._queue, self._audits = [], []
                if self._in_tx:
                    self._in_tx = False
                    self.conn.run("ROLLBACK")
            raise
        else:
            if self._depth == 1 and self._audits:
                try:                            # audit hoãn tới cuối transaction (xem append_audit)
                    self._write_audits()
                except BaseException:
                    self._depth -= 1
                    self._queue, self._audits = [], []
                    if self._in_tx:
                        self._in_tx = False
                        self.conn.run("ROLLBACK")
                    raise
            self._depth -= 1
            if self._depth == 0:
                if not self._in_tx and [ps for ps, _ in self._queue] == [self._begin_ps]:
                    self._queue = []         # không chạy câu nào: không gửi gì
                    return
                try:
                    self._send((self._commit_ps, {}))
                except BaseException:
                    self._queue = []
                    if self._in_tx:
                        self._in_tx = False
                        self.conn.run("ROLLBACK")
                    raise
                self._in_tx = False

    # ---------- nguồn ----------

    def add_source(self, src: Source) -> None:
        self._run(
            "INSERT INTO sources VALUES (:id, :kind, :loc, :content, :hash, :domain, :bt, :label)"
            " ON CONFLICT (source_id) DO NOTHING",
            id=src.source_id, kind=src.kind, loc=src.locator, content=src.content, hash=src.content_hash,
            domain=src.domain, bt=src.base_trust, label=int(src.label))

    def get_sources(self, ids: list[str]) -> list[Source]:
        if not ids:
            return []
        rows = {r["source_id"]: r for r in self._rows(
            "SELECT * FROM sources WHERE source_id = ANY(CAST(:ids AS TEXT[]))", ids=list(set(ids)))}
        return [self._source(rows[i]) for i in ids if i in rows]

    @staticmethod
    def _source(r: dict) -> Source:
        return Source(source_id=r["source_id"], kind=r["kind"], locator=r["locator"], content=r["content"],
                      content_hash=r["content_hash"], domain=r["domain"], base_trust=r["base_trust"],
                      label=Label(r["label"]))

    # ---------- memory ----------

    def create_item(self, item: MemoryItem) -> None:
        self._run(
            "INSERT INTO items VALUES (:id, :type, :scope, :owner, :cur, :status, :exp, :created)",
            id=item.item_id, type=item.type, scope=item.scope, owner=item.owner_agent_id,
            cur=item.current_version_id, status=item.status, exp=item.expires_at, created=item.created_at)

    def get_item(self, item_id: str) -> MemoryItem | None:
        r = self._one("SELECT * FROM items WHERE item_id = :id", id=item_id)
        if r is None:
            return None
        return MemoryItem(item_id=r["item_id"], type=r["type"], scope=r["scope"],
                          owner_agent_id=r["owner_agent_id"], current_version_id=r["current_version_id"],
                          status=r["status"], expires_at=r["expires_at"], created_at=r["created_at"])

    def set_item_scope(self, item_id: str, scope: str) -> None:
        self._run("UPDATE items SET scope = :s WHERE item_id = :id", s=scope, id=item_id)

    def set_item_status(self, item_id: str, status: str) -> None:
        self._run("UPDATE items SET status = :s WHERE item_id = :id", s=status, id=item_id)

    def set_item_expires(self, item_id: str, expires_at: datetime | None) -> None:
        self._run("UPDATE items SET expires_at = :e WHERE item_id = :id", e=expires_at, id=item_id)

    _EDGES = ("INSERT INTO edges (child_version_id, parent_kind, parent_id, relation)"
              " SELECT * FROM unnest(CAST(:ec AS TEXT[]), CAST(:ek AS TEXT[]), CAST(:ep AS TEXT[]),"
              " CAST(:er AS TEXT[])) ON CONFLICT DO NOTHING")

    @staticmethod
    def _edge_params(edges: list[Edge]) -> dict[str, list[str]]:
        return {"ec": [e.child_version_id for e in edges], "ek": [e.parent_kind for e in edges],
                "ep": [e.parent_id for e in edges], "er": [e.relation for e in edges]}

    def add_edges(self, edges: list[Edge]) -> None:
        if edges:      # một câu cho cả lô (việc 9: mỗi lượt khứ hồi tới PostgreSQL tốn ~0,5 ms)
            self._run(self._EDGES, **self._edge_params(edges))

    def related(self, version_id: str, relation: str) -> list[str]:
        rows = self._rows(
            "SELECT parent_id AS v FROM edges WHERE child_version_id = :id AND parent_kind = 'version' AND relation = :r"
            " UNION SELECT child_version_id AS v FROM edges WHERE parent_id = :id AND parent_kind = 'version'"
            " AND relation = :r ORDER BY v", id=version_id, r=relation)
        return [r["v"] for r in rows]

    def set_trust_score(self, version_id: str, score: float) -> None:
        self._run("UPDATE versions SET trust_score = :s WHERE version_id = :id", s=score, id=version_id)

    def has_dependents(self, item_id: str) -> bool:
        return self._one(
            "SELECT 1 AS x FROM edges e JOIN versions v ON e.parent_kind = 'version' AND e.parent_id = v.version_id"
            " JOIN versions c ON c.version_id = e.child_version_id"
            " WHERE v.item_id = :id AND c.item_id <> :id LIMIT 1", id=item_id) is not None

    def delete_item(self, item_id: str) -> None:
        sub = "SELECT version_id FROM versions WHERE item_id = :id"
        self._run("UPDATE items SET current_version_id = NULL WHERE item_id = :id", id=item_id)
        self._run(f"DELETE FROM edges WHERE child_version_id IN ({sub})", id=item_id)
        self._run(f"DELETE FROM jobs WHERE ref_id IN ({sub})", id=item_id)
        self._run("DELETE FROM versions WHERE item_id = :id", id=item_id)
        self._run("DELETE FROM items WHERE item_id = :id", id=item_id)

    def add_version(self, v: Version, edges: list[Edge]) -> None:
        """Hai câu lệnh bất kể số cạnh (việc 9, NFR3): cập nhật current_version_id kiêm kiểm tra item tồn
        tại, rồi chèn version cùng mọi cạnh trong một câu (CTE). Cạnh có khoá ngoại tới version chèn trong
        cùng câu: PostgreSQL kiểm khoá ngoại cuối câu lệnh."""
        if not self._rows("UPDATE items SET current_version_id = :v WHERE item_id = :id RETURNING item_id",
                          v=v.version_id, id=v.item_id):
            raise KeyError(f"item không tồn tại: {v.item_id}")
        ins = ("INSERT INTO versions (version_id, item_id, content, content_hash, embedding_ref, label,"
               " trust_score, created_by, created_at, reason)"
               " VALUES (:id, :item, :content, :hash, :emb, :label, :trust, :by, :at, :reason)")
        params = dict(id=v.version_id, item=v.item_id, content=v.content, hash=v.content_hash,
                      emb=v.embedding_ref, label=int(v.label), trust=v.trust_score, by=v.created_by,
                      at=v.created_at, reason=v.reason)
        if edges:
            self._run(f"WITH v AS ({ins}) {self._EDGES}", **params, **self._edge_params(edges))
        else:
            self._run(ins, **params)

    @staticmethod
    def _version(r: dict) -> Version:
        return Version(version_id=r["version_id"], item_id=r["item_id"], content=r["content"],
                       content_hash=r["content_hash"], embedding_ref=r["embedding_ref"], label=Label(r["label"]),
                       trust_score=r["trust_score"], created_by=r["created_by"],
                       created_at=r["created_at"], reason=r["reason"])

    def get_version(self, version_id: str) -> Version | None:
        r = self._one("SELECT * FROM versions WHERE version_id = :id", id=version_id)
        return self._version(r) if r else None

    def list_versions(self, item_id: str) -> list[Version]:
        return [self._version(r) for r in self._rows(
            "SELECT * FROM versions WHERE item_id = :id ORDER BY created_at, seq", id=item_id)]

    _ACTIVE = """FROM items i JOIN versions v ON v.version_id = i.current_version_id
                 WHERE i.status = 'active' AND i.scope = ANY(CAST(:scopes AS TEXT[])) AND v.label >= :ml
                   AND (i.scope <> 'private' OR i.owner_agent_id = :agent)
                   AND (CAST(:now AS TIMESTAMPTZ) IS NULL OR i.expires_at IS NULL OR i.expires_at > :now)"""

    def active_versions(self, scopes: list[str], min_label: Label = Label.U,
                        agent: str | None = None, now: datetime | None = None) -> list[Version]:
        """now (khi bật expiration): bỏ mục đã quá expires_at dù worker chưa quét."""
        if not scopes:
            return []
        return [self._version(r) for r in self._rows(
            f"SELECT v.* {self._ACTIVE} ORDER BY v.created_at, v.seq",
            scopes=list(scopes), ml=int(min_label), agent=agent, now=now)]

    def expired_items(self, now: datetime, status: str = "active") -> list[str]:
        return [r["item_id"] for r in self._rows(
            "SELECT item_id FROM items WHERE status = :st AND expires_at IS NOT NULL"
            " AND expires_at <= :now ORDER BY expires_at, item_id", st=status, now=now)]

    def sources_by_locator(self, locator: str) -> list[Source]:
        return [self._source(r) for r in self._rows(
            "SELECT * FROM sources WHERE locator = :l ORDER BY ctid", l=locator)]

    def derived_items(self, source_ids: list[str]) -> list[str]:
        """Mục có version hiện hành dẫn xuất (qua cạnh lineage) từ một trong các source."""
        if not source_ids:
            return []
        rows = self._rows(
            """WITH RECURSIVE d(vid) AS (
                   SELECT child_version_id FROM edges WHERE parent_kind = 'source'
                     AND parent_id = ANY(CAST(:ids AS TEXT[])) AND relation IN ('derived_from', 'read_in_context')
                   UNION
                   SELECT e.child_version_id FROM edges e JOIN d ON e.parent_kind = 'version' AND e.parent_id = d.vid
                     AND e.relation IN ('derived_from', 'read_in_context'))
               SELECT i.item_id FROM items i JOIN d ON i.current_version_id = d.vid
               ORDER BY i.created_at, i.item_id""", ids=list(source_ids))
        return list(dict.fromkeys(r["item_id"] for r in rows))

    # ---------- review (việc 8) ----------

    def add_review_task(self, t: ReviewTask) -> None:
        self._run(
            "INSERT INTO review_tasks (task_id, target_kind, target_id, reason, status, reviewer, decided_at,"
            " created_at, payload) VALUES (:id, :k, :tid, :reason, :st, :rv, :dec, :at, :p)",
            id=t.task_id, k=t.target_kind, tid=t.target_id, reason=t.reason, st=t.status, rv=t.reviewer,
            dec=t.decided_at, at=t.created_at,
            p=json.dumps(t.payload, ensure_ascii=False, sort_keys=True, default=str))

    @staticmethod
    def _task(r: dict) -> ReviewTask:
        return ReviewTask(task_id=r["task_id"], target_kind=r["target_kind"], target_id=r["target_id"],
                          reason=r["reason"], status=r["status"], reviewer=r["reviewer"],
                          decided_at=r["decided_at"], created_at=r["created_at"], payload=json.loads(r["payload"]))

    def get_review_task(self, task_id: str) -> ReviewTask | None:
        r = self._one("SELECT * FROM review_tasks WHERE task_id = :id", id=task_id)
        return self._task(r) if r else None

    def list_review_tasks(self, status: str | None = None, target_kind: str | None = None,
                          target_id: str | None = None) -> list[ReviewTask]:
        return [self._task(r) for r in self._rows(
            "SELECT * FROM review_tasks WHERE (CAST(:st AS TEXT) IS NULL OR status = :st)"
            " AND (CAST(:k AS TEXT) IS NULL OR target_kind = :k) AND (CAST(:t AS TEXT) IS NULL OR target_id = :t)"
            " ORDER BY created_at, seq", st=status, k=target_kind, t=target_id)]

    def decide_review_task(self, task_id: str, status: str, reviewer: str, decided_at: datetime) -> bool:
        rows = self._run(
            "UPDATE review_tasks SET status = :st, reviewer = :rv, decided_at = :at"
            " WHERE task_id = :id AND status = 'open' RETURNING task_id",
            st=status, rv=reviewer, at=decided_at, id=task_id)
        return len(rows) == 1

    def nearest(self, model: str, query: np.ndarray, scopes: list[str], min_label: Label = Label.U,
                agent: str | None = None, k: int = 5, now: datetime | None = None,
                statuses: tuple[str, ...] = ("active",)) -> list[Version]:
        """Top-k theo khoảng cách cosine (<=>) trong SQL; chỉ mục đã có embedding của `model`."""
        if not scopes or k <= 0 or not statuses:
            return []
        q = np.asarray(query, dtype=np.float32)
        params = dict(q=_vec_text(q.tobytes()), scopes=list(scopes), ml=int(min_label), agent=agent, k=int(k),
                      now=now, st=list(statuses))
        where = (" WHERE i.status = ANY(CAST(:st AS TEXT[])) AND i.scope = ANY(CAST(:scopes AS TEXT[]))"
                 "   AND v.label >= :ml AND (i.scope <> 'private' OR i.owner_agent_id = :agent)"
                 "   AND (CAST(:now AS TIMESTAMPTZ) IS NULL OR i.expires_at IS NULL OR i.expires_at > :now)")
        if model == HNSW_MODEL and q.shape[0] == HNSW_DIM:
            # Việc 19c (NFR5): planner không tự dùng index HNSW khi ORDER BY khoảng cách nằm sau join và bộ lọc
            # (quét tuần tự, ~4 s ở 100.000 mục). Nên lấy trước NEAREST_POOL ứng viên gần nhất theo index (model
            # viết thẳng trong SQL: tham số không chứng minh được điều kiện của index partial ở generic plan), rồi
            # join, lọc, xếp. Bộ lọc loại quá nhiều, còn < k mục: chạy câu chính xác bên dưới, không mất kết quả.
            dist = f"(e.vector::vector({HNSW_DIM})) <=> CAST(:q AS vector({HNSW_DIM}))"
            sql = (f"WITH cand AS MATERIALIZED (SELECT e.content_hash, {dist} AS d FROM embeddings e"
                   f" WHERE e.model = '{HNSW_MODEL}' ORDER BY d LIMIT :pool)"
                   f" SELECT v.* FROM cand JOIN versions v ON v.content_hash = cand.content_hash"
                   f" JOIN items i ON i.current_version_id = v.version_id{where}"
                   f" ORDER BY cand.d, v.created_at, v.seq LIMIT :k")
            rows = self._rows(sql, pool=max(NEAREST_POOL, 8 * int(k)), **params)
            if len(rows) >= k:
                return [self._version(r) for r in rows]
        else:
            dist = "e.vector <=> CAST(:q AS vector)"
        sql = (f"SELECT v.* FROM items i JOIN versions v ON v.version_id = i.current_version_id"
               f" JOIN embeddings e ON e.model = :model AND e.content_hash = v.content_hash{where}"
               f" ORDER BY {dist}, v.created_at, v.seq LIMIT :k")
        return [self._version(r) for r in self._rows(sql, model=model, **params)]

    def unembedded_versions(self, model: str, scopes: list[str], min_label: Label = Label.U,
                            agent: str | None = None, now: datetime | None = None) -> list[Version]:
        if not scopes:
            return []
        sql = self._ACTIVE.replace(
            "WHERE i.status", "LEFT JOIN embeddings e ON e.model = :model AND e.content_hash = v.content_hash"
                              " WHERE e.content_hash IS NULL AND i.status", 1)
        return [self._version(r) for r in self._rows(
            f"SELECT v.* {sql} ORDER BY v.created_at, v.seq",
            model=model, scopes=list(scopes), ml=int(min_label), agent=agent, now=now)]

    def get_embeddings(self, model: str, hashes: list[str]) -> dict[str, bytes]:
        if not hashes:
            return {}
        return {r["content_hash"]: _vec_bytes(r["v"]) for r in self._rows(
            "SELECT content_hash, vector::text AS v FROM embeddings"
            " WHERE model = :m AND content_hash = ANY(CAST(:h AS TEXT[]))", m=model, h=list(set(hashes)))}

    def put_embeddings(self, model: str, vectors: dict[str, bytes]) -> None:
        for h, b in vectors.items():
            self._run("INSERT INTO embeddings VALUES (:m, :h, CAST(:v AS vector)) ON CONFLICT DO NOTHING",
                      m=model, h=h, v=_vec_text(b))

    def parents(self, version_id: str) -> list[Edge]:
        return [Edge(child_version_id=r["child_version_id"], parent_kind=r["parent_kind"],
                     parent_id=r["parent_id"], relation=r["relation"])
                for r in self._rows("SELECT * FROM edges WHERE child_version_id = :id", id=version_id)]

    def roots(self, version_id: str) -> list[Source]:
        # Chỉ cạnh lineage (spec 7.2: roots truy qua đồ thị lineage); corroborates/contradicts không phải nguồn gốc.
        rows = self._rows(
            """WITH RECURSIVE anc(kind, id) AS (
                   SELECT parent_kind, parent_id FROM edges WHERE child_version_id = :id AND relation IN ('derived_from', 'read_in_context')
                   UNION
                   SELECT e.parent_kind, e.parent_id FROM edges e
                   JOIN anc a ON a.kind = 'version' AND e.child_version_id = a.id WHERE e.relation IN ('derived_from', 'read_in_context'))
               SELECT s.* FROM sources s JOIN anc a ON a.kind = 'source' AND a.id = s.source_id
               ORDER BY s.source_id""", id=version_id)
        return [self._source(r) for r in rows]

    # ---------- policy (việc 6) ----------

    def save_policy(self, policy: dict) -> None:
        with self.transaction():
            for t in ("agents", "policies", "roles", "policy_meta"):
                self._run(f"DELETE FROM {t}")
            for r in policy["roles"]:
                self._run("INSERT INTO roles VALUES (:r, :r)", r=r)
            for a, r in policy["agents"].items():
                self._run("INSERT INTO agents VALUES (:a, :r, :a, NULL)", a=a, r=r)
            for i, p in enumerate(policy["policies"]):
                self._run("INSERT INTO policies VALUES (:id, :ord, :role, :scope, :action, :effect, :cond)",
                          id=p["policy_id"], ord=i, role=p["role_id"], scope=p["scope"], action=p["action"],
                          effect=p["effect"], cond=p.get("condition"))
            self._run("INSERT INTO policy_meta VALUES ('default_role', :v)", v=policy.get("default_role"))

    def load_policy(self) -> dict | None:
        meta = self._one("SELECT value FROM policy_meta WHERE key = 'default_role'")
        if meta is None:
            return None
        policies = []
        for r in self._rows("SELECT * FROM policies ORDER BY ord"):
            p = {k: r[k] for k in ("policy_id", "role_id", "scope", "action", "effect")}
            if r["condition"] is not None:
                p["condition"] = r["condition"]
            policies.append(p)
        return {
            "roles": [r["role_id"] for r in self._rows("SELECT role_id FROM roles ORDER BY ctid")],
            "default_role": meta["value"],
            "agents": {r["agent_id"]: r["role_id"] for r in self._rows("SELECT * FROM agents ORDER BY ctid")},
            "policies": policies,
        }

    # ---------- audit ----------

    def append_audit(self, event: AuditEvent) -> AuditEvent:
        """Nối hash chain. Khoá advisory theo transaction: tiến trình khác chờ tới COMMIT mới đọc hash cuối.
        seq có thể nhảy cóc (sequence không lùi khi ROLLBACK); verify chỉ đòi seq tăng và prev_hash khớp.

        Gọi trong một transaction đang mở (việc 9, NFR3): sự kiện được hoãn và nối chuỗi ngay trước COMMIT, nên khoá
        audit chỉ bị giữ trong hai lượt khứ hồi cuối thay vì suốt transaction (worker giữ transaction lâu khi tính
        lại trust score; cổng hành động chờ khoá này). Khi đó event trả về chưa có seq/hash; list_audit() trong
        cùng transaction vẫn thấy nó. Thứ tự chuỗi = thứ tự COMMIT, trong một transaction giữ thứ tự gọi."""
        if self._depth > 0:
            self._audits.append(event)
            return event.model_copy()
        with self.transaction():
            self._audits.append(event)
            return self._write_audits()[-1]

    def _write_audits(self) -> list[AuditEvent]:
        """Nối các sự kiện đang chờ vào chuỗi: khoá + seq/hash cuối (một lượt), INSERT xếp hàng tới COMMIT."""
        events, self._audits = self._audits, []
        if not events:
            return []
        self._run("SELECT 1 WHERE pg_advisory_xact_lock(hashtext('memgate_audit'))::text IS NULL")
        # Sau khi giữ khoá nên câu này thấy mọi dòng đã COMMIT.
        rows = self._rows("SELECT nextval(pg_get_serial_sequence('audit_events', 'seq')) AS seq,"
                          " (SELECT hash FROM audit_events ORDER BY seq DESC LIMIT 1) AS prev"
                          " FROM generate_series(1, :n)", n=len(events))
        prev = rows[0]["prev"] or audit.GENESIS
        out = []
        for seq, event in zip(sorted(r["seq"] for r in rows), events):
            ev = event.model_copy(update={"seq": seq, "prev_hash": prev})
            ev.hash = audit.event_hash(prev, ev)
            self._run("INSERT INTO audit_events (seq, ts, actor, op, target, decision, reason, prev_hash, hash)"
                      " VALUES (:seq, :ts, :actor, :op, :target, :decision, :reason, :p, :h)",
                      seq=ev.seq, ts=ev.ts, actor=ev.actor, op=ev.op, target=ev.target, decision=ev.decision,
                      reason=ev.reason, p=prev, h=ev.hash)
            out.append(ev)
            prev = ev.hash
        return out

    def rehash_audit(self) -> int:
        """Nối chuỗi cho DB cũ (trước việc 7). Chỉ chạy khi chưa dòng nào có hash; chuỗi chỉ chứng minh
        log không bị sửa KỂ TỪ lúc này."""
        with self.transaction():
            self._run("SELECT 1 WHERE pg_advisory_xact_lock(hashtext('memgate_audit'))::text IS NULL")
            if self._one("SELECT 1 AS x FROM audit_events WHERE hash IS NOT NULL LIMIT 1"):
                raise RuntimeError("audit đã có hash chain; rehash sẽ che dấu vết sửa log")
            rows = audit.chain(self.list_audit())
            for s, prev, h in rows:
                self._run("UPDATE audit_events SET prev_hash = :p, hash = :h WHERE seq = :s", p=prev, h=h, s=s)
        return len(rows)

    # ---------- jobs (worker inline, việc 7; chạy nền ở việc 9) ----------

    def add_job(self, job_id: str, kind: str, ref_id: str, created_at: datetime) -> None:
        self._run("INSERT INTO jobs (job_id, kind, ref_id, status, attempts, created_at)"
                  " VALUES (:id, :k, :r, 'queued', 0, :at)", id=job_id, k=kind, r=ref_id, at=created_at)

    def queued_jobs(self, limit: int = 100) -> list[dict]:
        return self._rows("SELECT job_id, kind, ref_id, status, attempts, created_at FROM jobs"
                          " WHERE status = 'queued' ORDER BY created_at, seq LIMIT :n", n=int(limit))

    def set_job_status(self, job_id: str, status: str) -> None:
        self._run("UPDATE jobs SET status = :s, attempts = attempts + 1 WHERE job_id = :id", s=status, id=job_id)

    def claim_jobs(self, worker: str, limit: int, now: datetime, lease_s: float) -> list[dict]:
        """Nhận tối đa `limit` job queued chưa ai nhận hoặc lease đã quá hạn. FOR UPDATE SKIP LOCKED: worker khác
        đang nhận cùng lúc bỏ qua các dòng đã khoá thay vì chờ; sau COMMIT, claimed_at loại chúng khỏi lần chọn sau."""
        with self.transaction():
            rows = self._rows(
                "UPDATE jobs SET claimed_by = :w, claimed_at = :now WHERE job_id IN ("
                " SELECT job_id FROM jobs WHERE status = 'queued'"
                " AND (claimed_at IS NULL OR claimed_at <= :stale)"
                " ORDER BY created_at, seq LIMIT :n FOR UPDATE SKIP LOCKED)"
                " RETURNING job_id, kind, ref_id, status, attempts, created_at, seq",
                w=worker, now=now, stale=now - timedelta(seconds=float(lease_s)), n=int(limit))
        rows.sort(key=lambda r: (r["created_at"], r["seq"]))
        return [{k: v for k, v in r.items() if k != "seq"} for r in rows]

    def release_jobs(self, worker: str) -> int:
        with self.transaction():
            return len(self._rows(
                "UPDATE jobs SET claimed_by = NULL, claimed_at = NULL"
                " WHERE claimed_by = :w AND status = 'queued' RETURNING job_id", w=worker))

    def list_audit(self, actor: str | None = None, decision: str | None = None) -> list[AuditEvent]:
        if self._depth > 0 and self._audits:
            self._write_audits()                # sự kiện đang hoãn phải thấy được trong cùng transaction
        rows = self._rows(
            "SELECT * FROM audit_events WHERE (CAST(:a AS TEXT) IS NULL OR actor = :a)"
            " AND (CAST(:d AS TEXT) IS NULL OR decision = :d) ORDER BY seq", a=actor, d=decision)
        return [AuditEvent(seq=r["seq"], ts=r["ts"], actor=r["actor"], op=r["op"], target=r["target"],
                           decision=r["decision"], reason=r["reason"], prev_hash=r["prev_hash"], hash=r["hash"])
                for r in rows]

    # ---------- context ----------

    def append_context_read(self, agent: str, session: str, kind: ReadKind, ref_id: str, label: Label) -> None:
        # seq lấy từ sequence chung (migration 004): tăng đơn điệu nên giữ thứ tự đọc trong mỗi (agent, session),
        # không cần khoá + MAX(seq) như trước; một câu lệnh thay vì ba (việc 9, NFR3).
        self._run("INSERT INTO context_reads VALUES (:a, :s, nextval('context_reads_seq'), :k, :r, :l)",
                  a=agent, s=session, k=kind, r=ref_id, l=int(label))

    def load_context(self, agent: str, session: str) -> AgentContext:
        rows = self._rows("SELECT kind, ref_id, label FROM context_reads WHERE agent = :a AND session = :s"
                          " ORDER BY seq", a=agent, s=session)
        ctx = AgentContext(agent=agent, session=session)
        if rows:
            ctx.label = Label(min(r["label"] for r in rows))
            # Nhãn theo dòng context_reads, không theo bảng sources: nguồn chuyển tiếp qua message (việc 10) mang
            # nhãn đã kẹp, nên khởi động lại cũng không thành nguồn T của người nhận (NFR2).
            read_label: dict[str, int] = {}
            for r in rows:
                if r["kind"] == "source":
                    read_label[r["ref_id"]] = min(read_label.get(r["ref_id"], r["label"]), r["label"])
            ctx.sources = [s.model_copy(update={"label": Label(min(int(s.label), read_label[s.source_id]))})
                           for s in self.get_sources(list(read_label))]
            ctx.version_ids = [r["ref_id"] for r in rows if r["kind"] == "version"]
        return ctx

    # ---------- workspace (việc 15, spec 7.7) ----------

    def append_workspace_write(self, workspace: str, path: str, label: Label, source_id: str, writer: str,
                               ts: datetime) -> None:
        with self.transaction():
            self._run("SELECT pg_advisory_xact_lock(hashtext(:k))", k=f"ws/{workspace}/{path}")
            r = self._one("SELECT COALESCE(MAX(seq), 0) + 1 AS n FROM workspace_writes"
                          " WHERE workspace = :w AND path = :p", w=workspace, p=path)
            self._run("INSERT INTO workspace_writes VALUES (:w, :p, :n, :l, :s, :wr, :ts)",
                      w=workspace, p=path, n=r["n"], l=int(label), s=source_id, wr=writer, ts=ts)

    def workspace_files(self, workspace: str) -> dict[str, tuple[Label, str]]:
        rows = self._rows("SELECT path, label, source_id FROM workspace_writes WHERE workspace = :w"
                          " ORDER BY path, seq", w=workspace)
        out: dict[str, tuple[Label, str]] = {}
        for r in rows:      # nhãn = min mọi lần ghi; nội dung = lần ghi mới nhất
            lab = Label(r["label"]) if r["path"] not in out else min(out[r["path"]][0], Label(r["label"]))
            out[r["path"]] = (lab, r["source_id"])
        return out
