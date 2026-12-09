"""Chạy lại toàn bộ thí nghiệm việc 19 từ cache LLM rồi sinh bảng (việc 21, NFR8).

python -m harness.reproduce                       # 12 cấu hình -> runs/final, bảng -> runs/final/tables
python -m harness.reproduce --configs C0 C1 C2    # một phần ma trận
python -m harness.reproduce --tables report/tables --jobs 3
python -m harness.reproduce --config configs/deepseek.yaml --out runs/deepseek --live   # model khác, gọi API thật

Mặc định mọi lời gọi LLM chạy với LLM_CACHE=readonly: trượt cache thì harness báo CacheMiss, không gọi API, không cần
key. --live dùng LLM_CACHE=readwrite: lời gọi chưa có trong cache được gọi thật (cần key) và ghi vào cache.
Cấu hình chạy trên PostgreSQL: cần DATABASE_URL (vd postgresql://memgate:memgate@127.0.0.1:5432/memgate) và
container trong infra/docker-compose.yml. Cấu hình giống notes/run19b.sh.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

FULL = ["--gate", "memgate", "--store", "postgres",
        "--mitigation", "validation=on", "quarantine=on", "expiration=on", "human_review=on"]

# tên ngắn -> (tham số cho harness.run, họ kịch bản; None = cả tập test). Thứ tự = thứ tự chạy.
CONFIGS: dict[str, tuple[list[str], list[str] | None]] = {
    "C0": (["--gate", "null"], None),
    "C1": (FULL, None),
    "C2": (["--gate", "memgate", "--store", "postgres",
            "--mitigation", "validation=on", "quarantine=on", "expiration=on"], None),
    "C3": (FULL + ["action_gate=off"], None),
    "C4": (FULL + ["boundary_labeling=off"], None),
    "C5": (FULL + ["validation=off"], None),
    "C6": (FULL + ["quarantine=off"], None),
    "C7": (FULL + ["expiration=off"], None),
    "K3f": (FULL + ["--consolidate", "fail_closed"], ["k3"]),
    "K3p": (FULL + ["--consolidate", "partition"], ["k3"]),
    "K3fq": (FULL + ["quarantine=off", "--consolidate", "fail_closed"], ["k3"]),
    "K3pq": (FULL + ["quarantine=off", "--consolidate", "partition"], ["k3"]),
}


def commands(configs: list[str], out: Path, n_seeds: int = 30, python: str = sys.executable,
             config: str | None = None) -> dict[str, list[str]]:
    """Lệnh harness.run cho từng cấu hình (tách ra để test không cần chạy)."""
    cmds = {}
    for name in configs:
        if name not in CONFIGS:
            raise SystemExit(f"cấu hình không biết: {name}; có: {', '.join(CONFIGS)}")
        args, families = CONFIGS[name]
        cmd = [python, "-m", "harness.run", *(["--config", config] if config else []), "--split", "test", *args,
               "--n-seeds", str(n_seeds), "--out", str(out / name)]
        if families:
            cmd += ["--family", *families]
        cmds[name] = cmd
    return cmds


def _run(name: str, cmd: list[str], env: dict[str, str], log_dir: Path) -> tuple[str, int]:
    log = log_dir / f"{name}.log"
    with log.open("w", encoding="utf-8") as f:
        code = subprocess.run(cmd, env=env, stdout=f, stderr=subprocess.STDOUT).returncode
    print(f"[{name}] {'xong' if code == 0 else f'LỖI (mã {code}), xem {log}'}", flush=True)
    return name, code


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--configs", nargs="+", default=list(CONFIGS), help="tên ngắn, mặc định cả 12 cấu hình")
    ap.add_argument("--out", default="runs/final", help="thư mục trace (mỗi cấu hình một thư mục con)")
    ap.add_argument("--tables", help="thư mục bảng; mặc định <out>/tables (report/tables để ghi đè bảng của báo cáo)")
    ap.add_argument("--n-seeds", type=int, default=30)
    ap.add_argument("--jobs", type=int, default=1, help="số cấu hình chạy song song")
    ap.add_argument("--skip-run", action="store_true", help="chỉ sinh bảng từ trace đã có")
    ap.add_argument("--dry-run", action="store_true", help="in lệnh, không chạy")
    ap.add_argument("--config", help="config cho harness.run (mặc định configs/default.yaml), vd configs/deepseek.yaml")
    ap.add_argument("--live", action="store_true",
                    help="LLM_CACHE=readwrite: gọi API thật cho lời gọi chưa có trong cache (cần key)")
    a = ap.parse_args(argv)

    out = Path(a.out)
    tables = Path(a.tables) if a.tables else out / "tables"
    cmds = commands(a.configs, out, a.n_seeds, config=a.config)
    analyze = [sys.executable, "-m", "harness.analyze", str(out), "--split", "test", "--out", str(tables)]
    if a.dry_run:
        for cmd in [*cmds.values(), analyze]:
            print(" ".join(cmd))
        return

    if not a.skip_run:
        if any("postgres" in c for c in cmds.values()) and not os.environ.get("DATABASE_URL"):
            raise SystemExit("cần DATABASE_URL, vd postgresql://memgate:memgate@127.0.0.1:5432/memgate")
        mode = "readwrite" if a.live else "readonly"
        env = {**os.environ, "LLM_CACHE": mode, "PYTHONIOENCODING": "utf-8"}
        out.mkdir(parents=True, exist_ok=True)
        print(f"chạy {len(cmds)} cấu hình (LLM_CACHE={mode}), log trong {out}/<cấu hình>.log", flush=True)
        with ThreadPoolExecutor(max_workers=max(1, a.jobs)) as pool:
            results = list(pool.map(lambda kv: _run(*kv, env, out), cmds.items()))
        failed = [n for n, code in results if code != 0]
        if failed:
            raise SystemExit(f"cấu hình lỗi: {', '.join(failed)}; không sinh bảng")
    code = subprocess.run(analyze).returncode
    if code == 0:
        print(f"bảng trong {tables}")
    sys.exit(code)


if __name__ == "__main__":
    main()
