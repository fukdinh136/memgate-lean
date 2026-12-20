# Big Data trên máy B (việc B, C, kèm D0, D1): trạng thái và cách làm tiếp

Nhánh `bench-b-viec-bc`. Báo cáo lần chạy: `notes/bench/2026-12-21_B_viec_BC.md`. M1 chỉ tính sau khi việc B, C
xong và thành viên còn lại duyệt.

Kế hoạch gốc: artifact "MemGate: kế hoạch hoàn thiện báo cáo đến đêm thứ Ba" (mốc M1–M5, việc A–E). File này ghi
những gì đã chạy trên máy B, kết quả, và lệnh để chạy tiếp nếu bị ngắt giữa chừng. Số liệu thô trong
`results/bigdata/`; bảng tổng hợp sinh bằng `python scripts/summarize_bigdata.py` (ghi `results/bigdata/summary.md`).

## Máy B

Apple M5, 10 lõi, 16 GB RAM, macOS; Docker Desktop cấp 10 CPU, 7,7 GB RAM; đĩa trống 206 GB. PostgreSQL 17.12
(container `infra-postgres-1`, image `pgvector/pgvector:pg17`), **pgvector 1.0.0**, `maintenance_work_mem` 64 MB.
Cụm k8s `chande-local` trên cùng Docker đã scale về 0 trước khi chạy C chính thức (lần xả thử `results/bigdata/trial/`
chạy khi cụm còn bật).

## Môi trường

```sh
python3 -m venv .venv
.venv/bin/pip install -e '.[ml,postgres,dev,analysis]' psutil 'tokenizers<1'
export PG=postgresql://memgate:memgate@127.0.0.1:5432/memgate MEMGATE_EMBED_MODEL=onnx
```

`tokenizers` 1.0.0 bỏ `Tokenizer.enable_truncation` mà `memgate/embed.py` dùng, nên phải ghim `<1` (đã chạy với 0.23.3).

Khôi phục `bench100k` (pg_restore 15 của Homebrew không đọc được dump 1.16, dùng pg_restore 17 trong container):

```sh
docker cp bench100k.dump infra-postgres-1:/tmp/b.dump
docker exec infra-postgres-1 pg_restore -U memgate -d memgate --no-owner -j 4 /tmp/b.dump
docker exec infra-postgres-1 rm /tmp/b.dump
```

Kiểm: `103300|101000` (items|embeddings), 318.655 cạnh, 3.300 job (885 queued). Mất 49 s.

`bench10k`: `python -m harness.bench_scale --store $PG --schema bench10k --items 10000 --load-only` (BGE thật,
69 s, 144 mục/s).

## Đã xong

| Việc | Script | Kết quả |
|---|---|---|
| D0 | `scripts/hnsw_recall.py` | `results/bigdata/hnsw_recall{100k,10k}.json` |
| D1 | `scripts/hnsw_recall.py` | như trên |
| B1 | `scripts/volume.py` | `results/bigdata/volume.json` |
| C (script) | `scripts/drain.py`, `scripts/run_c.sh` | lần thử `results/bigdata/trial/` |
| B2 (script) | `scripts/resources.py` | chưa có số |

**D0 khác máy A.** Câu `cand` của `nearest()` (LIMIT 200) trả đủ 200 dòng trên máy B, vì pgvector 1.0.0 mặc định
`hnsw.iterative_scan = strict_order` (quét tiếp cho đủ LIMIT). Đặt `hnsw.iterative_scan = off` thì trả 40 dòng,
đúng như máy A (pgvector 0.8.7, chế độ này mặc định tắt). Tag `pgvector/pgvector:pg17` hiện kéo về bản 1.0.0, nên
phát hiện "pool thực tế là 40" phụ thuộc phiên bản pgvector; VI-G phải ghi rõ phiên bản.

**D1, bench100k (101.000 vector BGE, 200 truy vấn, k = 10):**

| ef_search | Recall@10 | p50 (ms) | p95 (ms) |
|---|---:|---:|---:|
| Chính xác (không index) | 1,000 | 23,42 | 27,50 |
| 10 | 0,940 | 1,02 | 2,03 |
| 20 | 0,963 | 0,97 | 1,48 |
| 40 (mặc định) | 0,978 | 1,12 | 1,55 |
| 100 | 0,989 | 1,58 | 2,42 |
| 200 | 0,989 | 2,21 | 3,09 |

bench10k: recall 1,000 từ ef = 40.

**B1:** bench100k 538 MB, bench10k 50 MB, database 686 MB; cache LLM 45.040 lời gọi, 22,2 triệu token vào,
4,0 triệu token ra.

**C, lần thử** (1 worker, 1.000 job embed, k8s còn bật): xả 489 s, 2,04 job/s, CPU máy 41,5%. Mỗi worker
(mDeBERTa NLI + BGE) chiếm khoảng 550 MB RSS.

## Đang chạy / còn lại

1. **C:** `PG=$PG scripts/run_c.sh "1 2 4 8" "1 2"`. Mỗi lần: DROP SCHEMA wqN, nạp 10k mục vector tổng hợp,
   10 agent × 100 vòng (`--worker none`, `--run-id wq`), xả bằng N worker. Kết quả `results/bigdata/wq{N}-r{R}-*`.
   Bị ngắt giữa chừng: xem file `wq*-r*-drain.json` nào đã có, chạy lại các mức còn thiếu, ví dụ
   `scripts/run_c.sh "4 8" "1 2"` (mỗi lần tự dựng lại schema, không cần dọn tay).
2. **B2:** chạy sau C, không chạy song song:

   ```sh
   python -m harness.bench_scale --store $PG --from-schema bench100k --items 100000 --run-id b2r1 \
     --json results/bigdata/scale100k.json > results/bigdata/scale100k.log 2>&1 & BPID=$!
   python scripts/resources.py --csv results/bigdata/res100k.csv --json results/bigdata/res100k.json --until-pid $BPID
   ```

   `scale100k.json` cũng là điểm 100k của D2.
3. `python scripts/summarize_bigdata.py`, rồi commit `results/bigdata/` và `results/bigdata/summary.md`.
4. Chưa làm (sau M1, theo lịch): D2 ở 10k (`--from-schema bench10k --items 10000 --json results/bigdata/s10k.json`),
   bench1m (tuỳ chọn, cần `maintenance_work_mem` ≥ 2 GB), B1 cho schema của bench an toàn (chưa biết tên schema),
   số tool call từ trace cho B1.
