"""Recall@10 của HNSW có phụ thuộc lần dựng chỉ mục không: đo trên chỉ mục sẵn có của bench100k, rồi chép vector sang
schema tạm, dựng lại chỉ mục và đo lại với cùng 200 truy vấn (seed 0, như scripts/hnsw_recall.py). Schema tạm tự xoá.

    python scripts/hnsw_rebuild.py [maintenance_work_mem, vd 512MB]      # có tham số: dựng một tiến trình
"""
import sys
import random, pg8000.native, time
c=pg8000.native.Connection(user="memgate",password="memgate",host="127.0.0.1",port=5432,database="memgate")
c.run("SET search_path TO bench100k, public")
M="bge-small-en-v1.5"; S="rv_hnsw_tmp"
print("mwm",c.run("SHOW maintenance_work_mem")[0][0],"parallel",c.run("SHOW max_parallel_maintenance_workers")[0][0],"idx",c.run("SELECT pg_size_pretty(pg_relation_size('bench100k.idx_embeddings_bge_hnsw'))")[0][0],flush=True)
hs=sorted(r[0] for r in c.run(f"SELECT content_hash FROM embeddings WHERE model='{M}'"))
qs=random.Random(0).sample(hs,200)
def topk(t): return f"SELECT content_hash FROM {t} WHERE model='{M}' ORDER BY (vector::vector(384)) <=> CAST(:q AS vector(384)) LIMIT 10"
vs=[c.run(f"SELECT vector::text FROM embeddings WHERE model='{M}' AND content_hash=:h",h=h)[0][0] for h in qs]
truth=[]
for v in vs:
    c.run("BEGIN"); c.run("SET LOCAL enable_indexscan=off"); c.run("SET LOCAL enable_bitmapscan=off")
    truth.append({r[0] for r in c.run(topk("embeddings"),q=v)}); c.run("COMMIT")
def ev(t):
    for ef in (10,20,40,100,200):
        c.run("BEGIN"); c.run(f"SET LOCAL hnsw.ef_search={ef}")
        r=[len({x[0] for x in c.run(topk(t),q=v)}&g) for v,g in zip(vs,truth)]; c.run("COMMIT")
        print(f"  {t[:22]:22s} ef {ef:3d} recall {sum(r)/2000:.4f}  truot ca 10: {sum(x==0 for x in r)}  <10: {sum(x<10 for x in r)}",flush=True)
ev("embeddings")
if len(sys.argv) > 1:
    c.run(f"SET maintenance_work_mem = '{sys.argv[1]}'")
    c.run("SET max_parallel_maintenance_workers = 0")
c.run(f"CREATE SCHEMA {S}")
try:
    c.run(f"CREATE UNLOGGED TABLE {S}.e AS SELECT model,content_hash,vector FROM embeddings WHERE model='{M}'")
    t=time.time(); c.run(f"CREATE INDEX e_h ON {S}.e USING hnsw ((vector::vector(384)) vector_cosine_ops) WHERE model='{M}'"); print(f"dung index {time.time()-t:.0f}s",[n[1] for n in c.notices][-3:] if c.notices and isinstance(c.notices[0],tuple) else [ {k:v for k,v in dict(n).items() if k in(b'M',b'D')} for n in c.notices],flush=True)
    c.run(f"ANALYZE {S}.e"); ev(S+".e")
finally:
    c.run(f"DROP SCHEMA {S} CASCADE"); print("da xoa bang tam")
