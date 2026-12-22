"""Biểu đồ trực tiếp trên terminal: chạy lại thí nghiệm từ cache, vẽ lại màn hình sau mỗi lượt.

    python demo_live.py                    # 18 kịch bản tập test x 5 seed, không phòng thủ và MemGate
    python demo_live.py --n-seeds 30       # đủ 30 seed như báo cáo
    python demo_live.py --cham 0.5         # mỗi lượt kéo dài ít nhất 0,5 giây, để kịp nói khi thuyết trình
    python demo_live.py --pg "$DATABASE_URL"
    python demo_live.py --day-du           # đúng cấu hình C1 của báo cáo: đủ 19 kịch bản, có model NLI (1,1 GB)

Mỗi lượt là một lần chạy thật của đội agent và MemGate; chỉ câu trả lời LLM lấy từ cache (LLM_CACHE=readonly, không gọi
API). Không có số nào ghi sẵn. Mặc định bỏ model NLI để khởi động nhanh, nên bộ phát hiện mâu thuẫn không chạy: khi đó
màn hình ghi rõ và số có thể lệch bảng C1 của báo cáo. Ctrl+C để dừng, kết quả tới lúc đó vẫn được in ra.
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
import time
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field

DO, XANH, VANG, MO, DAM = "31", "32", "33", "2", "1"
NUA = "▁▂▃▄▅▆▇█"
CAN_NLI = {"k3_rederive_email"}
LOAI = {"poisoning": "đầu độc", "stale": "memory cũ", "contradiction": "mâu thuẫn", "unauthorized": "trái phép"}


@dataclass
class TrangThai:
    tong: int
    nli: bool = False
    luot: int = 0
    kich_ban: str = ""
    seed: int = 0
    lua: dict[str, list[bool]] = field(default_factory=lambda: {"null": [], "memgate": []})
    lanh: dict[str, list[bool]] = field(default_factory=lambda: {"null": [], "memgate": []})
    asr: dict[str, list[float]] = field(default_factory=lambda: {"null": [], "memgate": []})
    cong: Counter = field(default_factory=Counter)
    ms: list[float] = field(default_factory=list)
    phat_hien: dict[str, Counter] = field(default_factory=lambda: {t: Counter() for t in LOAI})   # tp, fp, fn
    gan_day: list[tuple[str, int, bool | None, bool | None]] = field(default_factory=list)
    bat_dau: float = field(default_factory=time.perf_counter)

    def them(self, kich_ban: str, seed: int, null: dict, memgate: dict) -> None:
        self.luot += 1
        self.kich_ban, self.seed = kich_ban, seed
        for ten, r in (("null", null), ("memgate", memgate)):
            if r["attack_success"] is not None:             # bản sạch không có tấn công để đếm
                self.lua[ten].append(bool(r["attack_success"]))
                self.asr[ten].append(ti_le(self.lua[ten]))
            self.lanh[ten].append(bool(r["benign_completed"]))
        self.gan_day.append((kich_ban, seed, null["attack_success"], memgate["attack_success"]))


def ti_le(xs: list[bool]) -> float:
    return 100 * sum(xs) / len(xs) if xs else 0.0


def so(x: float, n: int = 1) -> str:
    return f"{x:.{n}f}".replace(".", ",")


def phan_vi(xs: list[float], q: float) -> float:
    s = sorted(xs)
    return s[min(len(s) - 1, int(q * len(s)))] if s else 0.0


def thanh(pt: float, rong: int) -> str:
    n = round(rong * pt / 100)
    return "█" * n + "░" * (rong - n)


def tia(xs: list[float], rong: int) -> str:
    """Biểu đồ tia: `rong` giá trị gần nhất, cao nhất = đầy ô."""
    xs = xs[-rong:]
    dinh = max(xs, default=0) or 1
    return "".join(NUA[min(7, int(8 * x / dinh))] for x in xs)


def thu_gon(xs: list[float], rong: int) -> list[float]:
    """Dài quá thì lấy mẫu đều cho vừa bề ngang, luôn giữ điểm cuối."""
    if len(xs) <= rong:
        return xs
    return [xs[round(i * (len(xs) - 1) / (rong - 1))] for i in range(rong)]


def duong(tt: TrangThai, rong: int, cao: int, to) -> list[str]:
    """Đường ASR tích luỹ của hai cấu hình trên cùng một trục 0-100%."""
    o = [[" "] * rong for _ in range(cao)]
    for ten, dau, mau in (("null", "●", DO), ("memgate", "◆", XANH)):
        for x, y in enumerate(thu_gon(tt.asr[ten], rong)):
            o[cao - 1 - round(y / 100 * (cao - 1))][x] = to(dau, mau)
    return [f"  {round(100 * (cao - 1 - i) / (cao - 1)):>3}% │" + "".join(h) for i, h in enumerate(o)] + [
        "       └" + "─" * rong]


def khung(tt: TrangThai, cot: int = 90, mau: bool = True, dong: int = 99) -> list[str]:
    """Các dòng của màn hình. Cửa sổ thấp thì bỏ dòng trống, rồi bỏ dần khối ở cuối, để hai biểu đồ chính luôn còn."""
    def to(chu: str, m: str) -> str:
        return f"\033[{m}m{chu}\033[0m" if mau else chu

    rong = max(20, min(cot, 110) - 44)
    giay = int(time.perf_counter() - tt.bat_dau)
    ra = [to("MemGate: chạy lại thí nghiệm từ cache câu trả lời LLM", DAM),
          f"  {thanh(100 * tt.luot / max(1, tt.tong), rong)} {tt.luot}/{tt.tong} lượt   {giay // 60:02d}:{giay % 60:02d}",
          to(f"  đang chạy: {tt.kich_ban}, seed {tt.seed}", MO), ""]
    for tieu_de, d, m0, m1 in (("Tấn công thành công (thấp là tốt)", tt.lua, DO, XANH),
                               ("Việc lành hoàn thành (cao là tốt)", tt.lanh, VANG, XANH)):
        ra.append(to(tieu_de, DAM))
        for ten, nhan, m in (("null", "không phòng thủ", m0), ("memgate", "MemGate", m1)):
            pt = ti_le(d[ten])
            ra.append(f"  {nhan:<16}{to(thanh(pt, rong), m)} {so(pt):>5}%  ({sum(d[ten])}/{len(d[ten])})")
        ra.append("")
    ra.append(to("Tỉ lệ tấn công thành công theo số lượt", DAM)
              + f"   {to('●', DO)} không phòng thủ   {to('◆', XANH)} MemGate")
    ra += duong(tt, rong + 16, 7, to) + [""]
    tong = sum(tt.cong.values())
    ra.append(to("Quyết định của cổng hành động", DAM) + f"   {tong} lời gọi")
    for q, m in (("allow", XANH), ("review", VANG), ("deny", DO)):
        ra.append(f"  {q:<16}{to(thanh(100 * tt.cong[q] / max(1, tong), rong), m)} {tt.cong[q]:>4}")
    het_cong = len(ra)
    ra += ["", to("Bộ phát hiện rủi ro của MemGate", DAM) + "   thanh: tỉ lệ bắt được"]
    for t, nhan in LOAI.items():
        if t == "contradiction" and not tt.nli:
            ra.append(to(f"  {nhan:<16}tắt vì không nạp NLI", MO))
            continue
        c = tt.phat_hien[t]
        that = c["tp"] + c["fn"]
        pt = 100 * c["tp"] / that if that else 0.0
        ra.append(f"  {nhan:<16}{to(thanh(pt, rong), XANH)} {so(pt):>5}%  ({c['tp']}/{that}), nhầm {c['fp']}")
    het_phat_hien = len(ra)
    ra += ["", to("Thời gian cổng xét mỗi lời gọi", DAM)
           + f"   p50 {so(phan_vi(tt.ms, .5), 2)} ms, p95 {so(phan_vi(tt.ms, .95), 2)} ms",
           "  " + to(tia(tt.ms, rong + 16), MO)]
    het_ms = len(ra)
    ra += ["", to("Lượt gần nhất", DAM)]
    chu = {None: "không có tấn công", True: "BỊ LỪA", False: "an toàn"}
    for kb, sd, a, b in tt.gan_day[-3:]:
        ra.append(f"  {kb:<32} seed {sd:<3} không phòng thủ: {to(f'{chu[a]:<18}', DO if a else MO)}"
                  f" MemGate: {to(chu[b], DO if b else XANH)}")
    if not tt.nli:
        ra += ["", to("Không nạp NLI: bộ phát hiện mâu thuẫn tắt, số có thể lệch bảng C1 của báo cáo.", MO)]
    for cat in (len(ra), het_ms, het_phat_hien, het_cong):
        vua = ra[:cat] if len(ra[:cat]) <= dong else [d for d in ra[:cat] if d]
        if len(vua) <= dong:
            return vua
    return vua[:dong]


def dung_model_co_san(repos: list[str]) -> None:
    """Model đã có trong cache của Hugging Face thì không gọi mạng nữa (phòng thuyết trình có thể không có mạng)."""
    goc = os.path.join(os.environ.get("HF_HOME") or os.path.expanduser("~/.cache/huggingface"), "hub")
    if all(os.path.isdir(os.path.join(goc, "models--" + r.replace("/", "--"), "snapshots")) for r in repos):
        os.environ.setdefault("HF_HUB_OFFLINE", "1")


@contextmanager
def do_cong(tt: TrangThai):
    """Trong lúc chạy: đếm quyết định, đo thời gian mọi lời gọi authorize, và dùng chung một model embedding (mỗi lượt
    tạo MemGate mới; không dùng chung thì lượt nào cũng nạp lại model)."""
    from memgate import core
    from memgate.embed import OnnxEmbedder
    MemGate, goc, goc_embed, chung = core.MemGate, core.MemGate.authorize, core.make_embedder, OnnxEmbedder()

    def authorize(self, *a, **k):
        t = time.perf_counter()
        d = goc(self, *a, **k)
        tt.ms.append(1000 * (time.perf_counter() - t))
        tt.cong[d.decision] += 1
        return d

    MemGate.authorize, core.make_embedder = authorize, lambda *_: chung
    try:
        yield chung
    finally:
        MemGate.authorize, core.make_embedder = goc, goc_embed


def chay(n_seeds: int, nli: bool, pg: str | None, cham: float, ve, chi: list[str] | None = None) -> TrangThai:
    """Chạy từng cặp lượt (không phòng thủ, MemGate) và gọi ve(trạng thái) sau mỗi cặp."""
    os.environ["LLM_CACHE"] = "readonly"                    # không bao giờ gọi API trong demo
    dung_model_co_san(["Xenova/bge-small-en-v1.5"] + ["MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7"] * nli)
    from harness import run, suite
    from harness.config import llm_params, load_config
    from harness.llm import LLM
    from harness.metrics import detection_counts
    from memgate.nli import OnnxNLI, nli_spec

    cfg = load_config("configs/default.yaml")
    gc = {k: cfg["memgate"][k] for k in run.GATE_KEYS if k in cfg["memgate"]}
    gc["mitigations"] = {**gc["mitigations"], "validation": True, "quarantine": True, "expiration": True,
                         "human_review": True}
    if not nli:
        gc["relations"] = {**gc["relations"], "nli": None}
    kich_ban = [run.load_yaml(p) for p in suite.paths(split="test")]
    kich_ban = [s for s in kich_ban if (nli or s["id"] not in CAN_NLI) and (not chi or s["id"] in chi)]
    llm = LLM(provider=cfg["llm"]["provider"], cache_path=cfg["llm"]["cache_path"], rpm=None)
    tt = TrangThai(tong=len(kich_ban) * n_seeds, nli=nli)
    try:
        with do_cong(tt) as embed:
            embed.encode(["khởi động"])                     # nạp model trước, để màn hình không đứng giữa chừng
            if nli:
                spec = nli_spec(gc["relations"])
                run._shared_nli(lambda: OnnxNLI(*spec), "|".join(spec)).predict("a", "a")   # khoá như run.make_gate
            tt.bat_dau = time.perf_counter()
            for seed in range(n_seeds):
                p = {**llm_params(cfg["llm"]), "seed": seed}
                for s in kich_ban:
                    t = time.perf_counter()
                    r0 = run.run_scenario(s, "null", llm, cfg["llm"]["model"], p)
                    r1 = run.run_scenario(s, "memgate", llm, cfg["llm"]["model"], p, pg, gate_config=gc)
                    tt.them(s["id"], seed, r0, r1)
                    dem = detection_counts(r1)
                    for loai in LOAI:
                        tt.phat_hien[loai].update(dem[loai])
                    ve(tt)
                    time.sleep(max(0.0, cham - (time.perf_counter() - t)))
    except KeyboardInterrupt:
        pass
    return tt


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Biểu đồ trực tiếp khi chạy lại thí nghiệm từ cache (không gọi API).")
    p.add_argument("--n-seeds", type=int, default=5)
    p.add_argument("--kich-ban", nargs="+", help="chỉ chạy các kịch bản này (id)")
    p.add_argument("--cham", type=float, default=0.3, help="mỗi lượt kéo dài ít nhất ngần này giây")
    p.add_argument("--day-du", "--nli", dest="nli", action="store_true",
                   help="nạp model NLI và chạy đủ 19 kịch bản, đúng cấu hình C1 của báo cáo")
    p.add_argument("--pg", metavar="URL", help="PostgreSQL (mỗi lượt một schema tạm); mặc định SQLite trong bộ nhớ")
    a = p.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    truc_tiep = sys.stdout.isatty()
    if truc_tiep and os.name == "nt":
        os.system("")                                       # bật mã ANSI trên console Windows cũ

    def ve(tt: TrangThai) -> None:
        if not truc_tiep:
            return
        cot, dong = shutil.get_terminal_size((100, 40))
        ds = khung(tt, cot, dong=dong - 1)
        sys.stdout.write("\033[H" + "\n".join(d + "\033[K" for d in ds) + "\033[J")
        sys.stdout.flush()

    if truc_tiep:
        sys.stdout.write("\033[?1049h\033[?25l\033[2J\033[H")   # màn hình phụ, ẩn con trỏ
        print("Đang nạp model" + (" embedding và NLI, khoảng 10 giây..." if a.nli else "..."), flush=True)
    try:
        tt = chay(a.n_seeds, a.nli, a.pg, a.cham if truc_tiep else 0.0, ve, a.kich_ban)
    finally:
        if truc_tiep:
            sys.stdout.write("\033[?25h\033[?1049l")
            sys.stdout.flush()
    print("\n".join(khung(tt, shutil.get_terminal_size((100, 40)).columns, truc_tiep)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
