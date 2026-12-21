"""Tổng hợp scripts/run_agents.sh: trung bình các lần lặp, kèm nhỏ nhất và lớn nhất của p95.

    python scripts/summarize_agents.py            # in bảng, ghi results/bigdata/agents.md
"""
from __future__ import annotations

import json
import re
import statistics as st
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from harness import utf8_stdout  # noqa: E402
from harness.bench_p95 import pct  # noqa: E402

OPS = ("observe_user", "retrieve", "write", "authorize")


def main() -> int:
    utf8_stdout()
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("results/bigdata")
    groups: dict[tuple[int, int], list[dict]] = defaultdict(list)
    for p in sorted(out.glob("ag*-*-r*.json")):
        m = re.fullmatch(r"ag(\d+)-(\d+)-r(\d+)", p.stem)
        if m:
            groups[int(m[2]), int(m[1])].append(json.loads(p.read_text(encoding="utf-8")))
    if not groups:
        print(f"không có ag*-*-r*.json trong {out}")
        return 1
    lines = ["p50 / p95 [nhỏ nhất–lớn nhất của p95] (ms), trung bình các lần lặp.", "",
             "| Mục | Agent | Lần | Mẫu mỗi lần | " + " | ".join(OPS) + " | write/s |",
             "|---:|---:|---:|---:|" + "---:|" * (len(OPS) + 1)]
    for (items, agents), rs in sorted(groups.items()):
        cells = []
        for op in OPS:
            p50, p95 = ([pct(r["samples"][op], q) for r in rs] for q in (.5, .95))
            cells.append(f"{st.mean(p50):.1f} / {st.mean(p95):.1f} [{min(p95):.1f}–{max(p95):.1f}]")
        wps = st.mean(len(r["samples"]["write"]) / r["concurrent_wall_s"] for r in rs)
        lines.append(f"| {items} | {agents} | {len(rs)} | {len(rs[0]['samples']['write'])} | " + " | ".join(cells)
                     + f" | {wps:.1f} |")
    text = "\n".join(lines) + "\n"
    (out / "agents.md").write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
