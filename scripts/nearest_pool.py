"""Đếm số lần Store.nearest phải quét chính xác lại vì pool HNSW sau khi lọc còn < k mục (k = 20 như retrieve k=5).
Chỉ đọc bench100k. Chạy từ gốc repo: python scripts/nearest_pool.py"""
import sys,time,statistics as st
sys.path.insert(0,".")
import numpy as np
from memgate.store import open_store
from memgate.models import Label
s=open_store("postgresql://memgate:memgate@127.0.0.1:5432/memgate",schema="bench100k")
M="bge-small-en-v1.5"
hs=[r["content_hash"] for r in s._rows("SELECT content_hash FROM embeddings WHERE model=:m ORDER BY md5(content_hash) LIMIT 200",m=M)]
vec=s.get_embeddings(M,hs); calls=[]; orig=s._rows
def rows(sql,**p):
    t=time.perf_counter(); r=orig(sql,**p); calls.append(("cand" if "WITH cand" in sql else "exact",len(r),(time.perf_counter()-t)*1e3)); return r
s._rows=rows; t0=time.time(); done=0
for h in hs:
    if time.time()-t0>35: break
    s.nearest(M,np.frombuffer(vec[h],dtype=np.float32),["private","team","global"],Label.U,agent="agent0",k=20); done+=1
c=[x for x in calls if x[0]=="cand"]; e=[x for x in calls if x[0]=="exact"]
print("truy van",done,"cand",len(c),"tra du 20:",sum(x[1]>=20 for x in c),"min/tb dong",min(x[1] for x in c),st.mean(x[1] for x in c),"ms p50",st.median(x[2] for x in c))
print("phai quet chinh xac",len(e),"ms p50",st.median([x[2] for x in e]) if e else None)
