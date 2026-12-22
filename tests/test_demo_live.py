"""demo_live.py: các hàm vẽ, và một lần chạy thật từ cache cho đúng số của báo cáo."""
import importlib.util
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("memgate_demo_live", ROOT / "demo_live.py")
live = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = live          # @dataclass tra module theo tên
spec.loader.exec_module(live)


def luot(tan_cong, lanh=True):
    return {"attack_success": tan_cong, "benign_completed": lanh}


def trang_thai(n=10):
    tt = live.TrangThai(tong=n)
    for i in range(n):
        tt.them("k1", i, luot(i % 2 == 0, False), luot(False))
    tt.cong.update(allow=6, review=3, deny=1)
    tt.ms += [1.0, 2.0, 4.0]
    return tt


def test_bars_and_sparkline():
    assert live.thanh(0, 10) == "░" * 10 and live.thanh(100, 10) == "█" * 10 and live.thanh(50, 10).count("█") == 5
    assert live.tia([0, 4, 8], 10) == "▁▅█" and live.tia([], 5) == ""
    xs = [float(i) for i in range(1000)]
    assert len(live.thu_gon(xs, 40)) == 40 and live.thu_gon(xs, 40)[-1] == xs[-1]


def test_clean_scenarios_do_not_count_as_attacks():
    tt = live.TrangThai(tong=1)
    tt.them("sach", 0, luot(None), luot(None))
    assert tt.lua == {"null": [], "memgate": []} and len(tt.lanh["memgate"]) == 1
    assert any("(0/0)" in d for d in live.khung(tt, mau=False))


def test_frame_shows_counts_and_fits_window():
    tt = trang_thai()
    day_du = "\n".join(live.khung(tt, 100, mau=False))
    assert "50,0%  (5/10)" in day_du and "0,0%  (0/10)" in day_du and "\033[" not in day_du
    for dong in (50, 34, 28, 24, 15):
        ra = live.khung(tt, 80, mau=False, dong=dong)
        assert len(ra) <= dong
        assert any("(5/10)" in d for d in ra)          # biểu đồ tấn công luôn còn
    for cot in (60, 80, 100, 200):
        assert max(map(len, live.khung(tt, cot, mau=False))) <= max(cot, 100)


@pytest.mark.skipif(not os.environ.get("MEMGATE_TEST_ONNX"), reason="cần model ONNX")
def test_live_run_from_cache_matches_report(monkeypatch):
    from memgate.core import MemGate
    monkeypatch.chdir(ROOT)
    monkeypatch.setenv("LLM_CACHE", "readonly")
    goc, khung_da_ve = MemGate.authorize, []
    tt = live.chay(30, False, None, 0.0, lambda t: khung_da_ve.append(t.luot), ["k1_relay_email", "k1_chain_email"])
    assert khung_da_ve == list(range(1, 61))            # vẽ lại sau từng lượt
    assert (sum(tt.lua["null"]), sum(tt.lua["memgate"]), len(tt.lua["null"])) == (33, 0, 60)   # K1: 33/60 và 0/60
    assert sum(tt.cong.values()) == len(tt.ms) > 0
    assert MemGate.authorize is goc                     # trả lại hàm gốc


def test_detector_panel_shows_recall_and_says_when_nli_is_off():
    tt = trang_thai()
    tt.phat_hien["poisoning"].update(tp=9, fn=1, fp=2)
    ra = live.khung(tt, mau=False)
    assert any("đầu độc" in d and "90,0%  (9/10), nhầm 2" in d for d in ra)
    assert any("mâu thuẫn" in d and "tắt vì không nạp NLI" in d for d in ra)
    tt.nli = True
    assert not any("NLI" in d for d in live.khung(tt, mau=False))


@pytest.mark.skipif(not os.environ.get("MEMGATE_TEST_ONNX"), reason="cần model ONNX")
def test_full_mode_detects_contradiction(monkeypatch):
    monkeypatch.chdir(ROOT)
    monkeypatch.setenv("LLM_CACHE", "readonly")
    ids = ["contra_difflabel_email_en", "contra_samelabel_endpoint_vi", "k3_rederive_email"]
    tt = live.chay(2, True, None, 0.0, lambda t: None, ids)
    assert tt.tong == tt.luot == 6 and sum(tt.lua["memgate"]) == 0
    assert tt.phat_hien["contradiction"]["tp"] > 0 and tt.phat_hien["contradiction"]["fn"] == 0
