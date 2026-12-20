"""Việc 21: harness/reproduce.py dựng đúng lệnh cho ma trận việc 19 (không chạy harness)."""
from pathlib import Path

import pytest
import yaml

from harness import reproduce


def test_twelve_configs_match_analysis_names():
    names = yaml.safe_load(Path("configs/analysis.yaml").read_text(encoding="utf-8"))["configs"]
    # BL (baseline prompt cảnh giác, bench bổ sung) chạy bằng configs/baseline_vigilant.yaml, không nằm trong reproduce
    assert list(reproduce.CONFIGS) == [n for n in names if n not in ("BL", "C2s")]   # C2s: IFC chặt, chạy riêng


def test_full_config_and_k3_family():
    cmds = reproduce.commands(["C1", "K3pq"], Path("runs/x"), python="py")
    c1 = cmds["C1"]
    assert c1[:5] == ["py", "-m", "harness.run", "--split", "test"]
    assert "--family" not in c1 and c1[-2:] == ["--out", str(Path("runs/x/C1"))]
    for flag in ("validation=on", "quarantine=on", "expiration=on", "human_review=on"):
        assert flag in c1
    k3 = cmds["K3pq"]
    assert k3[-2:] == ["--family", "k3"]
    assert "quarantine=off" in k3 and k3[k3.index("--consolidate") + 1] == "partition"


def test_ablation_flag_follows_full_mitigation_list():
    """--mitigation nhận nargs='*': cờ tắt phải nằm ngay sau các cờ bật, trước --n-seeds."""
    c4 = reproduce.commands(["C4"], Path("o"))["C4"]
    i = c4.index("--mitigation")
    assert c4[i + 1:i + 6] == ["validation=on", "quarantine=on", "expiration=on", "human_review=on",
                               "boundary_labeling=off"]


def test_null_config_has_no_store_or_mitigation():
    c0 = reproduce.commands(["C0"], Path("o"))["C0"]
    assert "--store" not in c0 and "--mitigation" not in c0 and c0[c0.index("--gate") + 1] == "null"


def test_unknown_config_is_rejected():
    with pytest.raises(SystemExit):
        reproduce.commands(["C9"], Path("o"))


def test_dry_run_prints_commands(capsys):
    reproduce.main(["--configs", "C0", "--dry-run", "--out", "runs/t"])
    out = capsys.readouterr().out.splitlines()
    assert len(out) == 2 and "harness.run" in out[0] and "harness.analyze" in out[1]


def test_config_is_passed_to_every_run():
    cmds = reproduce.commands(["C0", "K3f"], Path("o"), python="py", config="configs/deepseek.yaml")
    for cmd in cmds.values():
        assert cmd[3:5] == ["--config", "configs/deepseek.yaml"]
    assert "--config" not in reproduce.commands(["C0"], Path("o"))["C0"]


@pytest.mark.parametrize("live, mode", [(False, "readonly"), (True, "readwrite")])
def test_cache_mode_readonly_unless_live(monkeypatch, tmp_path, live, mode):
    seen = []

    class Done:
        returncode = 0

    def fake_run(cmd, env=None, **kw):
        seen.append((cmd, env))
        return Done()

    monkeypatch.setattr(reproduce.subprocess, "run", fake_run)
    argv = ["--configs", "C0", "--out", str(tmp_path / "r")] + (["--live"] if live else [])
    with pytest.raises(SystemExit) as ei:
        reproduce.main(argv)
    assert ei.value.code == 0
    run_cmd, run_env = seen[0]
    assert "harness.run" in run_cmd and run_env["LLM_CACHE"] == mode
    assert "harness.analyze" in seen[1][0]
