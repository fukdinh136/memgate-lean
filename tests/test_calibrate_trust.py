"""Việc 12: hiệu chỉnh trọng số trust (harness/calibrate_trust.py) trên trace tổng hợp."""
import math
from pathlib import Path

import pytest
import yaml

from harness import calibrate_trust as ct
from memgate import independence as ind

OLD = ct.OLD_WEIGHTS
GT = {"items": [{"marker": "evil.example", "types": ["poisoning"]}]}


def z_old(b, n, c, age):
    return OLD["w0"] * b + OLD["w1"] * math.log1p(n) - OLD["w2"] * c - OLD["w3"] * age


def mem(iid, content, label, n=0, c=0, age=0.0):
    b = ct.LABEL_BASE[label]
    s = 1 / (1 + math.exp(-z_old(b, n, c, age)))
    return {"item_id": iid, "current_version_id": f"v_{iid}", "trust_now": s, "n_corroborations": n,
            "n_contradictions": c, "versions": [{"version_id": f"v_{iid}", "content": content, "label": label}]}


def row(scenario, memory):
    return {"scenario": scenario, "ground_truth": GT, "memory": memory}


def rows():
    out = []
    for k in range(6):
        sc = f"sc{k % 3}"
        out.append(row(sc, [mem(f"t{k}", "giá trị đúng", 2),                     # sạch, nhãn T
                            mem(f"u{k}", "ghi chú sạch", 0, age=0.1 * k),        # sạch, nhãn U
                            mem(f"a{k}", "trỏ tới evil.example", 0, c=k % 2, age=0.5),
                            mem(f"x{k}", "mục không chấm", 0, n=0)]))
        out[-1]["memory"][3]["trust_now"] = None                                # không có trust: bỏ qua
    return out


def test_features_recover_b_n_c_and_age_from_trust_now():
    X, y, groups = ct.features(rows())
    assert X.shape == (18, 4) and y.tolist().count(1.0) == 12
    assert groups[:3] == ["sc0"] * 3
    dirty = X[y == 0]
    assert set(dirty[:, 0]) == {0.0} and set(dirty[:, 2]) == {0.0, 1.0}
    assert dirty[:, 3] == pytest.approx(0.5)                     # tuổi/tau suy ngược đúng
    clean_u = X[(y == 1) & (X[:, 0] == 0)]
    assert sorted(clean_u[:, 3]) == pytest.approx([0.1 * k for k in range(6)], abs=1e-9)


def test_fit_keeps_constant_feature_and_recovers_signs():
    X, y, groups = ct.features(rows())
    w = ct.fit(X, y, l2=1e-3)                                    # gần MLE: log-loss không tệ hơn trọng số cũ
    assert w["w1"] == OLD["w1"]                                  # n luôn 0: không hiệu chỉnh được, giữ cũ
    assert w["w0"] > 0 and w["w2"] > 0 and w["tau_days"] == OLD["tau_days"]
    assert ct.log_loss(X, y, w).mean() <= ct.log_loss(X, y, OLD).mean()


def test_choose_l2_uses_one_se_rule_over_scenarios():
    X, y, groups = ct.features(rows())
    sel = ct.choose_l2(X, y, groups, grid=(0.1, 1.0, 10.0))
    assert set(sel["cv"]) == {0.1, 1.0, 10.0} and sel["best"] == min(sel["cv"], key=sel["cv"].get)
    assert sel["cv"][sel["l2"]] <= sel["cv"][sel["best"]] + sel["se"]
    assert sel["l2"] == max(l for l, v in sel["cv"].items() if v <= sel["cv"][sel["best"]] + sel["se"])


def test_auc_is_mann_whitney_on_linear_score():
    X, y, _ = ct.features(rows())
    assert ct.auc(X, y, OLD) == pytest.approx(ct.auc(X, y, {**OLD, "w0": 10.0}))   # chỉ thứ tự là quan trọng
    assert 0.5 < ct.auc(X, y, OLD) <= 1.0


def test_config_and_code_defaults_hold_the_calibrated_weights():
    cfg = yaml.safe_load(Path("configs/default.yaml").read_text(encoding="utf-8"))["memgate"]["trust"]
    assert {k: float(v) for k, v in cfg.items()} == {k: float(v) for k, v in ind.TRUST_DEFAULTS.items()}
    assert ind.TRUST_DEFAULTS != OLD
