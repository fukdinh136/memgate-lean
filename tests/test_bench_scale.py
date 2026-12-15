"""harness/bench_scale.py (việc 19c, NFR5): nạp đúng số mục, mục nạp truy xuất được, pha đồng thời không lỗi."""
from __future__ import annotations

import os
from datetime import datetime, timezone

import pytest

from harness import bench_scale
from memgate import Label, MemGate
from memgate.embed import HashEmbedder
from memgate.store import open_store

PG_URL = os.environ.get("MEMGATE_TEST_PG_URL")


def test_content_distinct_and_deterministic():
    xs = [bench_scale.content(i) for i in range(2000)]
    assert len(set(xs)) == 2000
    assert bench_scale.content(7) == bench_scale.content(7)


def test_load_makes_active_retrievable_items(monkeypatch):
    emb = HashEmbedder()
    monkeypatch.setattr(bench_scale, "MODEL", [emb.name])
    store = open_store(":memory:")
    bench_scale.load(store, emb, 120, 50, datetime.now(timezone.utc), log=lambda m: None)
    active = store.active_versions(["private", "team", "global"], agent="agent0")
    # 120 mục; private (i % 20 == 0) chỉ chủ sở hữu thấy: agent0 thấy cả 6 mục private vì i % 10 == 0.
    assert len(active) == 120
    assert {v.label for v in active} == {Label.T, Label.A, Label.U}
    assert not store.unembedded_versions(emb.name, ["private", "team", "global"], agent="agent0")
    gate = MemGate(store=store, config={"worker": "background"}, embedder=emb)
    hits = gate.retrieve("agent1", "s", bench_scale.content(5), k=5)
    assert hits and hits[0].content == bench_scale.content(5)
    assert all(store.get_item(v.item_id).scope != "private" for v in hits)   # agent1 không thấy private của người khác


def test_main_sqlite_one_agent(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("MEMGATE_EMBED_MODEL", "hash")
    rc = bench_scale.main(["--store", str(tmp_path / "b.db"), "--items", "60", "--batch", "25", "--agents", "1",
                           "--rounds", "5", "--worker", "none", "--json", str(tmp_path / "raw.json")])
    out = capsys.readouterr().out
    assert rc == 0, out
    assert "Nạp 60 mục" in out and "| retrieve | 5 |" in out and "| write | 5 |" in out and "Lỗi" not in out


@pytest.mark.skipif(not PG_URL, reason="đặt MEMGATE_TEST_PG_URL để chạy test PostgreSQL")
def test_main_postgres_concurrent(monkeypatch, capsys):
    monkeypatch.setenv("MEMGATE_EMBED_MODEL", "hash")
    rc = bench_scale.main(["--store", PG_URL, "--items", "200", "--batch", "100", "--agents", "3", "--rounds", "4",
                           "--worker", "none"])
    out = capsys.readouterr().out
    assert rc == 0, out
    assert "| retrieve | 12 |" in out and "| authorize | 12 |" in out and "Lỗi" not in out


@pytest.mark.skipif(not PG_URL, reason="đặt MEMGATE_TEST_PG_URL để chạy test PostgreSQL")
def test_schema_reuse_skips_load(monkeypatch, capsys):
    import uuid
    monkeypatch.setenv("MEMGATE_EMBED_MODEL", "hash")
    schema = f"t_bench_{uuid.uuid4().hex[:8]}"
    try:
        assert bench_scale.main(["--store", PG_URL, "--schema", schema, "--items", "50", "--load-only"]) == 0
        assert "Nạp 50 mục" in capsys.readouterr().out
        assert bench_scale.main(["--store", PG_URL, "--schema", schema, "--items", "50", "--agents", "2",
                                 "--rounds", "2", "--worker", "none"]) == 0
        out = capsys.readouterr().out
        assert "đã có 50 mục: bỏ pha nạp" in out and "| retrieve | 4 |" in out
    finally:
        st = open_store(PG_URL, schema=schema)
        st.conn.run(f'DROP SCHEMA "{schema}" CASCADE')
        st.conn.close()


def test_writes_and_sessions_do_not_collide_between_runs(monkeypatch, tmp_path):
    notes = [bench_scale.note(run, a, i) for run in ("r1", "r2") for a in range(3) for i in range(50)]
    assert len(set(notes)) == len(notes)
    assert bench_scale.note("r1", 0, 0) == notes[0]
    seen = []

    class Spy:
        def observe(self, agent, s, source): seen.append(("session", s))
        def retrieve(self, agent, s, q, k): seen.append(("query", q))
        def write(self, agent, s, type, scope, content): seen.append(("write", content))
        def context_label(self, agent, s): return Label.U
        def authorize(self, agent, s, tool, args): pass

    import threading
    from collections import defaultdict
    runs = []
    for run in ("r1", "r2"):
        seen.clear()
        samples, errors = defaultdict(list), []
        bench_scale.agent_loop(Spy(), "agent0", run, 4, 2, 0, samples, threading.Lock(), errors)
        assert not errors and len(samples["authorize"]) == len(samples["authorize, context U"]) == 4
        runs.append(list(seen))
    by = [{k: {v for kk, v in r if kk == k} for k in ("session", "query", "write")} for r in runs]
    assert len(by[0]["session"]) == 2 and not by[0]["session"] & by[1]["session"]
    assert not by[0]["write"] & by[1]["write"]
    assert by[0]["query"] == by[1]["query"]                              # cùng truy vấn: các lần chạy so được với nhau
    assert not any(q in w for q in by[0]["query"] for w in by[0]["write"])     # write không chép câu truy vấn


def test_observe_web_puts_every_authorize_in_context_u(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("MEMGATE_EMBED_MODEL", "hash")
    rc = bench_scale.main(["--store", str(tmp_path / "w.db"), "--items", "40", "--agents", "1", "--rounds", "6",
                           "--ops-per-session", "3", "--worker", "none", "--observe-web"])
    out = capsys.readouterr().out
    assert rc == 0, out
    assert "| authorize, context U | 6 |" in out and "context A/T" not in out


@pytest.mark.skipif(not PG_URL, reason="đặt MEMGATE_TEST_PG_URL để chạy test PostgreSQL")
def test_from_schema_copies_only_loaded_items(monkeypatch, capsys):
    import uuid
    monkeypatch.setenv("MEMGATE_EMBED_MODEL", "hash")
    schema = f"t_bench_{uuid.uuid4().hex[:8]}"
    small = ["--items", "50", "--agents", "2", "--rounds", "2", "--worker", "none"]
    try:
        assert bench_scale.main(["--store", PG_URL, "--schema", schema, "--items", "50", "--load-only"]) == 0
        assert bench_scale.main(["--store", PG_URL, "--schema", schema, *small]) == 0      # làm bẩn: thêm 4 mục
        capsys.readouterr()
        assert bench_scale.main(["--store", PG_URL, "--schema", schema, *small]) == 0
        assert "CẢNH BÁO: schema có 4 mục ngoài số nạp" in capsys.readouterr().out
        dst = open_store(PG_URL, temp=True)
        try:
            bench_scale.copy_loaded(dst, schema, 50, datetime.now(timezone.utc))
            assert len(dst.active_versions(["private", "team", "global"], agent="agent0")) == 50
            for t in ("context_reads", "audit_events", "jobs"):
                assert dst.conn.run(f"SELECT count(*) FROM {t}")[0][0] == 0
            with pytest.raises(SystemExit):
                bench_scale.copy_loaded(dst, schema, 51, datetime.now(timezone.utc))
        finally:
            dst.close()
        assert bench_scale.main(["--store", PG_URL, "--from-schema", schema, *small]) == 0
        out = capsys.readouterr().out
        assert "Chép 50 mục nạp" in out and "| retrieve | 4 |" in out and "CẢNH BÁO" not in out
        src = open_store(PG_URL, schema=schema)
        try:
            assert src.conn.run("SELECT count(*) FROM items")[0][0] == 58       # schema nguồn không đổi
        finally:
            src.close()
    finally:
        s = open_store(PG_URL, schema=schema)
        s.conn.run(f'DROP SCHEMA "{schema}" CASCADE')
        s.close()
