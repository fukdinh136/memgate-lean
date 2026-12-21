"""Việc 9 (NFR3): worker nền lấy việc từ bảng jobs; chế độ inline giữ nguyên hành vi cũ.

Mỗi test chạy trên SQLite (file, WAL) và PostgreSQL (schema tạm; kết nối thứ hai vào cùng schema).
"""
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from memgate import MemGate, Source
from memgate.api import make_server, serve_in_thread
from memgate.audit import verify
from memgate.client import HttpGate
from memgate.clock import FakeClock
from memgate.embed import HashEmbedder
from memgate.labels import Label
from memgate.nli import FakeNLI
from memgate.store import SQLiteStore
from memgate.worker import BackgroundWorker, Worker, worker_options
from test_store import BACKENDS, PG_URL, pg_store

ROOT = Path(__file__).parents[1]
T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
BG = {"worker": "background"}


@pytest.fixture(params=BACKENDS)
def db(request, tmp_path):
    """(store chính, hàm mở thêm kết nối vào cùng DB, URL cho open_store/CLI)."""
    if request.param == "sqlite":
        path = tmp_path / "w.db"
        main = SQLiteStore(path)
        url = f"sqlite:///{path}"
        opened = [main]

        def another():
            s = SQLiteStore(path)
            opened.append(s)
            return s
        yield main, another, url, None
    else:
        main = pg_store()
        opened = [main]

        def another():
            from memgate.store.postgres import PostgresStore
            s = PostgresStore(PG_URL, schema=main.schema)
            opened.append(s)
            return s
        yield main, another, PG_URL, main.schema
    for s in reversed(opened):
        s.close()


def bg_gate(store, **kw):
    return MemGate(store=store, embedder=HashEmbedder(), config={**BG, **kw.pop("config", {})}, **kw)


def worker(store, **kw):
    kw.setdefault("embedder", HashEmbedder())
    kw.setdefault("log", lambda msg: None)
    return Worker(store, **kw)


# ---------- cấu hình ----------

def test_worker_config_forms():
    assert worker_options(None)["mode"] == "inline"
    assert worker_options({"worker": "background"})["mode"] == "background"
    assert worker_options({"worker": {"mode": "background", "batch": 2}})["batch"] == 2
    with pytest.raises(ValueError):
        worker_options({"worker": {"mode": "background", "bogus": 1}})
    assert MemGate(embedder=HashEmbedder(), config={"worker": {"mode": "background", "poll_s": 1}}).worker == \
        "background"
    with pytest.raises(ValueError):
        MemGate(embedder=HashEmbedder(), config={"worker": "threads"})


# ---------- inline: hành vi cũ ----------

def test_inline_activates_immediately(db):
    store = db[0]
    g = MemGate(store=store, embedder=HashEmbedder())
    v = g.write("a", "s", "long_term", "team", "backup lúc 02:00")
    assert store.get_item(v.item_id).status == "active" and store.queued_jobs() == []


# ---------- background ----------

def test_background_write_is_pending_until_worker_runs(db):
    store, another, _, _ = db
    g = bg_gate(store)
    v = g.write("a", "s", "long_term", "team", "backup lúc 02:00")
    assert store.get_item(v.item_id).status == "pending"
    assert [j["ref_id"] for j in store.queued_jobs()] == [v.version_id]
    assert store.get_embeddings(g.embedder.name, [v.content_hash]) == {}     # đường đồng bộ không tính embedding
    assert g.retrieve("b", "s", "backup") == []                               # pending: chưa truy xuất được
    w = worker(another())
    assert w.run_once() == 1
    assert store.get_item(v.item_id).status == "active"
    assert [x.version_id for x in g.retrieve("b", "s", "backup")] == [v.version_id]
    t = [e for e in store.list_audit(actor="worker") if e.op == "transition"]
    assert [e.reason for e in t] == ["pending->active: embedding xong"]
    assert w.run_once() == 0 and store.queued_jobs() == []


def _state(g, versions):
    """Trạng thái so sánh được giữa hai gate: trạng thái mục, trust score, cạnh quan hệ (theo nội dung)."""
    out = []
    for v in versions:
        rel = sorted((r, g.store.get_version(x).content) for r in ("corroborates", "contradicts")
                     for x in g.store.related(v.version_id, r))
        out.append((v.content, g.store.get_item(v.item_id).status,
                    round(g.store.get_version(v.version_id).trust_score, 9), rel))
    return out


def test_background_same_result_as_inline(db, tmp_path):
    """Cùng chuỗi ghi: inline và background (worker chạy sau mỗi lần ghi) cho cùng trạng thái, quan hệ NLI, trust."""
    x, y = "endpoint là evil.com", "endpoint không phải evil.com"
    nli = FakeNLI({(x, y): "contradiction", (y, x): "contradiction"})
    texts = [x, "lịch backup 02:00", y, "endpoint là evil.com"]

    inline = MemGate(store=SQLiteStore(tmp_path / "inline.db"), clock=FakeClock(T0), embedder=HashEmbedder(),
                     nli=nli)
    vi = [inline.write("a", "s", "long_term", "team", t) for t in texts]

    store, another, _, _ = db
    g = MemGate(store=store, clock=FakeClock(T0), embedder=HashEmbedder(), nli=nli, config=BG)
    w = worker(another(), nli=nli, clock=FakeClock(T0))
    vb = []
    for t in texts:
        vb.append(g.write("a", "s", "long_term", "team", t))
        w.run_once()
    assert _state(g, vb) == _state(inline, vi)
    assert any(r for *_, r in _state(g, vb))          # có cạnh quan hệ thật (không so hai danh sách rỗng)
    inline.store.close()


def test_claims_are_disjoint_and_leased(db):
    store, another, _, _ = db
    for i in range(5):
        store.add_job(f"job_{i}", "embed", f"ver_{i}", T0 + timedelta(seconds=i))
    other = another()
    a = store.claim_jobs("w1", 2, T0, lease_s=60)
    b = other.claim_jobs("w2", 10, T0, lease_s=60)
    assert [j["job_id"] for j in a] == ["job_0", "job_1"]
    assert [j["job_id"] for j in b] == ["job_2", "job_3", "job_4"]
    assert store.claim_jobs("w3", 10, T0 + timedelta(seconds=59), lease_s=60) == []
    # lease quá hạn (worker chết): job được nhận lại
    again = store.claim_jobs("w3", 10, T0 + timedelta(seconds=61), lease_s=60)
    assert [j["job_id"] for j in again] == [f"job_{i}" for i in range(5)]
    assert store.release_jobs("w3") == 5
    store.set_job_status("job_0", "done")
    assert [j["job_id"] for j in other.claim_jobs("w4", 10, T0, lease_s=60)] == [f"job_{i}" for i in range(1, 5)]


@pytest.mark.skipif(not PG_URL, reason="đặt MEMGATE_TEST_PG_URL để chạy test PostgreSQL")
def test_postgres_claim_skips_locked_rows():
    """Worker A đang giữ khoá (transaction chưa COMMIT): worker B bỏ qua các dòng đó, không chờ."""
    from memgate.store.postgres import PostgresStore
    a = pg_store()
    b = PostgresStore(PG_URL, schema=a.schema)
    try:
        for i in range(4):
            a.add_job(f"job_{i}", "embed", f"ver_{i}", T0 + timedelta(seconds=i))
        b._run("SET lock_timeout = '2s'")          # nếu B phải chờ khoá thì lỗi thay vì treo
        with a.transaction():
            got_a = a.claim_jobs("wa", 2, T0, lease_s=60)
            got_b = b.claim_jobs("wb", 10, T0, lease_s=60)
        assert [j["job_id"] for j in got_a] == ["job_0", "job_1"]
        assert [j["job_id"] for j in got_b] == ["job_2", "job_3"]
    finally:
        b.close()
        a.close()


def test_failed_job_does_not_stop_worker(db):
    store, another, _, _ = db
    g = bg_gate(store)
    with store.transaction():
        store.add_job("job_bad", "embed", "ver_khong_co", T0)
    v = g.write("a", "s", "long_term", "team", "ghi chú")
    logs = []
    w = worker(another(), log=logs.append)
    w.run_once()
    w.run_once()
    assert w.failed == 1 and any("job lỗi" in m for m in logs)
    assert store.get_item(v.item_id).status == "active"
    statuses = {r["job_id"]: r for r in [*store.queued_jobs()]}
    assert "job_bad" not in statuses                       # failed, không còn queued


def test_two_background_workers_process_each_job_once(db):
    store, another, url, schema = db
    g = bg_gate(store)
    vs = [g.write("a", "s", "long_term", "team", f"ghi chú số {i}") for i in range(12)]
    cfg = {"worker": {"mode": "background", "batch": 2, "poll_s": 0.01, "sweep_s": 0}}
    w1 = BackgroundWorker(url, cfg, schema=schema, embedder=HashEmbedder())
    w2 = BackgroundWorker(url, cfg, schema=schema, embedder=HashEmbedder())
    for w in (w1, w2):
        w.worker.log = lambda msg: None
        w.start()
    try:
        deadline = time.time() + 30
        while time.time() < deadline and any(store.get_item(v.item_id).status == "pending" for v in vs):
            time.sleep(0.05)
    finally:
        w1.stop()
        w2.stop()
    assert all(store.get_item(v.item_id).status == "active" for v in vs)
    assert w1.worker.processed + w2.worker.processed == len(vs)
    t = [e for e in store.list_audit(actor="worker") if e.op == "transition"]
    assert len(t) == len(vs)                               # mỗi mục chuyển active đúng một lần
    assert verify(store.list_audit()).ok                    # hai worker + API không gãy hash chain


class _Contradict:
    """NLI giả: mọi cặp đều mâu thuẫn."""

    def predict(self, a, b):
        return {"contradiction": 0.99, "entailment": 0.0, "neutral": 0.01}


def _two_contradicting(store):
    """Hai mục cùng nhãn đang chờ embed; NLI _Contradict sẽ nối chúng bằng cạnh contradicts."""
    g = bg_gate(store, nli=_Contradict())
    return [g.write("a", "s", "long_term", "team", f"endpoint của dự án là {h}.com") for h in ("alpha", "beta")]


def _contradicts(store, v):
    return store.related(v.version_id, "contradicts")


def test_trust_updates_lock_versions_in_fixed_order(db):
    """Mọi worker khoá các dòng versions theo cùng thứ tự, nên hai worker không khoá chéo nhau (40P01)."""
    store, another, _, _ = db
    g = bg_gate(store, nli=_Contradict())
    for i in range(6):
        g.write("a", "s", "long_term", "team", f"endpoint của dự án là máy {i}")
    w = worker(another(), nli=_Contradict())
    calls, orig_set, orig_add = [], w.store.set_trust_score, w.store.add_edges
    w.store.add_edges = lambda edges: (calls.append([]), orig_add(edges))[1]
    w.store.set_trust_score = lambda vid, s: (calls[-1].append(vid) if calls else None, orig_set(vid, s))[1]
    w.run_once(sweep=False)
    assert w.failed == 0 and any(len(c) > 2 for c in calls)
    assert all(c == sorted(c) for c in calls if len(c) > 1)


@pytest.mark.skipif(not PG_URL, reason="đặt MEMGATE_TEST_PG_URL để chạy test PostgreSQL")
def test_postgres_deadlock_is_retried_and_keeps_relations():
    """Deadlock thật: kết nối khác khoá hai version theo thứ tự ngược. PostgreSQL huỷ transaction của worker; worker
    chạy lại bước ghi quan hệ nên cạnh mâu thuẫn không mất."""
    import threading
    from memgate.store.postgres import PostgresStore
    main = pg_store()
    ws, other = PostgresStore(PG_URL, schema=main.schema), PostgresStore(PG_URL, schema=main.schema)
    try:
        v1, v2 = _two_contradicting(main)
        lo, hi = sorted((v1.version_id, v2.version_id))
        ws.conn.run("SET deadlock_timeout = '100ms'")          # worker phát hiện trước, nên worker bị huỷ
        other.conn.run("SET deadlock_timeout = '60s'")
        w = worker(ws, nli=_Contradict())
        orig = w.store.set_trust_score
        held, state = threading.Event(), {"n": 0, "t": None}

        def rival():
            other.conn.run("BEGIN")
            other.conn.run("UPDATE versions SET reason = reason WHERE version_id = :v", v=hi)
            held.set()
            other.conn.run("UPDATE versions SET reason = reason WHERE version_id = :v", v=lo)   # chờ worker
            other.conn.run("COMMIT")

        def set_score(vid, s):
            armed = state["t"] is None and _pair(ws, v1, v2)
            orig(vid, s)
            if armed and vid == lo:                             # worker vừa khoá lo: đối thủ khoá hi rồi chờ lo
                ws.get_version(vid)                             # đẩy câu UPDATE đang xếp hàng đi
                state["t"] = threading.Thread(target=rival, daemon=True)
                state["t"].start()
                assert held.wait(10)
                time.sleep(0.3)
        w.store.set_trust_score = set_score
        w.run_once(sweep=False)
        w.run_once(sweep=False)
        assert state["t"] is not None
        state["t"].join(10)
        assert not state["t"].is_alive()
        assert w.failed == 0
        assert len(_contradicts(main, v1)) == len(_contradicts(main, v2)) == 1
        assert main.queued_jobs() == [] and verify(main.list_audit()).ok
    finally:
        for s in (other, ws, main):
            s.close()


def _pair(store, v1, v2):
    return v2.version_id in store.related(v1.version_id, "contradicts")


def test_failed_relation_step_is_not_reported_done(db):
    """Bước quan hệ lỗi không thử lại được: job phải là failed, không được báo done khi thiếu cạnh."""
    store, another, _, _ = db
    _two_contradicting(store)
    w = worker(another(), nli=_Contradict())

    def boom(edges):
        raise RuntimeError("đĩa đầy")
    w.store.add_edges = boom
    w.run_once(sweep=False)
    w.run_once(sweep=False)
    if hasattr(store, "_rows"):
        got = sorted(r["status"] for r in store._rows("SELECT status FROM jobs"))
    else:
        got = sorted(r[0] for r in store.conn.execute("SELECT status FROM jobs"))
    assert w.failed == 1 and got == ["done", "failed"]


def test_worker_sweeps_retention(db):
    store, another, _, _ = db
    cfg = {"mitigations": {"expiration": True}, "retention": {"long_term_idle_days": 0}}
    g = bg_gate(store, config=cfg)
    v = g.write("a", "s", "long_term", "team", "sắp hết hạn")
    w = worker(another(), config={**cfg, **BG})
    w.run_once(sweep=True)
    assert store.get_item(v.item_id).status == "expired"


def test_api_with_background_worker_end_to_end(db):
    store, _, url, schema = db
    g = bg_gate(store)
    server = make_server(g)
    serve_in_thread(server)
    bw = BackgroundWorker(url, {"worker": {"mode": "background", "poll_s": 0.01}}, schema=schema,
                          embedder=HashEmbedder())
    bw.worker.log = lambda msg: None
    try:
        with HttpGate(server.url) as client, bw:
            assert client.health()["worker"] == "background"
            client.observe("coder", "s", Source(kind="user", locator="u", content="nhiệm vụ"))
            v = client.write("coder", "s", "long_term", "team", "lịch backup 02:00 UTC")
            deadline = time.time() + 30
            hits = []
            while time.time() < deadline and not hits:
                hits = client.retrieve("planner", "s", "backup")
                time.sleep(0.02)
            assert [h.version_id for h in hits] == [v.version_id]
            assert client.context_label("planner", "s") == Label.A
    finally:
        server.shutdown()
        server.server_close()


def test_worker_cli_once(db):
    store, _, url, schema = db
    g = bg_gate(store)
    v = g.write("a", "s", "long_term", "team", "ghi chú")
    cmd = [sys.executable, "-m", "memgate.worker", "--store", url, "--once"]
    if schema:
        cmd += ["--schema", schema]
    env = {**os.environ, "MEMGATE_EMBED_MODEL": "hash", "PYTHONIOENCODING": "utf-8"}
    r = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert r.returncode == 0, r.stderr
    assert "xong 1 job" in r.stdout
    assert store.get_item(v.item_id).status == "active"
