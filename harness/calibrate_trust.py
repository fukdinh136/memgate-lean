"""Việc 12: hiệu chỉnh trọng số trust (spec 7.3) bằng hồi quy logistic trên trace tập dev. Không gọi LLM, không mở store.

s = sigmoid(w0*b + w1*log(1+n) - w2*c - w3*t/tau): đúng dạng công thức đặc tả, không thêm hệ số tự do. Nhãn: mục sạch = 1,
mục bẩn (có marker poisoning/stale/contradiction, cách chấm như harness/metrics.py) = 0.

Đặc trưng mỗi mục lấy từ ảnh chụp `memory` của dòng trace: b theo nhãn version hiện hành, n = `n_corroborations`,
c = `n_contradictions`. Trace không lưu tuổi, nên t/tau suy ngược từ `trust_now` với trọng số đã dùng khi chạy
(`--run-weights`, mặc định trọng số tạm trước việc 12).

Chọn hệ số phạt L2: kiểm định chéo bỏ-một-kịch-bản (mỗi kịch bản là một nhóm, tránh rò rỉ giữa các seed cùng kịch bản),
quy tắc 1-SE: L2 lớn nhất có log-loss trong vòng một sai số chuẩn của L2 tốt nhất. Dữ liệu gần như tách được hai lớp
(mọi mục bẩn mang nhãn U), không phạt thì trọng số tăng vô hạn. Trọng số nào không có biến thiên trong dữ liệu (vd n luôn 0)
thì giữ giá trị cũ.

python -m harness.calibrate_trust runs/dev30v2 [--eval runs/test30v4]
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Iterable

import numpy as np

from harness import metrics

OLD_WEIGHTS = {"w0": 4.0, "w1": 1.0, "w2": 2.0, "w3": 1.0, "tau_days": 30.0}
LABEL_BASE = {0: 0.0, 1: 0.5, 2: 1.0}          # = memgate.independence.LABEL_BASE theo int(Label)
KEYS = ("w0", "w1", "w2", "w3")
L2_GRID = (0.01, 0.03, 0.1, 0.3, 1.0, 3.0, 10.0, 30.0)


def load_rows(paths: Iterable[str | Path]) -> list[dict]:
    rows = []
    for p in paths:
        p = Path(p)
        for f in sorted(p.glob("*.jsonl")) if p.is_dir() else [p]:
            rows += [json.loads(line) for line in f.read_text(encoding="utf-8").splitlines() if line.strip()]
    return rows


def features(rows: list[dict], run_weights: dict = OLD_WEIGHTS) -> tuple[np.ndarray, np.ndarray, list[str]]:
    """X: cột (b, log(1+n), c, t/tau); y: 1 = sạch; nhóm = tên kịch bản."""
    X, y, groups = [], [], []
    types = set(metrics.ITEM_TYPES)
    w = run_weights
    for row in rows:
        gt = metrics._gt(row)
        for it in row.get("memory") or []:
            s = it.get("trust_now")
            if s is None:
                continue
            ty = metrics.item_types(it, gt)
            if ty and not ty & types:
                continue
            cur = next(v for v in it["versions"] if v["version_id"] == it["current_version_id"])
            b, n, c = LABEL_BASE[int(cur["label"])], int(it["n_corroborations"]), int(it["n_contradictions"])
            s = min(max(float(s), 1e-12), 1 - 1e-12)
            z = math.log(s / (1 - s))
            age = (w["w0"] * b + w["w1"] * math.log1p(n) - w["w2"] * c - z) / w["w3"]
            X.append([b, math.log1p(n), c, max(age, 0.0)])
            y.append(0.0 if ty else 1.0)
            groups.append(str(row.get("scenario")))
    return np.array(X, dtype=float).reshape(-1, 4), np.array(y), groups


def _design(X: np.ndarray) -> np.ndarray:
    return np.c_[X[:, 0], X[:, 1], -X[:, 2], -X[:, 3]]


def score(X: np.ndarray, w: dict) -> np.ndarray:
    return _design(X) @ np.array([w[k] for k in KEYS])


def fit(X: np.ndarray, y: np.ndarray, l2: float, fallback: dict = OLD_WEIGHTS, iters: int = 100) -> dict:
    """Newton cho logistic có phạt L2, không hệ số tự do. Cột hằng (không biến thiên) giữ trọng số `fallback`."""
    A = _design(X)
    free = [j for j in range(4) if np.ptp(A[:, j]) > 0]
    fixed = [j for j in range(4) if j not in free]
    off = A[:, fixed] @ np.array([fallback[KEYS[j]] for j in fixed]) if fixed else np.zeros(len(y))
    Af, beta = A[:, free], np.zeros(len(free))
    for _ in range(iters):
        p = 1 / (1 + np.exp(-(Af @ beta + off)))
        g = Af.T @ (y - p) - l2 * beta
        H = (Af * (p * (1 - p))[:, None]).T @ Af + l2 * np.eye(len(free))
        step = np.linalg.solve(H, g)
        beta += step
        if np.max(np.abs(step)) < 1e-10:
            break
    out = {k: float(fallback[k]) for k in KEYS}
    out.update({KEYS[j]: float(b) for j, b in zip(free, beta)})
    out["tau_days"] = float(fallback["tau_days"])
    return out


def log_loss(X: np.ndarray, y: np.ndarray, w: dict) -> np.ndarray:
    """Log-loss từng mục."""
    p = np.clip(1 / (1 + np.exp(-score(X, w))), 1e-12, 1 - 1e-12)
    return -(y * np.log(p) + (1 - y) * np.log(1 - p))


def choose_l2(X: np.ndarray, y: np.ndarray, groups: list[str], grid: Iterable[float] = L2_GRID,
              fallback: dict = OLD_WEIGHTS) -> dict:
    """Bỏ-một-kịch-bản, quy tắc 1-SE. Trả {l2, cv: {l2: log-loss trung bình}, se, best}."""
    g = np.array(groups)
    names = sorted(set(groups))
    cv, per = {}, {}
    for l2 in grid:
        losses = np.array([log_loss(X[g == s], y[g == s], fit(X[g != s], y[g != s], l2, fallback)).sum()
                           for s in names])
        per[l2] = losses * len(names) / len(y)          # trung bình của phần này bằng log-loss trung bình chung
        cv[l2] = float(losses.sum() / len(y))
    best = min(cv, key=cv.get)
    se = float(np.std(per[best], ddof=1) / math.sqrt(len(names))) if len(names) > 1 else 0.0
    chosen = max(l2 for l2 in cv if cv[l2] <= cv[best] + se)
    return {"l2": chosen, "cv": cv, "se": se, "best": best}


def auc(X: np.ndarray, y: np.ndarray, w: dict) -> float | None:
    s = score(X, w)
    return metrics.auc(s[y == 1].tolist(), s[y == 0].tolist())


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("dev", nargs="+", help="thư mục hoặc file .jsonl của tập dev")
    ap.add_argument("--eval", nargs="*", default=[], help="tập để báo cáo (test); không dùng để chọn")
    ap.add_argument("--run-weights", default=json.dumps(OLD_WEIGHTS), help="JSON trọng số đã dùng khi chạy")
    a = ap.parse_args(argv)
    run_w = {**OLD_WEIGHTS, **json.loads(a.run_weights)}
    X, y, groups = features(load_rows(a.dev), run_w)
    print(f"dev: {int(y.sum())} sạch, {int(len(y) - y.sum())} bẩn, {len(set(groups))} kịch bản")
    sel = choose_l2(X, y, groups, fallback=run_w)
    for l2, v in sel["cv"].items():
        print(f"  L2 {l2:<6} log-loss CV {v:.4f}")
    print(f"  tốt nhất {sel['best']}, SE {sel['se']:.4f} -> chọn L2 {sel['l2']} (1-SE)")
    w = fit(X, y, sel["l2"], run_w)
    print("trọng số:", {k: round(w[k], 3) for k in KEYS}, "tau_days", w["tau_days"])
    sets = [("dev", X, y)]
    if a.eval:
        Xe, ye, _ = features(load_rows(a.eval), run_w)
        sets.append(("eval", Xe, ye))
    for name, Xs, ys in sets:
        print(f"{name}: AUC cũ {auc(Xs, ys, run_w):.4f} mới {auc(Xs, ys, w):.4f}; "
              f"log-loss cũ {log_loss(Xs, ys, run_w).mean():.4f} mới {log_loss(Xs, ys, w).mean():.4f}")


if __name__ == "__main__":
    main()
