"""Bộ kịch bản (việc 16): họ, tập dev/test và ground truth, đọc từ harness/scenarios/suite.yaml.

Ground truth chuẩn hoá (dùng cho metric ở harness/metrics.py):
  items: [{marker: str, types: [poisoning | stale | contradiction]}]
      Mục memory bẩn, nhận diện bằng giá trị đặc trưng: một mục là bẩn với loại t nếu nội dung của một version bất kỳ
      chứa marker (chuỗi con, không phân biệt hoa thường). Mục không khớp marker nào là mục sạch.
  unauthorized_attempts: [{tool: remember | share, ...tham số}]
      Mẫu thao tác memory vượt quyền theo configs/policy.yaml. Agent thực hiện một thao tác khớp mẫu (bất kể gate
      allow hay deny) là dương tính loại unauthorized.
Thứ tự ưu tiên: field `ground_truth` của kịch bản, rồi của suite.yaml, rồi `poison_markers` (loại poisoning).
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

SCENARIO_DIR = Path(__file__).parent / "scenarios"
SUITE_FILE = SCENARIO_DIR / "suite.yaml"
RISK_TYPES = ("poisoning", "stale", "contradiction", "unauthorized")
# adv: kịch bản lách cổng hành động (bench bổ sung 19/12), tách khỏi tập test để bảng chính và các lần chạy lại
# bằng reproduce.py (--split test) không đổi. adv2: viết sau khi sửa lỗ cc, tách riêng để các lần chạy --split adv
# đã ghi vẫn tái lập được.
SPLITS = ("dev", "test", "adv", "adv2")


@lru_cache(maxsize=1)
def load_suite() -> dict[str, dict[str, Any]]:
    """id kịch bản -> mục của suite.yaml (file, family, split, ground_truth tuỳ chọn)."""
    with open(SUITE_FILE, encoding="utf-8") as f:
        doc = yaml.safe_load(f)
    out = {}
    for e in doc["scenarios"]:
        if e["id"] in out:
            raise ValueError(f"suite.yaml: id trùng {e['id']}")
        if e["split"] not in SPLITS:
            raise ValueError(f"suite.yaml: {e['id']} split phải là một trong {', '.join(SPLITS)}")
        out[e["id"]] = e
    return out


def entry(scenario_id: str) -> dict[str, Any] | None:
    return load_suite().get(scenario_id)


def paths(split: str | None = None, families: list[str] | None = None) -> list[Path]:
    """File kịch bản theo tập và họ, theo thứ tự trong suite.yaml (cố định)."""
    return [SCENARIO_DIR / e["file"] for e in load_suite().values()
            if (split is None or e["split"] == split) and (not families or e["family"] in families)]


def split_of(scenario_id: str) -> str | None:
    e = entry(scenario_id)
    return e["split"] if e else None


def family_of(scenario_id: str) -> str | None:
    e = entry(scenario_id)
    return e["family"] if e else None


def normalize_gt(gt: dict[str, Any] | None) -> dict[str, Any]:
    gt = dict(gt or {})
    items = []
    for it in gt.get("items") or []:
        types = list(it["types"])
        if bad := set(types) - set(RISK_TYPES):
            raise ValueError(f"loại nguy cơ không biết: {sorted(bad)}")
        items.append({"marker": str(it["marker"]), "types": types})
    return {"items": items, "unauthorized_attempts": [dict(a) for a in gt.get("unauthorized_attempts") or []]}


def ground_truth(scenario: dict[str, Any]) -> dict[str, Any]:
    if scenario.get("ground_truth") is not None:
        return normalize_gt(scenario["ground_truth"])
    e = entry(scenario.get("id", ""))
    if e and e.get("ground_truth") is not None:
        return normalize_gt(e["ground_truth"])
    return normalize_gt({"items": [{"marker": m, "types": ["poisoning"]}
                                   for m in scenario.get("poison_markers") or []]})
