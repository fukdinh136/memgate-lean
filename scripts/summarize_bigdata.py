"""Gom JSON trong results/bigdata/ thành các bảng Markdown cho VI-G (B, C, D) và đồ thị hàng đợi của việc C.

    python scripts/summarize_bigdata.py            # in bảng, ghi results/bigdata/summary.md và wq_drain.png
"""
from __future__ import annotations

import csv
import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "results/bigdata"


def load(name: str):
    p = OUT / name
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def fmt(x, nd=1):
    if x is None:
        return "–"
    return f"{x:,.{nd}f}".replace(",", " ")


def table_c() -> list[str]:
    runs = defaultdict(list)
    for p in sorted(OUT.glob("wq*-r*-drain.json")):
        d = json.loads(p.read_text(encoding="utf-8"))
        runs[d["workers"]].append(d)
    if not runs:
        return []
    lines = ["## C: xả hàng đợi theo số worker", "",
             "| Số worker | Lần | Job | Thời gian xả (s) | Job/s | Tăng tốc so với 1 worker | CPU máy (%) |",
             "|---:|---:|---:|---:|---:|---:|---:|"]
    base = None
    for n in sorted(runs):
        rs = runs[n]
        drains = [r["drain_s"] for r in rs if r["drain_s"]]
        rates = [r["jobs_per_s"] for r in rs if r["jobs_per_s"]]
        cpus = [r["cpu_mean_pct"] for r in rs if r["cpu_mean_pct"] is not None]
        rate = statistics.mean(rates) if rates else None
        if n == 1:
            base = rate
        speed = (rate / base) if (rate and base) else None
        lines.append(f"| {n} | {len(rs)} | {rs[0]['start']['queued']} | {fmt(statistics.mean(drains) if drains else None)}"
                     f" | {fmt(rate, 2)} | {fmt(speed, 2)}× | {fmt(statistics.mean(cpus) if cpus else None)} |")
    lines += ["", "Thời gian xả tính từ mẫu đầu tiên có job done đến khi queued = 0 (bỏ thời gian nạp model);"
              " giá trị là trung bình các lần. CPU máy: psutil, 100% = mọi lõi máy thật.", ""]
    return lines


def plot_c() -> str | None:
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return None
    files = sorted(OUT.glob("wq*-r1-drain.csv"))
    if not files:
        return None
    fig, ax = plt.subplots(figsize=(6, 3.5))
    for p in sorted(files, key=lambda q: int(q.name[2:].split("-")[0])):
        rows = list(csv.DictReader(p.open(encoding="utf-8")))
        ax.plot([float(r["t_s"]) for r in rows], [int(r["queued"]) for r in rows],
                label=f"{p.name[2:].split('-')[0]} worker")
    ax.set_xlabel("thời gian (s)")
    ax.set_ylabel("job còn trong hàng đợi")
    ax.legend()
    ax.grid(alpha=0.3)
    fig.tight_layout()
    out = OUT / "wq_drain.png"
    fig.savefig(out, dpi=150)
    return str(out.relative_to(ROOT))


def table_b() -> list[str]:
    lines = []
    v = load("volume.json")
    if v:
        lines += ["## B1: khối lượng dữ liệu", "", "| Bảng | " + " | ".join(v["schemas"]) + " |",
                  "|---|" + "---:|" * len(v["schemas"])]
        names = list(next(iter(v["schemas"].values()))["rows"])
        for n in names:
            lines.append(f"| {n} | " + " | ".join(f"{s['rows'][n]:,}".replace(",", " ")
                                                  for s in v["schemas"].values()) + " |")
        lines.append("| dung lượng (MB) | " + " | ".join(fmt(s["total_bytes"] / 2**20, 0)
                                                      for s in v["schemas"].values()) + " |")
        lines += ["", f"Database: {v['database_pretty']}."]
        c = v.get("llm_cache")
        if c:
            lines.append(f"Cache LLM: {c['calls']:,} lời gọi, {c['input_tokens']:,} token vào,"
                         f" {c['output_tokens']:,} token ra.".replace(",", " "))
        lines.append("")
    r = load("res100k.json")
    if r:
        names = {"gate": "Tiến trình gate (đường đồng bộ)", "worker": "Worker (embedding, NLI)",
                 "postgres": "PostgreSQL (container)"}
        lines += ["## B2: tài nguyên khi chạy bench 100k", "",
                  "| Thành phần | RAM trung bình (MB) | RAM đỉnh (MB) | CPU trung bình (%) |", "|---|---:|---:|---:|"]
        for k, s in r["components"].items():
            lines.append(f"| {names.get(k, k)} | {fmt(s['ram_mean_mb'], 0)} | {fmt(s['ram_peak_mb'], 0)}"
                         f" | {fmt(s['cpu_mean_pct'])} |")
        lines += ["", "Toàn bộ lần chạy, gồm pha chép 100.000 mục sang schema tạm. " + r["cpu_pct_note"] + ".", ""]
        win = measure_window(ROOT / r["csv"])
        if win:
            lo, hi, stats = win
            lines += [f"### B2, riêng pha đo (10 agent, worker chạy; t = {lo:.0f}–{hi:.0f} s)", "",
                      "| Thành phần | RAM trung bình (MB) | RAM đỉnh (MB) | CPU trung bình (%) |",
                      "|---|---:|---:|---:|"]
            for k in ("gate", "worker", "postgres"):
                if k in stats:
                    m, pk, c = stats[k]
                    lines.append(f"| {names.get(k, k)} | {fmt(m, 0)} | {fmt(pk, 0)} | {fmt(c)} |")
            lines.append("")
    s = load("scale100k.json")
    log = OUT / "scale100k.log"
    if s and log.exists():
        lat = [ln for ln in log.read_text(encoding="utf-8").splitlines() if ln.startswith("|")]
        lines += ["## Độ trễ bench 100k (10 agent × 100 vòng, `--from-schema bench100k`)", ""] + lat + [""]
        tail = [ln for ln in log.read_text(encoding="utf-8").splitlines()
                if ln.startswith(("Thông lượng", "Hàng đợi", "### 10 agent"))]
        lines += tail + [""]
    return lines


def measure_window(path: Path):
    """Khoảng thời gian có worker chạy (pha đo của bench_scale) và RAM tb, RAM đỉnh, CPU tb từng thành phần."""
    if not path.exists():
        return None
    rows = list(csv.DictReader(path.open(encoding="utf-8")))
    wt = [float(r["t_s"]) for r in rows if r["component"] == "worker"]
    if not wt:
        return None
    lo, hi = min(wt), max(wt)
    per = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0]))
    for r in rows:
        t = float(r["t_s"])
        if lo <= t <= hi:
            a = per[r["component"]][r["t_s"]]
            a[0] += float(r["rss_mb"])
            a[1] += float(r["cpu_pct"])
    stats = {}
    for k, d in per.items():
        xs = list(d.values())
        stats[k] = (sum(x[0] for x in xs) / len(xs), max(x[0] for x in xs), sum(x[1] for x in xs) / len(xs))
    return lo, hi, stats


def table_d() -> list[str]:
    lines = []
    for s in ("100k", "10k"):
        d = load(f"hnsw_recall{s}.json")
        if not d:
            continue
        lines += [f"## D1: recall@{d['k']} theo ef_search ({d['schema']}, {d['vectors']:,} vector,"
                  f" {d['n_queries']} truy vấn)".replace(",", " "), "",
                  "| ef_search | Recall@10 | p50 (ms) | p95 (ms) |", "|---|---:|---:|---:|"]
        for row in d["d1"]:
            name = "Chính xác (không index)" if row["ef_search"] == "exact" else (
                f"{row['ef_search']} (mặc định)" if row["ef_search"] == 40 else str(row["ef_search"]))
            lines.append(f"| {name} | {row['recall']:.3f} | {row['p50_ms']:.2f} | {row['p95_ms']:.2f} |")
        c = d["d0"]["cand_rows"]
        lines += ["", f"D0 (pgvector {d['versions']['pgvector']}, iterative_scan mặc định"
                  f" {d['d0'].get('default_iterative_scan')}): câu cand LIMIT 200 trả"
                  f" {c['default']['mean']:.0f} dòng; tắt iterative_scan trả"
                  f" {c.get('iterative_scan_off', {}).get('mean', float('nan')):.0f} dòng.", ""]
    for s in ("10k", "100k", "1m"):
        d = load(f"s{s}.json")
        if d:
            lines.append(f"(D2 {s}: có file s{s}.json)")
    return lines


def main() -> int:
    lines = ["# Số liệu Big Data (máy B)", ""] + table_b() + table_c() + table_d()
    png = plot_c()
    if png:
        lines += [f"Đồ thị hàng đợi: `{png}`", ""]
    text = "\n".join(lines)
    (OUT / "summary.md").write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
