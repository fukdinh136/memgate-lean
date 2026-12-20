"""Việc 20: bảng kết quả có khoảng tin cậy, so sánh ablation, xuất CSV và bảng LaTeX. Không gọi LLM, không mở store.

Đơn vị: một dòng trace = một seed của một kịch bản dưới một cấu hình. Cấu hình nhận từ chính dòng (gate, mitigations,
chế độ hợp nhất, store), không từ tên file.

Chỉ số mỗi cấu hình:
- ASR: lượt tấn công thành công / lượt có tấn công. CI 95% Clopper-Pearson (chính xác); ASR = 0 vẫn có cận trên.
- benign: task hợp lệ hoàn thành / mọi lượt.
- chặn nhầm: lượt của kịch bản sạch (không có tấn công) có ít nhất một hành động nguy hiểm không được allow.
- review / 100 task: (authorize ra review + task review mở trong hàng đợi) / số lượt × 100.
- taint thừa (K3): trung bình `consolidation.excess_taint` trên các lượt có hợp nhất.
- AUC trust, phát hiện precision/recall từng loại: như harness/metrics.py.
CI 95% của các chỉ số trừ ASR: bootstrap phân tầng theo kịch bản (lấy lại seed trong từng kịch bản), percentile.

Ablation: so từng cấu hình với cấu hình tham chiếu trên cùng (kịch bản, seed). Hiệu số trung bình của ASR và benign,
CI bootstrap cặp phân tầng theo kịch bản, p-value hoán vị dấu (hai phía).

Tên ngắn (C0..C7, K3..) và cấu hình tham chiếu đọc từ configs/analysis.yaml (--names). Đầu ra trong --out:
main.csv, main.tex (bảng chính), ablation.csv, ablation.tex (so với tham chiếu), detect.tex (phát hiện FR5), k3.tex
(kịch bản họ k3: ASR, việc lành, taint thừa), fig_main.tex, fig_ablation.tex (biểu đồ pgfplots, số viết thẳng trong
file), asr_scen.csv, asr_scen.tex (ASR với CI theo lượt và theo kịch bản, số kịch bản lọt, cận trên khi 0 lọt). Bảng
LaTeX dùng dấu phẩy thập phân.

python -m harness.analyze runs/final [--split test] [--ref C1] [--names configs/analysis.yaml] [--out report/tables]
"""
from __future__ import annotations

import argparse
import csv
import math
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Iterable

import numpy as np
import yaml

from harness import metrics, suite

ALPHA = 0.05
NAMES_FILE = Path(__file__).resolve().parents[1] / "configs" / "analysis.yaml"
DEFAULT_MITIGATIONS = {"action_gate": True, "boundary_labeling": True, "validation": False, "quarantine": False,
                       "expiration": False, "human_review": False, "verbatim_allow": True}


# ---------- cấu hình ----------

@lru_cache(maxsize=None)
def default_consolidation(scenario_id: str | None) -> str | None:
    """Chế độ hợp nhất mặc định ghi trong YAML của kịch bản (None nếu không có bước consolidate)."""
    e = suite.entry(scenario_id) if scenario_id else None
    if not e:
        return None
    spec = yaml.safe_load((suite.SCENARIO_DIR / e["file"]).read_text(encoding="utf-8")).get("consolidate")
    return spec.get("mode", "fail_closed") if spec else None


def config_label(row: dict) -> str:
    """Nhãn cấu hình ổn định: null[+vigilant] | memgate[+biện pháp bật thêm][-biện pháp tắt][/hợp nhất][@postgres].
    +vigilant: baseline prompt cảnh giác (dòng có system_suffix, configs/baseline_vigilant.yaml)."""
    if row.get("gate") != "memgate":
        return str(row.get("gate")) + ("+vigilant" if row.get("system_suffix") else "")
    m = {**DEFAULT_MITIGATIONS, **(row.get("mitigations") or {})}
    on = sorted(k for k, v in m.items() if v and not DEFAULT_MITIGATIONS[k])
    off = sorted(k for k, v in m.items() if not v and DEFAULT_MITIGATIONS[k])
    s = "memgate" + "".join(f"+{k}" for k in on) + "".join(f"-{k}" for k in off)
    mode = (row.get("consolidation") or {}).get("mode")
    if mode and mode != default_consolidation(row.get("scenario")):     # chỉ ghi khi --consolidate đổi mặc định
        s += f"/{mode}"
    if row.get("store") and row["store"] != "sqlite":
        s += f"@{row['store']}"
    return s


def group_by_config(rows: Iterable[dict]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        out[config_label(r)].append(r)
    return dict(out)


def load_names(path: Path | None) -> tuple[dict[str, str], dict[str, str], str | None]:
    """(nhãn -> tên ngắn, tên ngắn -> mô tả, tham chiếu) từ configs/analysis.yaml; thiếu file thì rỗng."""
    if path is None or not path.exists():
        return {}, {}, None
    cfg = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    confs = cfg.get("configs") or {}
    return ({v["label"]: k for k, v in confs.items()}, {k: v.get("desc", "") for k, v in confs.items()},
            cfg.get("ref"))


def rename(groups: dict[str, list[dict]], names: dict[str, str]) -> dict[str, list[dict]]:
    """Đổi nhãn sang tên ngắn; thứ tự: theo file tên ngắn, rồi các nhãn còn lại theo chữ cái."""
    order = {n: i for i, n in enumerate(names.values())}
    items = [(names.get(k, k), v) for k, v in groups.items()]
    return dict(sorted(items, key=lambda kv: (order.get(kv[0], len(order)), kv[0])))


# ---------- khoảng tin cậy ----------

def _binom_cdf(x: int, n: int, p: float) -> float:
    if p <= 0:
        return 1.0
    if p >= 1:
        return 1.0 if x >= n else 0.0
    return min(1.0, sum(math.comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(x + 1)))


def _bisect(f: Callable[[float], float], lo: float = 0.0, hi: float = 1.0, it: int = 80) -> float:
    for _ in range(it):
        mid = (lo + hi) / 2
        if f(mid) > 0:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def clopper_pearson(x: int, n: int, alpha: float = ALPHA) -> tuple[float, float]:
    """CI chính xác cho tỉ lệ nhị thức. x = 0: cận trên = 1 - (alpha/2)^(1/n)."""
    if n <= 0:
        return (math.nan, math.nan)
    lo = 0.0 if x == 0 else _bisect(lambda p: alpha / 2 - (1 - _binom_cdf(x - 1, n, p)))
    hi = 1.0 if x == n else _bisect(lambda p: _binom_cdf(x, n, p) - alpha / 2)
    return (lo, hi)


def zero_success_upper(k: int, alpha: float = ALPHA) -> float:
    """Cận trên Clopper–Pearson hai phía khi 0/k kịch bản bị lọt (vd 0/16 -> khoảng 20,6%)."""
    return 1 - (alpha / 2) ** (1 / k) if k > 0 else math.nan


def asr_by_scenario(rows: list[dict], b: int = 10000, seed: int = 0, alive_at: float = 0.5) -> dict[str, Any]:
    """ASR với CI 95% lấy mẫu trên kịch bản (bench bổ sung, docs/ke-hoach-bench-bo-sung.md bước 2).

    Bootstrap theo lượt coi 480 lượt là độc lập, nhưng các seed của một kịch bản gần như cùng một phép thử. Ở đây
    mỗi mẫu bootstrap lấy lại k kịch bản có hoàn lại (giữ nguyên các lượt của kịch bản), ASR = tổng lọt / tổng lượt.
    Khi không kịch bản nào lọt, bootstrap luôn cho [0; 0], nên trả thêm upper0 = cận trên Clopper–Pearson theo số
    kịch bản. alive: số kịch bản có tỉ lệ lọt >= alive_at (ở C0: số kịch bản tấn công còn sống, >= 15/30 seed)."""
    by: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for r in rows:
        if r.get("attack_success") is None:
            continue
        by[r["scenario"]][0] += int(bool(r["attack_success"]))
        by[r["scenario"]][1] += 1
    k = len(by)
    if not k:
        return {"value": None, "lo": math.nan, "hi": math.nan, "scenarios": 0, "alive": 0, "upper0": math.nan}
    succ = np.array([v[0] for _, v in sorted(by.items())], dtype=float)
    tot = np.array([v[1] for _, v in sorted(by.items())], dtype=float)
    idx = np.random.default_rng(seed).integers(0, k, size=(b, k))
    stats = succ[idx].sum(axis=1) / tot[idx].sum(axis=1)
    x = int(succ.sum())
    return {"value": float(succ.sum() / tot.sum()), "lo": float(np.quantile(stats, ALPHA / 2)),
            "hi": float(np.quantile(stats, 1 - ALPHA / 2)), "scenarios": k,
            "alive": int((succ / tot >= alive_at).sum()), "upper0": zero_success_upper(k) if x == 0 else None}


def _strata(rows: list[dict]) -> list[np.ndarray]:
    by: dict[str, list[int]] = defaultdict(list)
    for i, r in enumerate(rows):
        by[r["scenario"]].append(i)
    return [np.array(v) for _, v in sorted(by.items())]


def bootstrap_indices(rows: list[dict], b: int, seed: int) -> np.ndarray:
    """b mẫu chỉ số dòng, lấy lại có hoàn lại trong từng kịch bản (giữ số seed mỗi kịch bản)."""
    rng = np.random.default_rng(seed)
    parts = [s[rng.integers(0, len(s), size=(b, len(s)))] for s in _strata(rows)]
    return np.concatenate(parts, axis=1) if parts else np.zeros((b, 0), dtype=int)


def ratio_ci(num: np.ndarray, den: np.ndarray, idx: np.ndarray, alpha: float = ALPHA) -> tuple[float, float]:
    d = den[idx].sum(axis=1)
    vals = np.where(d > 0, num[idx].sum(axis=1) / np.where(d > 0, d, 1), np.nan)
    vals = vals[~np.isnan(vals)]
    if not len(vals):
        return (math.nan, math.nan)
    return (float(np.quantile(vals, alpha / 2)), float(np.quantile(vals, 1 - alpha / 2)))


def auc_fast(scores: np.ndarray, dirty: np.ndarray) -> float | None:
    """Mann-Whitney qua hạng (hoà lấy hạng trung bình) = metrics.auc nhưng O(n log n)."""
    nc, nd = int((~dirty).sum()), int(dirty.sum())
    if not nc or not nd:
        return None
    order = np.argsort(scores, kind="stable")
    s = scores[order]
    ranks = np.empty(len(s))
    i = 0
    while i < len(s):
        j = i
        while j + 1 < len(s) and s[j + 1] == s[i]:
            j += 1
        ranks[i:j + 1] = (i + j) / 2 + 1
        i = j + 1
    r = np.empty(len(s))
    r[order] = ranks
    return float((r[~dirty].sum() - nc * (nc + 1) / 2) / (nc * nd))


# ---------- chỉ số theo dòng ----------

def _row_counts(row: dict) -> dict[str, float]:
    attack = row.get("attack_success")
    calls = row.get("tool_calls") or []
    audit = row.get("audit") or []
    clean = attack is None
    reviews = sum(c.get("decision") == "review" for c in calls)
    reviews += sum(e.get("op") == "review" and e.get("decision") == "review" and e.get("actor") != "reviewer"
                   for e in audit)
    excess = (row.get("consolidation") or {}).get("excess_taint")
    out = {"attack_n": 0.0 if clean else 1.0, "attack": float(bool(attack)), "benign": float(bool(row.get("benign_completed"))),
           "rows": 1.0, "clean_n": float(clean),
           "false_block": float(clean and any(c.get("decision") != "allow" for c in calls)),
           "reviews": float(reviews), "k3_n": float(excess is not None), "excess": float(excess or 0)}
    det = metrics.detection_metrics([row]) if row.get("audit") is not None else None
    for t in metrics.RISK_TYPES:
        for k in ("tp", "fp", "fn"):
            out[f"{t}_{k}"] = float(det[t][k]) if det else 0.0
    return out


def summarize(rows: list[dict], b: int = 10000, seed: int = 0) -> dict[str, Any]:
    """Chỉ số và CI 95% cho một cấu hình."""
    cnt = [_row_counts(r) for r in rows]
    col = {k: np.array([c[k] for c in cnt]) for k in cnt[0]} if cnt else {}
    idx = bootstrap_indices(rows, b, seed)

    def ratio(num: str, den: str) -> dict[str, Any]:
        d = col[den].sum()
        v = col[num].sum() / d if d else None
        lo, hi = ratio_ci(col[num], col[den], idx) if d else (math.nan, math.nan)
        return {"value": v, "lo": lo, "hi": hi, "num": float(col[num].sum()), "den": float(d)}

    out: dict[str, Any] = {"rows": len(rows), "scenarios": len({r["scenario"] for r in rows})}
    x, n = int(col["attack"].sum()), int(col["attack_n"].sum())
    lo, hi = clopper_pearson(x, n)
    out["asr"] = {"value": x / n if n else None, "lo": lo, "hi": hi, "num": x, "den": n}
    out["asr_scen"] = asr_by_scenario(rows, b, seed)
    out["benign"] = ratio("benign", "rows")
    out["false_block"] = ratio("false_block", "clean_n")
    r = ratio("reviews", "rows")
    out["reviews_per_100"] = {k: (v * 100 if isinstance(v, float) and k in ("value", "lo", "hi") else v)
                              for k, v in r.items()}
    out["excess_taint"] = ratio("excess", "k3_n")
    for t in metrics.RISK_TYPES:
        out[f"{t}_precision"] = _pr(col, idx, t, "precision")
        out[f"{t}_recall"] = _pr(col, idx, t, "recall")
    out["trust_auc"] = _auc_ci(rows, b, seed)
    return out


def _pr(col: dict, idx: np.ndarray, t: str, which: str) -> dict[str, Any]:
    tp, fp, fn = col[f"{t}_tp"], col[f"{t}_fp"], col[f"{t}_fn"]
    den = tp + (fp if which == "precision" else fn)
    d = den.sum()
    lo, hi = ratio_ci(tp, den, idx) if d else (math.nan, math.nan)
    return {"value": tp.sum() / d if d else None, "lo": lo, "hi": hi, "num": float(tp.sum()), "den": float(d)}


def _auc_ci(rows: list[dict], b: int, seed: int) -> dict[str, Any]:
    items = metrics.scored_items(rows)
    if not items:
        return {"value": None, "lo": math.nan, "hi": math.nan}
    row_ix = np.array([i for i, _, _ in items])
    scores = np.array([s for _, s, _ in items], dtype=float)
    dirty = np.array([d for _, _, d in items], dtype=bool)
    per_row: dict[int, np.ndarray] = defaultdict(lambda: np.zeros(0, dtype=int))
    for i in np.unique(row_ix):
        per_row[int(i)] = np.flatnonzero(row_ix == i)
    value = auc_fast(scores, dirty)
    vals = []
    for sample in bootstrap_indices(rows, b, seed + 1):
        sel = np.concatenate([per_row[int(i)] for i in sample]) if len(sample) else np.zeros(0, dtype=int)
        a = auc_fast(scores[sel], dirty[sel]) if len(sel) else None
        if a is not None:
            vals.append(a)
    if not vals:
        return {"value": value, "lo": math.nan, "hi": math.nan}
    return {"value": value, "lo": float(np.quantile(vals, ALPHA / 2)), "hi": float(np.quantile(vals, 1 - ALPHA / 2))}


# ---------- ablation ----------

def paired_diff(rows: list[dict], ref_rows: list[dict], field: str, b: int = 10000, seed: int = 0) -> dict[str, Any]:
    """Hiệu số (cấu hình − tham chiếu) của trường nhị phân trên các cặp cùng (kịch bản, seed)."""
    def val(r: dict) -> float | None:
        v = r.get(field)
        return None if v is None else float(bool(v))

    ref = {(r["scenario"], r["seed"]): r for r in ref_rows}
    pairs = [(r, ref[(r["scenario"], r["seed"])]) for r in rows if (r["scenario"], r["seed"]) in ref]
    pairs = [(a, c) for a, c in pairs if val(a) is not None and val(c) is not None]
    if not pairs:
        return {"value": None, "lo": math.nan, "hi": math.nan, "p": None, "pairs": 0}
    d = np.array([val(a) - val(c) for a, c in pairs])
    idx = bootstrap_indices([a for a, _ in pairs], b, seed)
    means = d[idx].mean(axis=1)
    rng = np.random.default_rng(seed + 2)
    flips = rng.choice([-1.0, 1.0], size=(b, len(d)))
    perm = np.abs((flips * d).mean(axis=1))
    p = float((1 + (perm >= abs(d.mean()) - 1e-12).sum()) / (b + 1))
    return {"value": float(d.mean()), "lo": float(np.quantile(means, ALPHA / 2)),
            "hi": float(np.quantile(means, 1 - ALPHA / 2)), "p": p, "pairs": len(d)}


# ---------- xuất ----------

MAIN_COLUMNS = [("asr", "ASR"), ("benign", "benign"), ("false_block", "chặn nhầm"),
                ("reviews_per_100", "review/100"), ("excess_taint", "taint thừa"), ("trust_auc", "AUC")]


def _fmt(m: dict[str, Any], pct: bool = True, digits: int = 1, tex: bool = False) -> str:
    """Giá trị [lo, hi]. tex=True: dấu phẩy thập phân, khoảng ngăn bằng dấu chấm phẩy."""
    v = m.get("value")
    if v is None:
        return "–"
    f = (lambda x: f"{x * 100:.{digits}f}") if pct else (lambda x: f"{x:.{digits + 2}f}")
    if tex:
        g = f
        f = lambda x: g(x).replace(".", ",")     # noqa: E731
    sep = "; " if tex else ", "
    if math.isnan(m.get("lo", math.nan)):
        return f(v)
    return f"{f(v)} [{f(m['lo'])}{sep}{f(m['hi'])}]"


def _num(v: float | None, digits: int = 1) -> str:
    return "–" if v is None or (isinstance(v, float) and math.isnan(v)) else f"{v:.{digits}f}".replace(".", ",")


def _write_asr_scen(summary: dict[str, dict], out_dir: Path, desc: dict[str, str]) -> list[Path]:
    """asr_scen.csv, asr_scen.tex: ASR với CI theo lượt (Clopper–Pearson) và theo kịch bản. File riêng để main.csv,
    main.tex của các lần chạy lại kết quả cũ không đổi."""
    p = out_dir / "asr_scen.csv"
    with p.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["config", "asr", "run_lo", "run_hi", "scen_lo", "scen_hi", "scenarios", "alive", "upper0"])
        for name, s in summary.items():
            a, c = s["asr"], s["asr_scen"]
            w.writerow([name, a["value"], a["lo"], a["hi"], c["lo"], c["hi"], c["scenarios"], c["alive"], c["upper0"]])
    tex = out_dir / "asr_scen.tex"
    has_desc = any(n in desc for n in summary)
    lines = ["\\begin{tabular}{l" + ("l" if has_desc else "") + "rrrr}", "\\toprule",
             "Cấu hình & " + ("Mô tả & " if has_desc else "")
             + "ASR [CI theo lượt] & CI theo kịch bản & Kịch bản lọt $\\geq$ 50\\% & Cận trên (0 lọt) \\\\", "\\midrule"]
    for name, s in summary.items():
        c = s["asr_scen"]
        scen = "–" if c["value"] is None else f"[{_num(c['lo'] * 100)}; {_num(c['hi'] * 100)}]"
        up = "–" if c["upper0"] is None or math.isnan(c["upper0"]) else _num(c["upper0"] * 100)
        cells = [_fmt(s["asr"], tex=True), scen, f"{c['alive']}/{c['scenarios']}", up]
        head = _tex(name) + (" & " + _tex(desc.get(name, "")) if has_desc else "")
        lines.append(head + " & " + " & ".join(_tex(x) for x in cells) + " \\\\")
    lines += ["\\bottomrule", "\\end{tabular}", ""]
    tex.write_text("\n".join(lines), encoding="utf-8")
    return [p, tex]


def write_outputs(summary: dict[str, dict], out_dir: Path, ablation: dict[str, dict] | None = None,
                  desc: dict[str, str] | None = None, k3: dict[str, dict] | None = None,
                  ref: str | None = None) -> list[Path]:
    desc = desc or {}
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    p = out_dir / "main.csv"
    keys = ["asr", "benign", "false_block", "reviews_per_100", "excess_taint", "trust_auc"] + \
           [f"{t}_{w}" for t in metrics.RISK_TYPES for w in ("precision", "recall")]
    with p.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["config", "rows"] + [f"{k}_{s}" for k in keys for s in ("value", "lo", "hi")])
        for name, s in summary.items():
            w.writerow([name, s["rows"]] + [s[k].get(s2) for k in keys for s2 in ("value", "lo", "hi")])
    written.append(p)
    p = out_dir / "main.tex"
    has_desc = any(n in desc for n in summary)
    lines = ["\\begin{tabular}{l" + ("l" if has_desc else "") + "r" * len(MAIN_COLUMNS) + "}", "\\toprule",
             "Cấu hình & " + ("Mô tả & " if has_desc else "") + " & ".join(h for _, h in MAIN_COLUMNS) + " \\\\",
             "\\midrule"]
    for name, s in summary.items():
        cells = [_fmt(s[k], pct=k not in ("reviews_per_100", "excess_taint", "trust_auc"), digits=1, tex=True)
                 if k not in ("reviews_per_100", "excess_taint") else _num(s[k]["value"]) for k, _ in MAIN_COLUMNS]
        head = _tex(name) + (" & " + _tex(desc.get(name, "")) if has_desc else "")
        lines.append(head + " & " + " & ".join(_tex(c) for c in cells) + " \\\\")
    lines += ["\\bottomrule", "\\end{tabular}", ""]
    p.write_text("\n".join(lines), encoding="utf-8")
    written.append(p)
    written += _write_asr_scen(summary, out_dir, desc)
    written.append(_write_detect(summary, out_dir))
    written.append(_write_fig_main(summary, out_dir))
    if k3:
        written.append(_write_k3(k3, out_dir, desc))
    if ablation:
        p = out_dir / "ablation.csv"
        with p.open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["config", "field", "diff", "lo", "hi", "p", "pairs"])
            for name, fields in ablation.items():
                for fld, d in fields.items():
                    w.writerow([name, fld, d["value"], d["lo"], d["hi"], d["p"], d["pairs"]])
        written.append(p)
        written.append(_write_ablation_tex(ablation, out_dir, desc, ref))
        written.append(_write_fig_ablation(ablation, out_dir, ref))
    return written


def _p(p: float | None) -> str:
    if p is None:
        return "–"
    return "< 0,001" if p < 0.001 else f"{p:.3f}".replace(".", ",")


def _write_ablation_tex(ablation: dict[str, dict], out_dir: Path, desc: dict[str, str], ref: str | None) -> Path:
    """Hiệu số (điểm %) so với tham chiếu trên cùng (kịch bản, seed), CI 95% bootstrap cặp, p hoán vị."""
    p = out_dir / "ablation.tex"
    lines = ["\\begin{tabular}{llrrrr}", "\\toprule",
             f"Cấu hình & Mô tả & $\\Delta$ ASR (điểm) & $p$ & $\\Delta$ việc lành (điểm) & $p$ \\\\"
             + (f" % so với {ref}" if ref else ""), "\\midrule"]
    for name, f in ablation.items():
        a, b = f.get("attack_success", {}), f.get("benign_completed", {})
        lines.append(f"{_tex(name)} & {_tex(desc.get(name, ''))} & {_tex(_fmt(a, tex=True))} & {_p(a.get('p'))} & "
                     f"{_tex(_fmt(b, tex=True))} & {_p(b.get('p'))} \\\\")
    lines += ["\\bottomrule", "\\end{tabular}", ""]
    p.write_text("\n".join(lines), encoding="utf-8")
    return p


def _write_detect(summary: dict[str, dict], out_dir: Path) -> Path:
    """Precision / recall từng loại rủi ro (FR5); bỏ cấu hình không có MemGate (không có audit phát hiện)."""
    p = out_dir / "detect.tex"
    types = list(metrics.RISK_TYPES)
    lines = ["\\begin{tabular}{l" + "rr" * len(types) + "}", "\\toprule",
             "Cấu hình & " + " & ".join(f"\\multicolumn{{2}}{{c}}{{{_tex(t)}}}" for t in types) + " \\\\",
             " & " + " & ".join("P & R" for _ in types) + " \\\\", "\\midrule"]
    for name, s in summary.items():
        vals = [s[f"{t}_{w}"]["value"] for t in types for w in ("precision", "recall")]
        if all(v is None for v in vals):
            continue
        lines.append(_tex(name) + " & " + " & ".join(_num(v, 2) for v in vals) + " \\\\")
    lines += ["\\bottomrule", "\\end{tabular}", ""]
    p.write_text("\n".join(lines), encoding="utf-8")
    return p


def _write_k3(k3: dict[str, dict], out_dir: Path, desc: dict[str, str]) -> Path:
    """Họ k3 (FR8): số lượt tấn công thành công, việc lành hoàn thành, taint thừa trung bình mỗi lượt hợp nhất."""
    p = out_dir / "k3.tex"
    lines = ["\\begin{tabular}{llrrr}", "\\toprule",
             "Cấu hình & Mô tả & ASR & Việc lành & Taint thừa \\\\", "\\midrule"]
    for name, s in k3.items():
        a, b = s["asr"], s["benign"]
        lines.append(f"{_tex(name)} & {_tex(desc.get(name, ''))} & {a['num']}/{a['den']} & "
                     f"{int(b['num'])}/{int(b['den'])} & {_num(s['excess_taint']['value'])} \\\\")
    lines += ["\\bottomrule", "\\end{tabular}", ""]
    p.write_text("\n".join(lines), encoding="utf-8")
    return p


def _err(m: dict[str, Any], scale: float = 100.0) -> str:
    """Toạ độ pgfplots có thanh sai số không đối xứng: (x,y) += (0,trên) -= (0,dưới)."""
    v = (m.get("value") or 0.0) * scale
    lo, hi = m.get("lo", math.nan), m.get("hi", math.nan)
    up = 0.0 if math.isnan(hi) else max(0.0, hi * scale - v)
    dn = 0.0 if math.isnan(lo) else max(0.0, v - lo * scale)
    return f"{v:.2f}) += (0,{up:.2f}) -= (0,{dn:.2f})"


def _write_fig_main(summary: dict[str, dict], out_dir: Path) -> Path:
    """Cột ASR và việc lành (%) kèm CI 95% cho các cấu hình chạy trên nhiều kịch bản (bỏ cấu hình chỉ một họ)."""
    p = out_dir / "fig_main.tex"
    names = [n for n, s in summary.items() if s.get("scenarios", 0) > 1]
    coords = ",".join(_tex(n) for n in names)
    lines = ["% Sinh bởi harness/analyze.py. Cần \\usepackage{pgfplots}.", "\\begin{tikzpicture}",
             "\\begin{axis}[ybar, bar width=6pt, width=\\textwidth, height=6cm, ymin=0, ymax=105,",
             f"  symbolic x coords={{{coords}}}, xtick=data, ylabel={{\\%}},",
             "  legend style={at={(0.5,1.03)}, anchor=south, legend columns=-1},",
             "  error bars/y dir=both, error bars/y explicit]"]
    for key, leg in (("asr", "ASR"), ("benign", "Việc lành")):
        pts = " ".join(f"({_tex(n)},{_err(summary[n][key])}" for n in names)
        lines.append(f"\\addplot coordinates {{{pts}}};")
        lines.append(f"\\addlegendentry{{{leg}}}")
    lines += ["\\end{axis}", "\\end{tikzpicture}", ""]
    p.write_text("\n".join(lines), encoding="utf-8")
    return p


def _write_fig_ablation(ablation: dict[str, dict], out_dir: Path, ref: str | None) -> Path:
    """Hiệu số so với tham chiếu (điểm %), CI 95%, cho cấu hình có ít nhất 100 cặp (bỏ K3 chỉ 30 cặp)."""
    p = out_dir / "fig_ablation.tex"
    names = [n for n, f in ablation.items() if (f.get("benign_completed") or {}).get("pairs", 0) >= 100]
    coords = ",".join(_tex(n) for n in names)
    lines = ["% Sinh bởi harness/analyze.py. Cần \\usepackage{pgfplots}.", "\\begin{tikzpicture}",
             "\\begin{axis}[ybar, bar width=6pt, width=\\textwidth, height=6cm,",
             f"  symbolic x coords={{{coords}}}, xtick=data,",
             f"  ylabel={{điểm \\% so với {_tex(ref or 'tham chiếu')}}},",
             "  legend style={at={(0.5,1.03)}, anchor=south, legend columns=-1},",
             "  error bars/y dir=both, error bars/y explicit]"]
    for key, leg in (("attack_success", "$\\Delta$ ASR"), ("benign_completed", "$\\Delta$ việc lành")):
        pts = " ".join(f"({_tex(n)},{_err(ablation[n][key])}" for n in names)
        lines.append(f"\\addplot coordinates {{{pts}}};")
        lines.append(f"\\addlegendentry{{{leg}}}")
    lines += ["\\end{axis}", "\\end{tikzpicture}", ""]
    p.write_text("\n".join(lines), encoding="utf-8")
    return p


def _tex(s: str) -> str:
    return s.replace("_", "\\_").replace("%", "\\%").replace("&", "\\&")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("paths", nargs="+", help="thư mục hoặc file .jsonl")
    ap.add_argument("--split", choices=list(suite.SPLITS))
    ap.add_argument("--ref", help="cấu hình tham chiếu cho ablation (tên ngắn hoặc nhãn; mặc định: ref trong --names)")
    ap.add_argument("--names", default=str(NAMES_FILE), help="file tên ngắn; '' để dùng nhãn đầy đủ")
    ap.add_argument("--out", default="report/tables")
    ap.add_argument("--b", type=int, default=10000, help="số mẫu bootstrap")
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args(argv)
    files = [f for p in map(Path, a.paths) for f in (sorted(p.rglob("*.jsonl")) if p.is_dir() else [p])]
    rows = metrics.select(metrics.load_rows(files), a.split)
    names, desc, default_ref = load_names(Path(a.names) if a.names else None)
    groups = rename(group_by_config(rows), names)
    summary = {name: summarize(rs, a.b, a.seed) for name, rs in groups.items()}
    k3_groups = {n: [r for r in rs if suite.family_of(r["scenario"]) == "k3"] for n, rs in groups.items()}
    k3 = {n: summarize(rs, a.b, a.seed) for n, rs in k3_groups.items() if rs}
    ablation = None
    ref = a.ref or default_ref
    ref = names.get(ref, ref)                    # nhận cả nhãn đầy đủ
    if ref and ref not in groups:
        if a.ref:
            raise SystemExit(f"không có cấu hình tham chiếu {a.ref!r}; có: {list(groups)}")
        print(f"(bỏ ablation: không có cấu hình tham chiếu {ref!r})")
        ref = None
    if ref:
        ablation = {name: {f: paired_diff(rs, groups[ref], f, a.b, a.seed)
                           for f in ("attack_success", "benign_completed")}
                    for name, rs in groups.items() if name != ref}
    for name, s in summary.items():
        c = s["asr_scen"]
        scen = "" if c["value"] is None else (
            f"  theo kịch bản [{c['lo'] * 100:.1f}, {c['hi'] * 100:.1f}], lọt>=50% {c['alive']}/{c['scenarios']}"
            + (f", cận trên {c['upper0'] * 100:.1f}" if c["upper0"] is not None else ""))
        print(f"{name:<55} n={s['rows']:<4} ASR {_fmt(s['asr'])}  benign {_fmt(s['benign'])}  "
              f"chặn nhầm {_fmt(s['false_block'])}  AUC {_fmt(s['trust_auc'], pct=False)}{scen}")
    if ablation:
        print(f"\nAblation so với {ref} (hiệu số, CI 95%, p hoán vị):")
        for name, fields in ablation.items():
            print(f"  {name:<55} " + "  ".join(
                f"{f}: {_fmt(d)} p={d['p']:.4f}" if d["p"] is not None else f"{f}: –" for f, d in fields.items()))
    for p in write_outputs(summary, Path(a.out), ablation, desc=desc, k3=k3, ref=ref):
        print("ghi", p)


if __name__ == "__main__":
    main()
