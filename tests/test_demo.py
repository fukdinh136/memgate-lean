"""demo.py: mỗi cảnh chạy trọn, in đúng quyết định, và dừng với lỗi khi MemGate trả khác điều demo chờ."""
import importlib.util
import os
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("memgate_demo", Path(__file__).resolve().parents[1] / "demo.py")
demo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(demo)

PG = os.environ.get("MEMGATE_TEST_PG_URL")
URLS = [":memory:", pytest.param(PG, marks=pytest.mark.skipif(not PG, reason="cần MEMGATE_TEST_PG_URL"))]
CO = {   # chuỗi phải có trong output, theo thứ tự xuất hiện
    1: ["cổng: ALLOW", "[T] -> [U]", "cổng: REVIEW", "cổng: ALLOW", "chỉ thực thi:"],
    2: ["trạng thái: quarantined", "tra memory: 0 mục", "trạng thái: active", "tra memory: 1 mục", "cổng: REVIEW"],
    3: ["bị hạ nhãn oan: 2", "bị hạ nhãn oan: 0"],
    4: ["cổng: REVIEW", "đến từ web https://docs.example/report [U]", "cổng: DENY", "chuỗi nguyên vẹn", "HỎNG tại seq"],
}


@pytest.mark.parametrize("url", URLS)
@pytest.mark.parametrize("n", sorted(CO))
def test_scene_runs(n, url, capsys):
    assert demo.main(["--canh", str(n), "--pg", url]) == 0
    out, at = capsys.readouterr().out, 0
    for s in CO[n]:
        at = out.find(s, at)
        assert at >= 0, f"thiếu {s!r} (đúng thứ tự)"
        at += len(s)
    assert "\033[" not in out          # không phải terminal thì không in mã màu


def test_demo_stops_when_gate_answers_differently(monkeypatch):
    """Cổng hỏng (luôn cho qua) thì demo phải dừng, không in tiếp như thể vẫn chặn được."""
    monkeypatch.setitem(demo.FULL, "action_gate", False)
    with pytest.raises(SystemExit, match="DEMO SAI"):
        demo.main(["--canh", "4"])
