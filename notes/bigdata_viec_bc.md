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

C (8/8 lần) và B2 đã xong lúc 03:44 ngày 21/12; kết quả và nhận xét ở báo cáo
`notes/bench/2026-12-21_B_viec_BC.md`, bảng ở `results/bigdata/summary.md`. Trạng thái: chờ thành viên còn lại duyệt;
M1 chỉ tính sau khi duyệt.

C ở N = 4, 8 đo lại 21/12 11:04–11:26 sau khi merge `bench-a` b1daf4b (sửa deadlock worker): 3,97 và
3,20 job/s, deadlock 24 trước / 24 sau (`pg_stat_database`), không có deadlock mới. Số đo đầu ở 4, 8 bị thay.

Chạy lại C hoặc B2 nếu cần: lệnh ở mục "Đã xong" và trong báo cáo. D2 ở 10k đã chạy 21/12 (`results/bigdata/s10k.json`, mục D2 trong báo cáo). Còn lại sau M1 (theo lịch): bench1m (tuỳ chọn, cần
`maintenance_work_mem` ≥ 2 GB), B1 cho schema của bench an toàn (chưa biết tên schema), số tool call từ trace cho B1,
và (nếu cần kết luận nút thắt; hiện chưa kết luận) chạy lại C ở N = 4, 8 kèm `scripts/resources.py`.
