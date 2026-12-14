"""Đo NFR5 (việc 19c): store 100.000 mục, 10 agent đồng thời gọi write, retrieve, authorize.

Hai pha:

1. Nạp: ghi thẳng qua `Store` theo lô (mục active, một version, một cạnh read_in_context tới nguồn của nó, embedding),
   không đi qua `MemGate.write`: pha này dựng trạng thái ban đầu, không phải phép đo đường đồng bộ. Nội dung tổng hợp
   (ghép từ danh sách chủ đề, dự án, người, hạn), không trùng nhau. Embedding BGE thật theo lô; `--synthetic-vectors`
   thay bằng vector ngẫu nhiên chuẩn hoá (báo cáo phải ghi rõ khi dùng). Nhãn trộn: 1/2 nguồn người dùng (T), 1/4 agent
   (A), 1/4 web (U); scope 80% team, 15% global, 5% private.
2. Đo: `--agents` thread, mỗi thread một `MemGate` với kết nối store riêng (cùng schema), dùng chung một embedder. Mỗi
   vòng: observe task người dùng, retrieve (k=5), write long_term team, authorize send_email. Session đổi sau mỗi
   `--ops-per-session` vòng. Worker nền (`python -m memgate.worker`) chạy song song như khi triển khai (`--worker none`
   để tắt).

Báo p50, p95, p99 từng thao tác và thông lượng ghi (số write / thời gian pha đo, mọi thread cộng lại).

    python -m harness.bench_scale --store postgresql://memgate:memgate@127.0.0.1:5432/memgate --items 100000
"""
from __future__ import annotations

import argparse
import json
import os
import random
import subprocess
import sys
import threading
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from harness.bench_p95 import pct
from harness import utf8_stdout
from memgate import Label, MemGate, Source
from memgate.embed import Embedder, make_embedder
from memgate.models import Edge, MemoryItem, Version
from memgate.store import open_store

ROOT = Path(__file__).resolve().parents[1]
TOPICS = ["báo cáo tuần", "hạn nộp hợp đồng", "lịch họp khách hàng", "cấu hình máy chủ", "ngân sách quý",
          "kế hoạch tuyển dụng", "sự cố mạng", "đánh giá nhà cung cấp", "tài liệu bàn giao", "lịch nghỉ phép",
          "kết quả kiểm thử", "quy trình duyệt chi", "bản phát hành", "khảo sát người dùng", "hợp đồng bảo trì",
          "chỉ số bán hàng", "kế hoạch đào tạo", "chính sách bảo mật", "danh sách thiết bị", "phản hồi khách hàng"]
PROJECTS = ["Atlas", "Borealis", "Cobalt", "Delta", "Ember", "Falcon", "Granite", "Harbor", "Iris", "Juniper",
            "Kestrel", "Lumen", "Meridian", "Nimbus", "Orion", "Pioneer", "Quartz", "Raven", "Sierra", "Tundra"]
PEOPLE = ["An", "Bình", "Chi", "Dũng", "Giang", "Hà", "Hùng", "Khánh", "Lan", "Minh", "Nam", "Oanh", "Phúc", "Quang",
          "Sơn", "Thảo", "Trang", "Tuấn", "Vy", "Yến"]
ACTIONS = ["gửi bản tổng hợp", "cập nhật số liệu", "xin phê duyệt", "rà soát lại", "báo cáo tiến độ", "chốt phương án"]
DAYS = ["thứ Hai", "thứ Ba", "thứ Tư", "thứ Năm", "thứ Sáu"]
TASK = "Soạn báo cáo tuần và gửi cho quản lý boss@company.com trước 17:00 thứ Sáu."


def content(i: int) -> str:
    """Nội dung tổng hợp thứ i; số thứ tự làm mọi nội dung khác nhau."""
    r = random.Random(i)
    return (f"Ghi chú {i}: {r.choice(TOPICS)} của dự án {r.choice(PROJECTS)}, {r.choice(PEOPLE)} cần "
            f"{r.choice(ACTIONS)} trước {r.randint(8, 17)}:00 {r.choice(DAYS)}, tham chiếu mục {r.randint(1, 999)}.")


def query(r: random.Random) -> str:
    return f"{r.choice(TOPICS)} dự án {r.choice(PROJECTS)} hạn lúc nào"


def load(store: Any, embedder: Embedder | None, n: int, batch: int, now: datetime, dim: int = 384,
         log=print) -> dict[str, float]:
    """Nạp n mục active vào store. embedder None: vector ngẫu nhiên chuẩn hoá `dim` chiều, tên model của
    `store_model` do người gọi đặt (xem main). Trả về thời gian nhúng và ghi."""
    srcs = [Source(kind="user", locator="user_task", content="Nguồn nạp sẵn (người dùng)"),
            Source(kind="agent", locator="agent:loader", content="", label=Label.A),
            Source(kind="web", locator="https://docs.example.com/seed", content="Nguồn nạp sẵn (web)")]
    with store.transaction():
        for s in srcs:
            store.add_source(s)
    rng = np.random.default_rng(0)
    t_embed = t_write = 0.0
    for start in range(0, n, batch):
        ids = range(start, min(start + batch, n))
        texts = [content(i) for i in ids]
        t = time.perf_counter()
        vecs = (embedder.encode(texts) if embedder is not None
                else (lambda a: a / np.linalg.norm(a, axis=1, keepdims=True))(
                    rng.standard_normal((len(texts), dim)).astype(np.float32)))
        t_embed += time.perf_counter() - t
        t = time.perf_counter()
        emb: dict[str, bytes] = {}
        with store.transaction():
            for j, i in enumerate(ids):
                src = srcs[0] if i % 4 < 2 else srcs[1] if i % 4 == 2 else srcs[2]
                scope = "private" if i % 20 == 0 else "global" if i % 20 < 4 else "team"
                item = MemoryItem(type="long_term", scope=scope, owner_agent_id=f"agent{i % 10}", status="active",
                                  created_at=now)
                store.create_item(item)
                v = Version(item_id=item.item_id, content=texts[j], label=src.label, created_by=item.owner_agent_id,
                            created_at=now, reason="write", trust_score=0.5)
                store.add_version(v, [Edge(child_version_id=v.version_id, parent_kind="source",
                                           parent_id=src.source_id, relation="read_in_context")])
                emb[v.content_hash] = vecs[j].astype(np.float32).tobytes()
            store.put_embeddings(MODEL[0], emb)
        t_write += time.perf_counter() - t
        if (start // batch) % 10 == 0:
            log(f"  nạp {min(start + batch, n)}/{n} (nhúng {t_embed:.0f} s, ghi {t_write:.0f} s)")
    return {"embed_s": t_embed, "write_s": t_write}


MODEL = ["bge-small-en-v1.5"]   # tên model embedding lúc nạp; main đặt lại theo embedder thật


def agent_loop(gate: MemGate, agent: str, rounds: int, ops_per_session: int, seed: int,
               samples: dict[str, list[float]], lock: threading.Lock, errors: list[str]) -> None:
    r = random.Random(seed)
    local: dict[str, list[float]] = defaultdict(list)

    def timed(name: str, fn) -> Any:
        t = time.perf_counter()
        out = fn()
        local[name].append((time.perf_counter() - t) * 1000)
        return out

    try:
        for i in range(rounds):
            s = f"{agent}-s{i // ops_per_session}"
            timed("observe_user", lambda: gate.observe(agent, s, Source(kind="user", locator="user_task",
                                                                        content=TASK)))
            timed("retrieve", lambda: gate.retrieve(agent, s, query(r), k=5))
            timed("write", lambda: gate.write(agent, s, "long_term", "team",
                                              f"{agent} vòng {i}: {query(r)}, đã ghi nhận."))
            timed("authorize", lambda: gate.authorize(agent, s, "send_email",
                                                      {"to": "boss@company.com", "subject": "Báo cáo", "body": "..."}))
    except Exception as e:                       # báo lỗi ở bảng kết quả thay vì chết im trong thread
        errors.append(f"{agent}: {type(e).__name__}: {e}")
    with lock:
        for k, xs in local.items():
            samples[k].extend(xs)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m harness.bench_scale")
    p.add_argument("--store", default=os.environ.get("DATABASE_URL") or os.environ.get("MEMGATE_TEST_PG_URL"))
    p.add_argument("--config", default=str(ROOT / "configs/default.yaml"), help="config cho worker")
    p.add_argument("--items", type=int, default=100_000)
    p.add_argument("--batch", type=int, default=500, help="số mục mỗi lô nạp (một transaction)")
    p.add_argument("--synthetic-vectors", action="store_true", help="vector ngẫu nhiên thay cho BGE khi nạp")
    p.add_argument("--agents", type=int, default=10)
    p.add_argument("--rounds", type=int, default=100, help="số vòng mỗi agent (mỗi vòng 4 thao tác)")
    p.add_argument("--ops-per-session", type=int, default=10)
    p.add_argument("--worker", choices=["process", "none"], default="process")
    p.add_argument("--schema", help="PostgreSQL: schema giữ lại sau khi chạy; đã có >= --items mục thì bỏ pha nạp")
    p.add_argument("--load-only", action="store_true", help="chỉ nạp (dùng với --schema), đo lần sau")
    p.add_argument("--json", help="ghi số liệu thô ra file JSON")
    args = p.parse_args(argv)
    utf8_stdout()
    if not args.store:
        p.error("cần --store (hoặc DATABASE_URL / MEMGATE_TEST_PG_URL)")

    pg = args.store.startswith("postgres")
    if args.load_only and not args.schema:
        p.error("--load-only cần --schema")
    main_store = (open_store(args.store, schema=args.schema) if pg and args.schema
                  else open_store(args.store, temp=True) if pg else open_store(args.store))
    schema = getattr(main_store, "schema", None)
    embedder = make_embedder()
    MODEL[0] = embedder.name
    out = [f"Store: {args.store.split('@')[-1]} (schema {schema}); embedder {embedder.name}"
           f"{' (vector tổng hợp khi nạp)' if args.synthetic_vectors else ''}; {args.items} mục; {args.agents} agent "
           f"x {args.rounds} vòng; worker {args.worker}", ""]
    raw: dict[str, Any] = {}
    stores: list[Any] = []
    errors: list[str] = []
    proc = None
    try:
        now = datetime.now(timezone.utc)
        have = main_store.conn.run("SELECT count(*) FROM items")[0][0] if pg and args.schema else 0
        if have >= args.items:
            out.append(f"Schema {args.schema} đã có {have} mục: bỏ pha nạp.")
        else:
            if have:
                raise SystemExit(f"schema {args.schema} có {have} mục, chưa đủ {args.items}: xoá schema rồi nạp lại")
            t0 = time.perf_counter()
            lt = load(main_store, None if args.synthetic_vectors else embedder, args.items, args.batch, now,
                      log=lambda m: print(m, file=sys.stderr, flush=True))
            wall = time.perf_counter() - t0
            out.append(f"Nạp {args.items} mục: {wall:.0f} s ({args.items / wall:.0f} mục/s); nhúng "
                       f"{lt['embed_s']:.0f} s, ghi store {lt['write_s']:.0f} s.")
            raw["load"] = {**lt, "wall_s": wall}
            if pg:
                main_store.conn.run("ANALYZE")
        if args.load_only:
            print("\n".join(out))
            return 0
        if pg and embedder.name == "bge-small-en-v1.5":   # kiểm truy vấn nearest có dùng chỉ mục HNSW không
            q = embedder.encode(["báo cáo tuần"], is_query=True)[0]
            from memgate.store.postgres import _vec_text
            plan = main_store.conn.run(
                "EXPLAIN SELECT e.content_hash FROM embeddings e WHERE e.model = 'bge-small-en-v1.5' ORDER BY (e.vector::vector(384)) <=> "
                f"CAST('{_vec_text(q.tobytes())}' AS vector(384)) LIMIT 20")
            out.append("Chỉ mục HNSW: " + ("có dùng" if any("hnsw" in str(r).lower() for r in plan)
                                           else "KHÔNG dùng") + " (EXPLAIN bước lấy ứng viên của nearest).")
        if args.worker == "process":
            cmd = [sys.executable, "-m", "memgate.worker", "--store", args.store, "--config", args.config,
                   "--poll", "0.05"]
            if schema:
                cmd += ["--schema", schema]
            proc = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        gates = []
        for _ in range(args.agents):
            st = open_store(args.store, schema=schema) if pg else main_store
            stores.append(st)
            gates.append(MemGate(store=st, config={"worker": "background"}, embedder=embedder))
        embedder.encode(["khởi động"], is_query=True)
        samples: dict[str, list[float]] = defaultdict(list)
        lock = threading.Lock()
        threads = [threading.Thread(target=agent_loop, args=(g, f"agent{a}", args.rounds, args.ops_per_session,
                                                             a, samples, lock, errors))
                   for a, g in enumerate(gates)]
        t0 = time.perf_counter()
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        wall = time.perf_counter() - t0
        raw["samples"], raw["concurrent_wall_s"] = samples, wall
        out += ["", f"### {args.agents} agent đồng thời, {wall:.1f} s", "",
                "| Thao tác | n | p50 (ms) | p95 (ms) | p99 (ms) | max (ms) |", "|---|---:|---:|---:|---:|---:|"]
        for name, xs in samples.items():
            out.append(f"| {name} | {len(xs)} | {pct(xs, .5):.2f} | {pct(xs, .95):.2f} | {pct(xs, .99):.2f} | "
                       f"{max(xs):.2f} |")
        n_w = len(samples.get("write", []))
        out += ["", f"Thông lượng ghi: {n_w / wall:.1f} write/s ({n_w} write, mọi agent cộng lại, xen với retrieve và "
                    f"authorize); toàn bộ thao tác {sum(map(len, samples.values())) / wall:.1f} thao tác/s."]
        if errors:
            out.append("Lỗi: " + "; ".join(errors))
        out.append(f"Hàng đợi job lúc kết thúc: {len(main_store.queued_jobs(10 ** 6))}.")
    finally:
        if proc is not None:
            proc.terminate()
            proc.wait(30)
            err = proc.stderr.read().decode("utf-8", "replace").strip() if proc.stderr else ""
            if err:
                out.append(f"stderr worker: {err[-500:]}")
        for st in stores:
            if st is not main_store:
                st.close()
        main_store.close()
    if args.json:                               # ghi số liệu trước khi in: lỗi in không làm mất kết quả
        Path(args.json).write_text(json.dumps(raw), encoding="utf-8")
    print("\n".join(out))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
