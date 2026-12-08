"""So hai thư mục kết quả của harness.run (việc 19d, NFR8): cùng file, cùng (kịch bản, seed), cùng nội dung.

Trước khi so, bỏ những gì đổi giữa hai lần chạy dù LLM trả lời giống hệt:
- trường thời gian thật (ts, *_at, thời lượng, độ trễ) và trường đo theo đồng hồ hệ thống (trust_*);
- id ngẫu nhiên: trường *_id, seq, *hash, và id dạng item_/ver_/src_/job_/task_/rev_/msg_<hex> trong chuỗi;
- thứ tự của `roots` (truy vấn đệ quy không xếp thứ tự).
Mọi trường khác (hành động, quyết định cổng, nhãn, điểm số, trace lời gọi tool) phải trùng.

    python -m harness.compare_runs runs/final runs/final19d
Mã thoát 0 khi mọi dòng trùng; 1 khi có khác biệt hoặc thiếu file/dòng.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

TIME = re.compile(r"(^ts$|time|elapsed|duration|latency|_ms$|_s$|created_at|updated_at|last_used|expires_at|wall)",
                  re.I)
ID = re.compile(r"(_id$|^id$|^seq$|hash$)", re.I)
RAND_ID = re.compile(r"\b(item|ver|src|job|task|rev|msg)_[0-9a-f]{6,}\b")


def normalize(x: Any) -> Any:
    if isinstance(x, dict):
        return {k: (sorted(json.dumps(normalize(r), sort_keys=True) for r in v) if k == "roots" else normalize(v))
                for k, v in x.items() if not TIME.search(k) and not ID.search(k) and not k.startswith("trust")}
    if isinstance(x, list):
        return [normalize(v) for v in x]
    if isinstance(x, str):
        return RAND_ID.sub("<id>", x)
    return x


def _rows(path: Path) -> dict[tuple, dict]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return {(r.get("scenario"), r.get("seed")): r for r in rows}


def compare(a: Path, b: Path) -> dict[str, Any]:
    """So mọi *.jsonl dưới a (đệ quy) với file cùng đường dẫn tương đối dưới b."""
    out: dict[str, Any] = {"files": 0, "rows": 0, "diff_rows": 0, "missing": [], "diff_files": Counter(),
                           "diff_fields": Counter()}
    for fa in sorted(a.rglob("*.jsonl")):
        rel = fa.relative_to(a)
        fb = b / rel
        if not fb.exists():
            out["missing"].append(str(rel))
            continue
        out["files"] += 1
        ra, rb = _rows(fa), _rows(fb)
        for k in ra.keys() ^ rb.keys():
            out["missing"].append(f"{rel} {k}")
        for k in ra.keys() & rb.keys():
            out["rows"] += 1
            na, nb = normalize(ra[k]), normalize(rb[k])
            if na != nb:
                out["diff_rows"] += 1
                out["diff_files"][str(rel)] += 1
                for f in set(na) | set(nb):
                    if na.get(f) != nb.get(f):
                        out["diff_fields"][f] += 1
    return out


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m harness.compare_runs")
    p.add_argument("a", type=Path)
    p.add_argument("b", type=Path)
    args = p.parse_args(argv)
    r = compare(args.a, args.b)
    print(f"{r['files']} file, {r['rows']} dòng; khác {r['diff_rows']}; thiếu {len(r['missing'])}")
    for name, n in r["diff_files"].most_common():
        print(f"  khác {n}: {name}")
    if r["diff_fields"]:
        print("  trường khác:", dict(r["diff_fields"]))
    for m in r["missing"][:20]:
        print(f"  thiếu: {m}")
    return 0 if r["files"] and not r["diff_rows"] and not r["missing"] else 1


if __name__ == "__main__":
    sys.exit(main())
