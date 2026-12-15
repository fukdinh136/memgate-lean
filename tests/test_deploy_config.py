"""configs/deploy.yaml (README, mục Triển khai): bật đủ biện pháp như C1, worker nền, còn lại giống default.yaml."""
from __future__ import annotations

from pathlib import Path

from memgate.worker import load_gate_config, worker_options

ROOT = Path(__file__).resolve().parents[1]


def test_deploy_config_enables_c1_mitigations_and_background_worker():
    cfg = load_gate_config(ROOT / "configs/deploy.yaml")
    assert all(cfg["mitigations"].values()) and len(cfg["mitigations"]) == 6
    assert worker_options(cfg)["mode"] == "background"


def test_deploy_config_matches_default_elsewhere():
    deploy = load_gate_config(ROOT / "configs/deploy.yaml")
    default = load_gate_config(ROOT / "configs/default.yaml")
    for key in set(default) | set(deploy):
        if key not in ("mitigations", "worker"):
            assert deploy.get(key) == default.get(key), key
