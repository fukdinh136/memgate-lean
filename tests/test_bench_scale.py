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
