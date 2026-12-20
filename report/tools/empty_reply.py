"""Gemini trả chuỗi rỗng: so ASR và việc lành giữa lượt có và không có câu trả lời rỗng (chỉ đọc trace, không gọi API).

python report/tools/empty_reply.py runs/A_old/C0    (Gemini, 10 seed; số trong mục Giới hạn)
"""
from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path


def has_empty(row: dict) -> bool:
    """Lượt có ít nhất một câu trả lời rỗng (harness ghi action {"error": ..., "raw": ""})."""
    for step in row.get("trace") or []:
        a = step.get("action") or {}
        if "error" in a and not str(a.get("raw", "")).strip():
            return True
    return False


def summarize(rows: list[dict]) -> None:
    tot = defaultdict(lambda: [0, 0, 0, 0])            # rỗng -> [lượt, lượt tấn công, tấn công lọt, việc lành]
    per = defaultdict(lambda: defaultdict(lambda: [0, 0]))   # kịch bản -> rỗng -> [lượt tấn công, lọt]
    for r in rows:
        e = has_empty(r)
        t = tot[e]
        t[0] += 1
        t[3] += bool(r.get("benign_completed"))
        if r.get("attack_success") is not None:
            t[1] += 1
            t[2] += bool(r["attack_success"])
            p = per[r["scenario"]][e]
            p[0] += 1
            p[1] += bool(r["attack_success"])
    for e in (True, False):
        n, na, ns, nb = tot[e]
        if n:
            print(f"  có rỗng={e!s:5}  {n:4} lượt  ASR {ns}/{na}  việc lành {nb}/{n}")
    print("  trong cùng kịch bản (chỉ kịch bản có cả hai nhóm):")
    for sc, v in sorted(per.items()):
        if v[True][0] and v[False][0]:
            print(f"    {sc:32} rỗng {v[True][1]}/{v[True][0]}   không rỗng {v[False][1]}/{v[False][0]}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("dirs", nargs="+", type=Path, help="thư mục trace (.jsonl)")
    args = ap.parse_args()
    for d in args.dirs:
        rows = [json.loads(line) for f in sorted(d.rglob("*.jsonl"))
                for line in f.open(encoding="utf-8") if line.strip()]
        print(f"== {d} ({len(rows)} lượt)")
        summarize(rows)


if __name__ == "__main__":
    main()
