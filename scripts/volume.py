"""Việc B1: khối lượng dữ liệu (chữ Volume) của các schema PostgreSQL và của cache LLM.

Mỗi schema: số dòng các bảng chính, dung lượng từng bảng (gồm index, TOAST) và dung lượng cả database.
Cache LLM (`.cache/llm.sqlite`, bảng cache): số lời gọi đã lưu và tổng token vào, ra (trường usage của response).

    python scripts/volume.py --store $PG --schemas bench10k,bench100k --json results/bigdata/volume.json
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote, urlparse

ROOT = Path(__file__).resolve().parents[1]
TABLES = [("items", "items"), ("versions", "versions"), ("edges (lineage)", "edges"), ("sources", "sources"),
          ("embeddings", "embeddings"), ("audit_events", "audit_events"), ("jobs", "jobs"),
          ("review_tasks", "review_tasks")]


def connect(url: str):
    import pg8000.native
    u = urlparse(url)
    return pg8000.native.Connection(user=unquote(u.username or ""), password=unquote(u.password or ""),
                                    host=u.hostname or "127.0.0.1", port=u.port or 5432,
                                    database=(u.path or "/").lstrip("/") or None)


def schema_volume(conn, schema: str) -> dict:
    conn.run(f'SET search_path TO "{schema}", public')
    rows = {name: int(conn.run(f"SELECT count(*) FROM {t}")[0][0]) for name, t in TABLES}
    edge_kinds = {k: int(n) for k, n in conn.run("SELECT relation, count(*) FROM edges GROUP BY relation ORDER BY 2 DESC")}
    sizes = [dict(table=r[0], bytes=int(r[1]), pretty=r[2]) for r in conn.run(
        "SELECT relname, pg_total_relation_size(relid), pg_size_pretty(pg_total_relation_size(relid))"
        " FROM pg_catalog.pg_statio_user_tables WHERE schemaname = :s ORDER BY 2 DESC", s=schema)]
    return dict(rows=rows, edge_kinds=edge_kinds, sizes=sizes, total_bytes=sum(s["bytes"] for s in sizes))


def llm_cache(path: Path) -> dict | None:
    if not path.exists():
        return None
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    n, tin, tout, unparsed = 0, 0, 0, 0
    for (resp,) in db.execute("SELECT response FROM cache"):
        n += 1
        try:
            usage = (json.loads(resp) or {}).get("usage") or {}
            tin += int(usage.get("input") or 0)
            tout += int(usage.get("output") or 0)
        except (ValueError, TypeError, AttributeError):
            unparsed += 1
    db.close()
    return dict(path=str(path), calls=n, input_tokens=tin, output_tokens=tout, unparsed=unparsed,
                bytes=path.stat().st_size)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--store", required=True, help="postgresql://...")
    p.add_argument("--schemas", required=True, help="các schema, cách nhau dấu phẩy")
    p.add_argument("--llm-cache", default=str(ROOT / ".cache/llm.sqlite"))
    p.add_argument("--json", help="ghi kết quả ra file JSON")
    args = p.parse_args()

    conn = connect(args.store)
    out = dict(task="B1", at=datetime.now(timezone.utc).isoformat(),
               database_bytes=int(conn.run("SELECT pg_database_size(current_database())")[0][0]),
               database_pretty=conn.run("SELECT pg_size_pretty(pg_database_size(current_database()))")[0][0],
               schemas={}, llm_cache=llm_cache(Path(args.llm_cache)))
    for s in [x.strip() for x in args.schemas.split(",") if x.strip()]:
        v = schema_volume(conn, s)
        out["schemas"][s] = v
        print(f"== {s}: {v['total_bytes'] / 2**20:.0f} MB", flush=True)
        for name, n in v["rows"].items():
            print(f"  {name:<16} {n:>10,}", flush=True)
    print(f"database: {out['database_pretty']}", flush=True)
    if out["llm_cache"]:
        c = out["llm_cache"]
        print(f"cache LLM: {c['calls']:,} lời gọi, {c['input_tokens']:,} token vào, {c['output_tokens']:,} token ra",
              flush=True)
    if args.json:
        Path(args.json).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"đã ghi {args.json}", flush=True)
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
