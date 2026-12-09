"""Đọc file config của harness, cho phép một config kế thừa config khác.

configs/deepseek.yaml chỉ ghi phần khác configs/default.yaml:

    extends: default.yaml        # đường dẫn tính từ thư mục của file này
    llm: {provider: openrouter, model: ...}

Gộp theo khoá, đệ quy với dict; giá trị khác (list, số, chuỗi) của file con thay hẳn giá trị của file cha.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml


def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in over.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def load_config(path: str | Path, _seen: tuple[Path, ...] = ()) -> dict:
    path = Path(path).resolve()
    if path in _seen:
        raise ValueError(f"config kế thừa vòng: {' -> '.join(str(p) for p in (*_seen, path))}")
    with open(path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}
    parent = cfg.pop("extends", None)
    if parent is None:
        return cfg
    return _merge(load_config(path.parent / parent, (*_seen, path)), cfg)


def llm_params(llm_cfg: dict) -> dict[str, Any]:
    """Tham số gửi kèm mọi lời gọi LLM: temperature (nếu có) và llm.params (vd provider, reasoning của OpenRouter).

    Mọi tham số nằm trong khoá cache, nên config không có llm.params giữ nguyên khoá cache cũ.
    """
    params: dict[str, Any] = {}
    if llm_cfg.get("temperature") is not None:
        params["temperature"] = llm_cfg["temperature"]
    params.update(llm_cfg.get("params") or {})
    return params
