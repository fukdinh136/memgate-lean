"""Việc C2: xả hàng đợi job của một schema bằng N tiến trình worker, ghi đường cong hàng đợi ra CSV.

Mở N tiến trình `python -m memgate.worker --store ... --schema S --once --threads 1 --normal-priority --config C`.
Cứ --interval giây ghi một dòng CSV: thời điểm (giây từ lúc mở tiến trình), số job queued, số job done, số job
failed, % CPU máy (psutil, nếu có). Hàng đợi dùng FOR UPDATE SKIP LOCKED nên các worker không nhận trùng job.

Mỗi worker là tiến trình mới và tự nạp model, nên thông lượng tính từ mẫu đầu tiên có job done mới đến mẫu đầu tiên
queued về 0, không tính từ lúc mở tiến trình. Trước mỗi lần đo phải dựng lại schema (DROP SCHEMA ... CASCADE rồi
chạy lại bench_scale), vì chạy lại trên schema cũ thì job embed bỏ qua bước tính (embedding đã lưu).

    python scripts/drain.py --store $PG --schema wq4 --workers 4 --csv results/bigdata/wq4-drain.csv \
        --json results/bigdata/wq4-drain.json
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import platform
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote, urlparse

ROOT = Path(__file__).resolve().parents[1]


def connect(url: str, schema: str):
    import pg8000.native
    u = urlparse(url)
    conn = pg8000.native.Connection(user=unquote(u.username or ""), password=unquote(u.password or ""),
                                    host=u.hostname or "127.0.0.1", port=u.port or 5432,
                                    database=(u.path or "/").lstrip("/") or None)
    conn.run(f'SET search_path TO "{schema}", public')
    return conn


def counts(conn) -> dict[str, int]:
    out = {"queued": 0, "done": 0, "failed": 0}
    for status, n in conn.run("SELECT status, count(*) FROM jobs GROUP BY status"):
        out[status] = int(n)
    return out


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--store", required=True, help="postgresql://...")
    p.add_argument("--schema", required=True)
    p.add_argument("--workers", type=int, required=True)
    p.add_argument("--config", default=str(ROOT / "configs/default.yaml"), help="config cho worker (NLI, ...)")
    p.add_argument("--threads", type=int, default=1, help="số luồng onnxruntime mỗi worker")
    p.add_argument("--interval", type=float, default=2.0, help="giây giữa hai mẫu")
    p.add_argument("--timeout", type=float, default=4 * 3600, help="giây tối đa, quá thì dừng các worker")
    p.add_argument("--csv", required=True)
    p.add_argument("--json", help="ghi tóm tắt ra file JSON")
    p.add_argument("--log-dir", help="thư mục ghi stdout/stderr từng worker (mặc định cạnh file CSV)")
    args = p.parse_args()

    try:
        import psutil
    except ImportError:
        psutil = None
    conn = connect(args.store, args.schema)
    start_counts = counts(conn)
    if start_counts["queued"] == 0:
        print(f"schema {args.schema} không còn job queued", flush=True)
        return 1
    log_dir = Path(args.log_dir) if args.log_dir else Path(args.csv).parent
    log_dir.mkdir(parents=True, exist_ok=True)
    Path(args.csv).parent.mkdir(parents=True, exist_ok=True)

    cmd = [sys.executable, "-m", "memgate.worker", "--store", args.store, "--schema", args.schema, "--once",
           "--threads", str(args.threads), "--normal-priority", "--config", args.config]
    stem = Path(args.csv).stem
    logs, procs = [], []
    t0 = time.perf_counter()
    for i in range(args.workers):
        f = open(log_dir / f"{stem}-worker{i}.log", "w", encoding="utf-8")
        logs.append(f)
        procs.append(subprocess.Popen(cmd, cwd=ROOT, stdout=f, stderr=subprocess.STDOUT, env=os.environ.copy()))
    print(f"schema {args.schema}: {start_counts['queued']} job queued, {args.workers} worker", flush=True)
    if psutil:
        psutil.cpu_percent(None)

    samples: list[dict] = []
    with open(args.csv, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["t_s", "queued", "done", "failed", "cpu_pct"])
        while True:
            time.sleep(args.interval)
            c = counts(conn)
            t = time.perf_counter() - t0
            cpu = psutil.cpu_percent(None) if psutil else ""
            samples.append(dict(t=t, cpu=cpu, **c))
            w.writerow([f"{t:.1f}", c["queued"], c["done"], c["failed"], cpu])
            fh.flush()
            alive = [pr for pr in procs if pr.poll() is None]
            print(f"  {t:7.1f} s  queued {c['queued']:6d}  done {c['done']:6d}  failed {c['failed']:4d}"
                  f"  cpu {cpu}%  worker sống {len(alive)}", flush=True)
            if not alive:
                break
            if t > args.timeout:
                for pr in alive:
                    pr.terminate()
                print("quá --timeout, đã dừng worker", flush=True)
                break
    for f in logs:
        f.close()
    rcs = [pr.wait() for pr in procs]

    done0 = start_counts["done"]
    first = next((s for s in samples if s["done"] > done0), None)
    empty = next((s for s in samples if s["queued"] == 0), None)
    processed = samples[-1]["done"] + samples[-1]["failed"] - done0 - start_counts["failed"]
    drain_s = (empty["t"] - first["t"]) if first and empty and empty["t"] > first["t"] else None
    jobs_in_window = (empty["done"] - first["done"]) if drain_s else None
    cpus = [s["cpu"] for s in samples if first and empty and first["t"] <= s["t"] <= empty["t"] and s["cpu"] != ""]
    summary = dict(task="C2", schema=args.schema, workers=args.workers, threads=args.threads, config=args.config,
                   at=datetime.now(timezone.utc).isoformat(), host=platform.platform(),
                   cpu_count=os.cpu_count(), start=start_counts, end={k: samples[-1][k] for k in start_counts},
                   processed=processed, worker_exit_codes=rcs,
                   t_first_done_s=first["t"] if first else None, t_empty_s=empty["t"] if empty else None,
                   drain_s=drain_s, jobs_per_s=(jobs_in_window / drain_s) if drain_s else None,
                   cpu_mean_pct=(sum(cpus) / len(cpus)) if cpus else None, total_s=samples[-1]["t"],
                   csv=args.csv)
    print(json.dumps({k: summary[k] for k in ("processed", "drain_s", "jobs_per_s", "cpu_mean_pct",
                                              "worker_exit_codes")}, ensure_ascii=False), flush=True)
    if args.json:
        Path(args.json).write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"đã ghi {args.json}", flush=True)
    return 0 if all(rc == 0 for rc in rcs) and empty else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
