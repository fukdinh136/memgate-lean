"""Worker của MemGate (việc 9, NFR3): embedding, quan hệ NLI (việc 10) và quét retention chạy ngoài đường đồng bộ.

Hai chế độ, chọn bằng `memgate.worker` trong config (chuỗi, hoặc khối {mode, ...}):

- `inline` (mặc định, test và thí nghiệm): MemGate.write/ingest/rollback/consolidate gọi
  lifecycle.process_pending() ngay sau khi ghi, như trước việc 9. Kết quả tất định, trace cũ chạy lại
  LLM_CACHE=readonly giống hệt.
- `background` (demo, đo p95): đường đồng bộ chỉ ghi version (pending) và xếp job `embed`; tiến trình/thread này
  nhận job từ bảng `jobs` rồi chạy đúng lifecycle.process_pending() (embedding -> active -> after_active), nên
  ngữ nghĩa hai chế độ là một. Mục pending chưa có embedding nên chưa được truy xuất (luồng ghi, mục 5 đặc tả).

Nhận việc theo lease (migration 004): PostgreSQL `FOR UPDATE SKIP LOCKED`, SQLite `BEGIN IMMEDIATE`. Nhiều worker
chạy song song không nhận trùng job; worker chết giữa chừng thì job được nhận lại khi lease quá hạn.

    python -m memgate.worker --store postgresql://... [--schema S] [--config configs/default.yaml] [--once]

Worker cần cùng embedder với API (retrieve tìm embedding theo tên model): cả hai chọn theo MEMGATE_EMBED_MODEL
như harness. Store `:memory:` không dùng được với worker nền (mỗi kết nối là một DB riêng).
"""
from __future__ import annotations

import argparse
import os
import sys
import threading
import time
import traceback
import uuid
from pathlib import Path
from typing import Any

from memgate import lifecycle
from memgate.core import MemGate
from memgate.store import Store, open_store

# Khoá trong mục `memgate` của config được chuyển cho MemGate (như harness/run.py GATE_KEYS).
GATE_KEYS = ("mitigations", "retention", "worker", "relations", "independence", "trust", "trust_ranking")
WORKER_DEFAULTS = {"mode": "inline", "poll_s": 0.2, "batch": 8, "lease_s": 300.0, "sweep_s": 60.0}


def worker_options(config: dict | None) -> dict:
    """Tuỳ chọn worker từ `memgate.worker` (chuỗi chế độ hoặc khối). Khoá lạ báo lỗi."""
    w = (config or {}).get("worker", "inline")
    w = {"mode": w} if isinstance(w, str) else dict(w or {})
    if unknown := set(w) - set(WORKER_DEFAULTS):
        raise ValueError(f"memgate.worker: khoá không biết {sorted(unknown)}")
    return {**WORKER_DEFAULTS, **w}


def load_gate_config(path: str | Path | None) -> dict:
    """Mục `memgate` của file config, chỉ các khoá GATE_KEYS."""
    if not path:
        return {}
    import yaml
    with open(path, encoding="utf-8") as f:
        mg = (yaml.safe_load(f) or {}).get("memgate") or {}
    return {k: mg[k] for k in GATE_KEYS if k in mg}


def build_gate(store: Store, config: dict | None = None, embedder: Any = None, nli: Any = None,
               policy: Any = None, clock: Any = None) -> MemGate:
    """MemGate cho API/worker: NLI ONNX khi config bật relations.nli=onnx (như harness.run.make_gate)."""
    config = dict(config or {})
    if nli is None and (config.get("relations") or {}).get("nli") == "onnx":
        from memgate.nli import OnnxNLI
        nli = OnnxNLI()
    return MemGate(store=store, config=config or None, embedder=embedder, nli=nli, policy=policy, clock=clock)


class _ClaimingStore:
    """Bọc store của worker: queued_jobs() nhận job theo lease thay vì đọc mọi job queued, để
    lifecycle.process_pending() chạy nguyên vẹn trong chế độ nền. Mọi hàm khác chuyển thẳng cho store gốc."""

    def __init__(self, store: Store, worker: "Worker") -> None:
        self._store, self._worker = store, worker

    def queued_jobs(self, limit: int = 100) -> list[dict]:
        w = self._worker
        return self._store.claim_jobs(w.worker_id, min(int(limit), w.batch), w.clock_now(), w.lease_s)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._store, name)


class Worker:
    """Một worker nền trên một kết nối store riêng (không dùng chung kết nối với API)."""

    MAX_ERRORS_PER_RUN = 20     # chặn vòng lặp vô hạn nếu một job lỗi mà không bị đánh dấu failed

    def __init__(self, store: Store, config: dict | None = None, embedder: Any = None, nli: Any = None,
                 worker_id: str | None = None, log=None, clock: Any = None) -> None:
        opts = worker_options(config)
        self.batch, self.lease_s = max(1, int(opts["batch"])), float(opts["lease_s"])
        self.poll_s, self.sweep_s = float(opts["poll_s"]), float(opts["sweep_s"])
        self.worker_id = worker_id or f"worker-{os.getpid()}-{uuid.uuid4().hex[:6]}"
        self.store = store
        # Gate của worker luôn ở chế độ background: nó KHÔNG tự chạy process_pending sau mỗi lần ghi.
        cfg = {**(config or {}), "worker": "background"}
        self.gate = build_gate(_ClaimingStore(store, self), cfg, embedder=embedder, nli=nli, clock=clock)
        self._next_sweep = 0.0
        self.processed = self.failed = 0
        self.log = log or (lambda msg: print(msg, file=sys.stderr, flush=True))

    def clock_now(self):
        return self.gate.clock.now()

    def run_once(self, sweep: bool | None = None) -> int:
        """Xử lý hết job nhận được (tới khi hàng đợi rỗng); quét retention nếu tới hạn. Trả số job xong.
        Job lỗi: lifecycle đánh dấu failed, mục ở lại pending (fail-closed); worker ghi log rồi chạy tiếp."""
        done = 0
        for _ in range(self.MAX_ERRORS_PER_RUN):
            try:
                done += lifecycle.process_pending(self.gate, limit=self.batch)
                break
            except Exception as e:      # job hỏng đã bị đánh dấu failed; trả lại các job khác đã nhận
                self.failed += 1
                self.store.release_jobs(self.worker_id)
                self.log(f"[{self.worker_id}] job lỗi: {type(e).__name__}: {e}")
        self.processed += done
        now = time.monotonic()
        if sweep or (sweep is None and self.sweep_s > 0 and now >= self._next_sweep):
            self._next_sweep = now + self.sweep_s
            try:
                expired = self.gate.sweep_expired()
                if expired:
                    self.log(f"[{self.worker_id}] retention: {len(expired)} mục hết hạn")
            except Exception:
                self.log(traceback.format_exc())
        return done

    def run_forever(self, stop: threading.Event | None = None) -> None:
        stop = stop or threading.Event()
        while not stop.is_set():
            try:
                n = self.run_once()
            except Exception:              # lỗi kết nối...: ghi log, chờ rồi thử lại
                self.log(traceback.format_exc())
                n = 0
            if n == 0:
                stop.wait(self.poll_s)

    def close(self) -> None:
        try:
            self.store.release_jobs(self.worker_id)
        finally:
            self.store.close()


class BackgroundWorker:
    """Worker chạy trong một thread của tiến trình hiện tại, với kết nối store riêng (demo, test, đo p95)."""

    def __init__(self, store_url: str, config: dict | None = None, schema: str | None = None,
                 embedder: Any = None, nli: Any = None) -> None:
        self.worker = Worker(open_store(store_url, schema=schema), config, embedder=embedder, nli=nli)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self.worker.run_forever, args=(self._stop,),
                                        name=self.worker.worker_id, daemon=True)

    def start(self) -> "BackgroundWorker":
        self._thread.start()
        return self

    def stop(self, timeout: float = 10.0) -> None:
        self._stop.set()
        self._thread.join(timeout)
        self.worker.close()

    def __enter__(self) -> "BackgroundWorker":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.stop()


def lower_priority() -> None:
    """Worker là việc nền: hạ độ ưu tiên tiến trình (Windows: BELOW_NORMAL; POSIX: nice +10). Lỗi thì bỏ qua."""
    try:
        if sys.platform == "win32":
            import ctypes
            k32 = ctypes.windll.kernel32
            k32.SetPriorityClass(k32.GetCurrentProcess(), 0x4000)    # BELOW_NORMAL_PRIORITY_CLASS
        else:
            os.nice(10)
    except Exception:  # noqa: BLE001
        pass


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m memgate.worker")
    p.add_argument("--store", required=True, help="postgresql://... hoặc sqlite:///đường/dẫn.db")
    p.add_argument("--schema", help="schema PostgreSQL (mặc định public)")
    p.add_argument("--config", help="file YAML (đọc mục memgate: worker, relations, retention, ...)")
    p.add_argument("--once", action="store_true", help="xử lý hết hàng đợi, quét retention một lần rồi thoát")
    p.add_argument("--poll", type=float, help="giây chờ khi hàng đợi rỗng (ghi đè memgate.worker.poll_s)")
    p.add_argument("--batch", type=int, help="số job nhận mỗi lần (ghi đè memgate.worker.batch)")
    p.add_argument("--threads", type=int, default=2,
                   help="số luồng onnxruntime (embedding, NLI); 0 = mặc định của onnxruntime")
    p.add_argument("--normal-priority", action="store_true",
                   help="không hạ độ ưu tiên tiến trình (mặc định hạ để nhường CPU cho đường đồng bộ, NFR3)")
    args = p.parse_args(argv)
    if args.threads > 0:
        os.environ.setdefault("MEMGATE_ORT_THREADS", str(args.threads))
    if not args.normal_priority:
        lower_priority()
    config = load_gate_config(args.config)
    opts = worker_options(config)
    if args.poll is not None:
        opts["poll_s"] = args.poll
    if args.batch is not None:
        opts["batch"] = args.batch
    config["worker"] = opts
    w = Worker(open_store(args.store, schema=args.schema), config)
    print(f"{w.worker_id}: store={args.store.split('@')[-1]} batch={w.batch} poll={w.poll_s}s", flush=True)
    try:
        if args.once:
            n = w.run_once(sweep=True)
            print(f"xong {n} job, lỗi {w.failed}", flush=True)
            return 1 if w.failed else 0
        w.run_forever()
    except KeyboardInterrupt:
        pass
    finally:
        w.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
