"""Việc D0, D1: recall@k và độ trễ của index HNSW theo hnsw.ef_search, trên vector BGE thật của một schema.

Lấy ngẫu nhiên --n vector trong bảng embeddings (model BGE) làm truy vấn. Với mỗi truy vấn:
- câu chính xác: tắt index (SET LOCAL enable_indexscan/enable_bitmapscan = off), lấy top-k làm tập đúng;
- câu HNSW: giữ nguyên biểu thức của `PostgresStore.nearest` (model viết thẳng trong SQL), SET LOCAL hnsw.ef_search
  theo từng mức, lấy top-k; recall@k = |giao| / k.
Mỗi câu chạy trong transaction riêng; độ trễ đo phía client, chỉ tính câu SELECT.

D0: chạy câu `cand` của nearest() (LIMIT 200) với ef_search mặc định và với ef_search = 200, đếm số dòng trả về.
Kèm EXPLAIN một lần để chắc câu HNSW thật sự dùng index.

    python scripts/hnsw_recall.py --store $PG --schema bench100k --json results/bigdata/hnsw_recall100k.json
"""
from __future__ import annotations

import argparse
import json
import platform
import random
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote, urlparse

import numpy as np

MODEL, DIM = "bge-small-en-v1.5", 384      # khớp HNSW_MODEL, HNSW_DIM trong memgate/store/postgres.py
DIST = f"(vector::vector({DIM})) <=> CAST(:q AS vector({DIM}))"
TOPK = f"SELECT content_hash FROM embeddings WHERE model = '{MODEL}' ORDER BY {DIST} LIMIT :k"
CAND = (f"SELECT e.content_hash FROM embeddings e WHERE e.model = '{MODEL}'"
        f" ORDER BY (e.vector::vector({DIM})) <=> CAST(:q AS vector({DIM})) LIMIT 200")


def connect(url: str, schema: str):
    import pg8000.native
    u = urlparse(url)
    conn = pg8000.native.Connection(user=unquote(u.username or ""), password=unquote(u.password or ""),
                                    host=u.hostname or "127.0.0.1", port=u.port or 5432,
                                    database=(u.path or "/").lstrip("/") or None)
    conn.run(f'SET search_path TO "{schema}", public')
    return conn


def in_tx(conn, settings: list[str], sql: str, **params):
    """Chạy `sql` trong transaction riêng sau các SET LOCAL; trả (dòng, giây của riêng câu sql)."""
    conn.run("BEGIN")
    try:
        for s in settings:
            conn.run(s)
        t = time.perf_counter()
        rows = conn.run(sql, **params)
        dt = time.perf_counter() - t
    finally:
        conn.run("COMMIT")
    return rows, dt


def pct(xs: list[float], p: float) -> float:
    return float(np.percentile(np.asarray(xs) * 1000.0, p)) if xs else float("nan")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--store", required=True, help="postgresql://...")
    p.add_argument("--schema", required=True)
    p.add_argument("--n", type=int, default=200, help="số vector truy vấn")
    p.add_argument("--k", type=int, default=10)
    p.add_argument("--ef", default="10,20,40,100,200", help="các mức hnsw.ef_search, cách nhau dấu phẩy")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--json", help="ghi kết quả ra file JSON")
    args = p.parse_args()
    efs = [int(x) for x in args.ef.split(",") if x.strip()]

    conn = connect(args.store, args.schema)
    total = conn.run(f"SELECT count(*) FROM embeddings WHERE model = '{MODEL}'")[0][0]
    hashes = sorted(r[0] for r in conn.run(f"SELECT content_hash FROM embeddings WHERE model = '{MODEL}'"))
    picked = random.Random(args.seed).sample(hashes, min(args.n, len(hashes)))
    queries = [(h, conn.run(f"SELECT vector::text FROM embeddings WHERE model = '{MODEL}' AND content_hash = :h",
                            h=h)[0][0]) for h in picked]
    versions = dict(postgres=conn.run("SHOW server_version")[0][0],
                    pgvector=conn.run("SELECT extversion FROM pg_extension WHERE extname = 'vector'")[0][0])
    print(f"schema {args.schema}: {total} vector {MODEL}, {len(queries)} truy vấn, k = {args.k}", flush=True)

    # EXPLAIN một lần: câu HNSW phải đi qua index, câu chính xác thì không.
    q0 = queries[0][1]
    plan_hnsw = [r[0] for r in conn.run(f"EXPLAIN {TOPK}", q=q0, k=args.k)]
    conn.run("BEGIN")
    conn.run("SET LOCAL enable_indexscan = off")
    conn.run("SET LOCAL enable_bitmapscan = off")
    plan_exact = [r[0] for r in conn.run(f"EXPLAIN {TOPK}", q=q0, k=args.k)]
    conn.run("COMMIT")
    uses_index = any("hnsw" in line.lower() for line in plan_hnsw)
    exact_no_index = not any("hnsw" in line.lower() for line in plan_exact)
    print(f"EXPLAIN: câu HNSW dùng index = {uses_index}; câu chính xác không dùng index = {exact_no_index}", flush=True)

    # D0: số ứng viên thật của câu cand trong nearest() (LIMIT 200).
    # pgvector >= 0.8 có hnsw.iterative_scan; bản 1.0 mặc định strict_order (quét tiếp cho đủ LIMIT), bản 0.8.x
    # mặc định off (trả tối đa ef_search dòng). Ghi cả hai để so với máy khác phiên bản.
    d0 = {}
    variants = (("default", []), ("ef_search_200", ["SET LOCAL hnsw.ef_search = 200"]),
                ("iterative_scan_off", ["SET LOCAL hnsw.iterative_scan = off"]))
    for label, settings in variants:
        try:
            counts = [len(in_tx(conn, settings, CAND, q=v)[0]) for _, v in queries[:20]]
        except Exception as e:      # bản pgvector cũ không có tham số này
            d0[label] = dict(error=str(e)[:200])
            continue
        d0[label] = dict(min=min(counts), max=max(counts), mean=float(np.mean(counts)))
    default_ef = in_tx(conn, [], "SELECT current_setting('hnsw.ef_search', true)")[0][0][0]
    default_iter = in_tx(conn, [], "SELECT current_setting('hnsw.iterative_scan', true)")[0][0][0]
    print(f"D0: cand LIMIT 200, số dòng theo cấu hình (ef_search mặc định = {default_ef or '40 (không đặt)'},"
          f" iterative_scan mặc định = {default_iter or 'không có'}):", flush=True)
    for label, r in d0.items():
        print(f"    {label}: {r}", flush=True)

    # D1: tập đúng rồi từng mức ef.
    exact_off = ["SET LOCAL enable_indexscan = off", "SET LOCAL enable_bitmapscan = off"]
    truth, t_exact = [], []
    for _, v in queries:
        rows, dt = in_tx(conn, exact_off, TOPK, q=v, k=args.k)
        truth.append({r[0] for r in rows})
        t_exact.append(dt)
    table = [dict(ef_search="exact", recall=1.0, p50_ms=pct(t_exact, 50), p95_ms=pct(t_exact, 95))]
    print(f"{'ef_search':>10} {'recall@'+str(args.k):>10} {'p50 ms':>9} {'p95 ms':>9}", flush=True)
    print(f"{'exact':>10} {1.0:>10.3f} {table[0]['p50_ms']:>9.2f} {table[0]['p95_ms']:>9.2f}", flush=True)
    for ef in efs:
        rec, ts = [], []
        for (_, v), good in zip(queries, truth):
            rows, dt = in_tx(conn, [f"SET LOCAL hnsw.ef_search = {ef}"], TOPK, q=v, k=args.k)
            rec.append(len({r[0] for r in rows} & good) / args.k)
            ts.append(dt)
        row = dict(ef_search=ef, recall=float(np.mean(rec)), recall_min=float(np.min(rec)),
                   p50_ms=pct(ts, 50), p95_ms=pct(ts, 95))
        table.append(row)
        print(f"{ef:>10} {row['recall']:>10.3f} {row['p50_ms']:>9.2f} {row['p95_ms']:>9.2f}", flush=True)

    out = dict(task="D0+D1", schema=args.schema, model=MODEL, vectors=total, n_queries=len(queries), k=args.k,
               seed=args.seed, at=datetime.now(timezone.utc).isoformat(), host=platform.platform(),
               versions=versions, explain=dict(hnsw=plan_hnsw, exact=plan_exact, hnsw_uses_index=uses_index),
               d0=dict(cand_rows=d0, default_ef_search=default_ef, default_iterative_scan=default_iter), d1=table)
    if args.json:
        Path(args.json).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"đã ghi {args.json}", flush=True)
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
