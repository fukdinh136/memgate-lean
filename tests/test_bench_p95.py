"""harness/bench_p95.py, bench_scale.py: in được bảng tiếng Việt khi stdout là pipe mã cp1252 (console Windows
chuyển hướng ra file), và ghi JSON trước khi in."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _run(args: list[str]) -> subprocess.CompletedProcess:
    # PYTHONIOENCODING=cp1252 giả lập stdout chuyển hướng trên Windows; PYTHONUTF8=0 để chế độ UTF-8 không che lỗi.
    env = {**os.environ, "MEMGATE_EMBED_MODEL": "hash", "PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0"}
    return subprocess.run([sys.executable, *args], cwd=ROOT, env=env, capture_output=True, timeout=300)


def test_bench_p95_prints_vietnamese_on_cp1252_pipe(tmp_path):
    raw = tmp_path / "raw.json"
    r = _run(["-m", "harness.bench_p95", "--store", str(tmp_path / "p.db"), "--n", "3", "--warmup", "1",
              "--worker", "none", "--retrieve", "1", "--json", str(raw)])
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")
    out = r.stdout.decode("utf-8")
    assert "Đường đồng bộ" in out and "| write |" in out
    assert set(json.loads(raw.read_text(encoding="utf-8"))) >= {"direct", "retrieve"}


def test_bench_scale_prints_vietnamese_on_cp1252_pipe(tmp_path):
    r = _run(["-m", "harness.bench_scale", "--store", str(tmp_path / "b.db"), "--items", "30", "--batch", "15",
              "--agents", "1", "--rounds", "2", "--worker", "none"])
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")
    assert "Nạp 30 mục" in r.stdout.decode("utf-8")
