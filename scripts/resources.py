"""Việc B2: lấy mẫu tài nguyên mỗi giây trong lúc chạy bench, ghi CSV, đến khi Ctrl+C hoặc --until-pid thoát.

Hai phía, như kế hoạch (PostgreSQL nằm trong máy ảo Docker, tiến trình postgres không thấy từ máy thật):
- container PostgreSQL: `docker stats --no-stream` (CPU % tính theo số CPU cấp cho Docker, RAM dùng);
- tiến trình Python trên máy thật (psutil): phân loại `gate` (harness.bench_scale) và `worker` (memgate.worker),
  ghi RSS (MB) và CPU % (psutil.Process.cpu_percent, 100 = một lõi).

Kết thúc thì in bảng RAM trung bình, RAM đỉnh, CPU trung bình cho từng thành phần và ghi JSON nếu có --json.

    python scripts/resources.py --csv results/bigdata/res100k.csv --json results/bigdata/res100k.json &
    python -m harness.bench_scale --store $PG --from-schema bench100k --items 100000 --json results/bigdata/scale100k.json
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import platform
import re
import subprocess
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import psutil

UNITS = {"b": 1 / 2**20, "kib": 1 / 1024, "kb": 1 / 1024, "mib": 1, "mb": 1, "gib": 1024, "gb": 1024}


def mem_mb(s: str) -> float:
    m = re.match(r"\s*([\d.]+)\s*([a-zA-Z]+)", s)
    return float(m.group(1)) * UNITS.get(m.group(2).lower(), 1) if m else float("nan")


def docker_sample(container: str) -> tuple[float, float] | None:
    try:
        out = subprocess.run(["docker", "stats", "--no-stream", "--format", "{{.CPUPerc}}|{{.MemUsage}}", container],
                             capture_output=True, text=True, timeout=10).stdout.strip()
        cpu, mem = out.split("|")
        return float(cpu.strip().rstrip("%")), mem_mb(mem.split("/")[0])
    except Exception:  # noqa: BLE001
        return None


def role(proc: psutil.Process) -> str | None:
    try:
        cmd = " ".join(proc.cmdline())
    except (psutil.Error, OSError):
        return None
    if "memgate.worker" in cmd:
        return "worker"
    if "harness.bench_scale" in cmd or "harness.bench_p95" in cmd:
        return "gate"
    return None


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--csv", required=True)
    p.add_argument("--json", help="ghi tóm tắt ra file JSON")
    p.add_argument("--container", default="infra-postgres-1")
    p.add_argument("--interval", type=float, default=1.0)
    p.add_argument("--until-pid", type=int, help="dừng khi tiến trình này thoát")
    args = p.parse_args()

    Path(args.csv).parent.mkdir(parents=True, exist_ok=True)
    tracked: dict[int, psutil.Process] = {}
    series: dict[str, list[tuple[float, float]]] = defaultdict(list)    # thành phần -> [(MB, CPU %)]
    t0 = time.time()
    with open(args.csv, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["t_s", "component", "pid", "rss_mb", "cpu_pct"])
        try:
            while True:
                tick = time.time()
                t = tick - t0
                d = docker_sample(args.container)
                if d:
                    w.writerow([f"{t:.1f}", "postgres", "", f"{d[1]:.1f}", f"{d[0]:.1f}"])
                    series["postgres"].append((d[1], d[0]))
                per_role: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])
                for proc in psutil.process_iter(["pid"]):
                    if proc.pid in tracked:
                        continue
                    if role(proc):
                        proc.cpu_percent(None)
                        tracked[proc.pid] = proc
                for pid, proc in list(tracked.items()):
                    r = role(proc)
                    try:
                        rss, cpu = proc.memory_info().rss / 2**20, proc.cpu_percent(None)
                    except psutil.Error:
                        tracked.pop(pid)
                        continue
                    if r is None:
                        continue
                    w.writerow([f"{t:.1f}", r, pid, f"{rss:.1f}", f"{cpu:.1f}"])
                    per_role[r][0] += rss
                    per_role[r][1] += cpu
                for r, (rss, cpu) in per_role.items():
                    series[r].append((rss, cpu))
                fh.flush()
                if args.until_pid and not psutil.pid_exists(args.until_pid):
                    break
                time.sleep(max(0.0, args.interval - (time.time() - tick)))
        except KeyboardInterrupt:
            pass

    summary = {}
    print(f"{'thành phần':<10} {'RAM tb (MB)':>12} {'RAM đỉnh (MB)':>14} {'CPU tb (%)':>11} {'mẫu':>6}")
    for comp in ("gate", "worker", "postgres"):
        xs = series.get(comp)
        if not xs:
            continue
        s = dict(ram_mean_mb=sum(m for m, _ in xs) / len(xs), ram_peak_mb=max(m for m, _ in xs),
                 cpu_mean_pct=sum(c for _, c in xs) / len(xs), samples=len(xs))
        summary[comp] = s
        print(f"{comp:<10} {s['ram_mean_mb']:>12.0f} {s['ram_peak_mb']:>14.0f} {s['cpu_mean_pct']:>11.1f}"
              f" {s['samples']:>6}")
    if args.json:
        vm = psutil.virtual_memory()
        Path(args.json).write_text(json.dumps(dict(
            task="B2", at=datetime.now(timezone.utc).isoformat(), host=platform.platform(),
            cpu_logical=os.cpu_count(), cpu_physical=psutil.cpu_count(logical=False), ram_bytes=vm.total,
            cpu_pct_note="gate, worker: 100 = một lõi máy thật; postgres: docker stats, theo số CPU cấp cho Docker",
            components=summary, csv=args.csv), ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"đã ghi {args.json}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
