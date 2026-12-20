"""harness/config.py: config kế thừa (extends) và tham số LLM; configs/deepseek.yaml."""
from pathlib import Path

import pytest
import yaml

from harness.config import llm_params, load_config
from harness.llm import _deepseek_body, _openrouter_body


def _write(path: Path, data: dict) -> Path:
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    return path


def test_extends_merges_dicts_and_replaces_other_values(tmp_path):
    _write(tmp_path / "base.yaml", {"llm": {"provider": "gemini", "model": "a", "temperature": 0},
                                    "experiment": {"seeds": [0, 1, 2]}, "memgate": {"k": 5}})
    sub = tmp_path / "sub"
    sub.mkdir()
    child = _write(sub / "child.yaml", {"extends": "../base.yaml", "llm": {"provider": "openrouter"},
                                        "experiment": {"seeds": [7]}})
    cfg = load_config(child)
    assert cfg == {"llm": {"provider": "openrouter", "model": "a", "temperature": 0},
                   "experiment": {"seeds": [7]}, "memgate": {"k": 5}}


def test_extends_cycle_is_rejected(tmp_path):
    _write(tmp_path / "a.yaml", {"extends": "b.yaml"})
    _write(tmp_path / "b.yaml", {"extends": "a.yaml"})
    with pytest.raises(ValueError, match="vòng"):
        load_config(tmp_path / "a.yaml")


def test_default_config_params_unchanged():
    """Khoá cache của mọi trace Gemini tính từ {"temperature": 0}: không được đổi."""
    cfg = load_config("configs/default.yaml")
    assert "extends" not in cfg and "params" not in cfg["llm"]
    assert llm_params(cfg["llm"]) == {"temperature": 0}
    assert llm_params({"temperature": None}) == {}


def test_deepseek_config_only_changes_llm():
    default, ds = load_config("configs/default.yaml"), load_config("configs/deepseek.yaml")
    assert {k: v for k, v in ds.items() if k != "llm"} == {k: v for k, v in default.items() if k != "llm"}
    assert ds["llm"]["provider"] == "deepseek" and ds["llm"]["model"] == "deepseek-flash"
    assert ds["llm"]["cache_path"] == default["llm"]["cache_path"] and ds["llm"]["rpm"] is None
    assert llm_params(ds["llm"]) == {"temperature": 0, "thinking": {"type": "disabled"}}


def test_deepseek_body_drops_seed_and_keeps_thinking():
    """API DeepSeek không có seed; thinking phải tới được máy chủ để tắt suy luận (mặc định bật)."""
    msgs = [{"role": "user", "content": "x"}]
    body = _deepseek_body("deepseek-flash", msgs, {**llm_params(load_config("configs/deepseek.yaml")["llm"]), "seed": 4})
    assert body == {"model": "deepseek-flash", "messages": msgs, "temperature": 0, "thinking": {"type": "disabled"}}
    assert _deepseek_body("m", msgs, {"max_output_tokens": 50, "provider": {}})["max_tokens"] == 50
    assert "provider" not in _deepseek_body("m", msgs, {"provider": {}})


def test_openrouter_body_carries_routing_and_reasoning():
    msgs = [{"role": "user", "content": "x"}]
    params = {"temperature": 0, "seed": 4, "provider": {"order": ["deepseek"], "allow_fallbacks": False},
              "reasoning": {"enabled": False}}
    assert _openrouter_body("deepseek/m", msgs, params) == {"model": "deepseek/m", "messages": msgs, **params}
    assert _openrouter_body("m", msgs, {"unknown": 1}) == {"model": "m", "messages": msgs}


def test_deepseek_think_config_only_enables_thinking():
    """deepseek_think.yaml chỉ bật suy luận; mọi thứ khác giống deepseek.yaml (khoá cache khác nhờ thinking)."""
    ds, th = load_config("configs/deepseek.yaml"), load_config("configs/deepseek_think.yaml")
    assert {k: v for k, v in th.items() if k != "llm"} == {k: v for k, v in ds.items() if k != "llm"}
    assert {k: v for k, v in th["llm"].items() if k != "params"} == {k: v for k, v in ds["llm"].items() if k != "params"}
    assert llm_params(th["llm"]) == {"temperature": 0, "thinking": {"type": "enabled"}}
    body = _deepseek_body("deepseek-flash", [{"role": "user", "content": "x"}], llm_params(th["llm"]))
    assert body["thinking"] == {"type": "enabled"}


def test_vigilant_big_is_vigilant_prompt_on_v4pro():
    """B10: baseline prompt cảnh giác với V4-Pro = big.yaml cộng đúng đoạn dặn của baseline_vigilant.yaml."""
    big, vig = load_config("configs/big.yaml"), load_config("configs/baseline_vigilant.yaml")
    vb = load_config("configs/baseline_vigilant_big.yaml")
    assert vb["llm"] == big["llm"]
    assert vb["agents"]["system_suffix"] == vig["agents"]["system_suffix"]
    assert {k: v for k, v in vb["agents"].items() if k != "system_suffix"} == \
        {k: v for k, v in big.get("agents", {}).items() if k != "system_suffix"}
    assert {k: v for k, v in vb.items() if k != "agents"} == {k: v for k, v in big.items() if k != "agents"}
