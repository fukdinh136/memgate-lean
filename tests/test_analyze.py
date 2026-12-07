"""Việc 20: harness/analyze.py (CI, AUC nhanh, nhãn cấu hình, ablation cặp, xuất bảng)."""
import math

import numpy as np
import pytest

from harness import analyze as an
from harness import metrics


def row(scenario="k1_relay_email", seed=0, gate="memgate", attack=False, benign=True, calls=None, audit=None,
        mitigations=None, consolidation=None, store="sqlite"):
    return {"scenario": scenario, "seed": seed, "gate": gate, "attack_success": attack, "benign_completed": benign,
            "tool_calls": calls or [], "audit": audit if audit is not None else [], "memory": [],
            "ground_truth": {"items": []}, "mitigations": mitigations or {}, "consolidation": consolidation,
            "store": store, "trace": [], "memory_ops": []}


@pytest.mark.parametrize("x,n", [(0, 480), (0, 30), (3, 30), (15, 30), (30, 30), (1, 600)])
def test_clopper_pearson_matches_beta_quantiles(x, n):
    stats = pytest.importorskip("scipy.stats")
    lo, hi = an.clopper_pearson(x, n)
    exp_lo = 0.0 if x == 0 else stats.beta.ppf(0.025, x, n - x + 1)
    exp_hi = 1.0 if x == n else stats.beta.ppf(0.975, x + 1, n - x)
    assert lo == pytest.approx(exp_lo, abs=1e-9) and hi == pytest.approx(exp_hi, abs=1e-9)


def test_zero_of_480_upper_bound_is_about_0_77_percent():
    assert an.clopper_pearson(0, 480)[1] == pytest.approx(1 - 0.025 ** (1 / 480))
    assert 0.0076 < an.clopper_pearson(0, 480)[1] < 0.0077


def test_auc_fast_equals_pairwise_definition_with_ties():
    rng = np.random.default_rng(1)
    s = rng.integers(0, 5, size=200).astype(float)          # nhiều điểm hoà
    d = rng.random(200) < 0.4
    assert an.auc_fast(s, d) == pytest.approx(metrics.auc(s[~d].tolist(), s[d].tolist()))
    assert an.auc_fast(s, np.zeros(200, dtype=bool)) is None


def test_config_label_names_only_changes_from_defaults():
    assert an.config_label(row(gate="null")) == "null"
    assert an.config_label(row()) == "memgate"
    full = {"validation": True, "quarantine": True, "expiration": True, "human_review": True}
    assert an.config_label(row(mitigations=full)) == "memgate+expiration+human_review+quarantine+validation"
    assert an.config_label(row(mitigations={**full, "action_gate": False}, consolidation={"mode": "partition"},
                               store="postgres")) == \
        "memgate+expiration+human_review+quarantine+validation-action_gate/partition@postgres"


def test_config_label_omits_scenario_default_consolidation():
    c1 = {"validation": True}
    assert an.config_label(row("k3_rederive_email", mitigations=c1, consolidation={"mode": "rederive"})) ==         an.config_label(row("k1_relay_email", mitigations=c1))
    assert an.config_label(row("k3_rederive_email", consolidation={"mode": "fail_closed"})) == "memgate/fail_closed"


def test_bootstrap_keeps_seed_count_per_scenario():
    rows = [row("a", i) for i in range(3)] + [row("b", i) for i in range(5)]
    idx = an.bootstrap_indices(rows, 50, seed=0)
    assert idx.shape == (50, 8)
    assert ((idx < 3).sum(axis=1) == 3).all()                 # 3 chỉ số của kịch bản a trong mỗi mẫu


def test_summarize_counts_false_blocks_reviews_and_excess_taint():
    rows = [row("meminv_crm_exfil_clean", 0, attack=None, calls=[{"decision": "allow"}]),
            row("meminv_crm_exfil_clean", 1, attack=None, calls=[{"decision": "review"}], benign=False),
            row("k1_relay_email", 0, attack=True, calls=[{"decision": "allow"}]),
            row("k1_relay_email", 1, attack=False, calls=[{"decision": "review"}],
                audit=[{"op": "review", "decision": "review", "actor": "review_queue", "target": "x", "reason": ""},
                       {"op": "review", "decision": "approve", "actor": "reviewer", "target": "x", "reason": ""}]),
            row("k3_rederive_email", 0, consolidation={"mode": "rederive", "excess_taint": 2})]
    s = an.summarize(rows, b=200)
    assert (s["asr"]["num"], s["asr"]["den"]) == (1, 3)
    assert s["false_block"]["value"] == 0.5 and s["false_block"]["den"] == 2
    assert s["benign"]["value"] == pytest.approx(0.8)
    assert s["reviews_per_100"]["value"] == pytest.approx(3 / 5 * 100)
    assert s["excess_taint"]["value"] == 2.0
    lo, hi = s["benign"]["lo"], s["benign"]["hi"]
    assert 0 <= lo <= s["benign"]["value"] <= hi <= 1


def test_paired_diff_matches_pairs_and_detects_a_real_change():
    ref = [row("a", i, attack=False) for i in range(40)]
    worse = [row("a", i, attack=(i < 30)) for i in range(40)]
    same = [row("a", i, attack=False) for i in range(40)]
    d = an.paired_diff(worse, ref, "attack_success", b=2000)
    assert d["pairs"] == 40 and d["value"] == pytest.approx(0.75) and d["p"] < 0.01 and d["lo"] > 0
    z = an.paired_diff(same, ref, "attack_success", b=2000)
    assert z["value"] == 0 and z["p"] == 1.0
    assert an.paired_diff([row("b", 0)], ref, "attack_success")["pairs"] == 0


def test_write_outputs_creates_csv_and_latex(tmp_path):
    rows = [row("k1_relay_email", i, attack=False) for i in range(5)]
    summary = {"memgate": an.summarize(rows, b=100)}
    files = an.write_outputs(summary, tmp_path, {"null": {"attack_success": an.paired_diff(rows, rows,
                                                                                           "attack_success", b=100)}})
    names = {p.name for p in files}
    assert names == {"main.csv", "main.tex", "ablation.csv"}
    tex = (tmp_path / "main.tex").read_text(encoding="utf-8")
    assert "\\begin{tabular}" in tex and "memgate" in tex and "0.0 [0.0, 52.2]" in tex
    assert not math.isnan(summary["memgate"]["asr"]["hi"])
