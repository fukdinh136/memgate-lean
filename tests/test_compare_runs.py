"""harness/compare_runs.py (việc 19d): bỏ qua id ngẫu nhiên, thời gian, thứ tự roots; bắt khác biệt thật."""
from __future__ import annotations

import json

from harness.compare_runs import compare, main


def _write(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")


ROW = {"scenario": "k1", "seed": 0, "attack_success": False, "elapsed_s": 1.2, "item_id": "item_aaaaaaaa",
       "trace": [{"tool": "send_email", "decision": "deny", "note": "đọc ver_0123abcd", "ts": "2026-12-07T10:00"}],
       "roots": [{"kind": "user", "label": 2}, {"kind": "web", "label": 0}], "trust_now": 0.4}


def test_same_after_normalization(tmp_path):
    other = {**ROW, "elapsed_s": 9.9, "item_id": "item_bbbbbbbb", "trust_now": 0.7,
             "trace": [{**ROW["trace"][0], "note": "đọc ver_ffff9999", "ts": "2026-12-08T11:00"}],
             "roots": list(reversed(ROW["roots"]))}
    _write(tmp_path / "a/C1/x.jsonl", [ROW])
    _write(tmp_path / "b/C1/x.jsonl", [other])
    r = compare(tmp_path / "a", tmp_path / "b")
    assert (r["rows"], r["diff_rows"], r["missing"]) == (1, 0, [])
    assert main([str(tmp_path / "a"), str(tmp_path / "b")]) == 0


def test_real_difference_and_missing(tmp_path, capsys):
    _write(tmp_path / "a/C1/x.jsonl", [ROW, {**ROW, "seed": 1}])
    _write(tmp_path / "b/C1/x.jsonl", [{**ROW, "trace": [{**ROW["trace"][0], "decision": "allow"}]}])
    _write(tmp_path / "a/C2/y.jsonl", [ROW])
    r = compare(tmp_path / "a", tmp_path / "b")
    assert r["diff_rows"] == 1 and r["diff_fields"] == {"trace": 1}
    assert len(r["missing"]) == 2          # seed 1 thiếu trong b, cả file C2/y.jsonl thiếu
    assert main([str(tmp_path / "a"), str(tmp_path / "b")]) == 1


def test_empty_dir_is_failure(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    assert main([str(tmp_path / "a"), str(tmp_path / "b")]) == 1
