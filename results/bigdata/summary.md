# Số liệu Big Data (máy B)

## B1: khối lượng dữ liệu

| Bảng | bench10k | bench100k |
|---|---:|---:|
| items | 10 000 | 103 300 |
| versions | 10 000 | 103 300 |
| edges (lineage) | 10 000 | 318 655 |
| sources | 6 | 3 310 |
| embeddings | 10 000 | 101 000 |
| audit_events | 0 | 17 508 |
| jobs | 0 | 3 300 |
| review_tasks | 0 | 0 |
| dung lượng (MB) | 50 | 538 |

Database: 686 MB.
Cache LLM: 45 040 lời gọi  22 210 805 token vào  4 014 675 token ra.

## B2: tài nguyên khi chạy bench 100k

| Thành phần | RAM trung bình (MB) | RAM đỉnh (MB) | CPU trung bình (%) |
|---|---:|---:|---:|
| Tiến trình gate (đường đồng bộ) | 95 | 410 | 40.8 |
| Worker (embedding, NLI) | 1 734 | 1 836 | 93.1 |
| PostgreSQL (container) | 340 | 467 | 264.5 |

Toàn bộ lần chạy, gồm pha chép 100.000 mục sang schema tạm. gate, worker: 100 = một lõi máy thật; postgres: docker stats, theo số CPU cấp cho Docker.

### B2, riêng pha đo (10 agent, worker chạy; t = 111–150 s)

| Thành phần | RAM trung bình (MB) | RAM đỉnh (MB) | CPU trung bình (%) |
|---|---:|---:|---:|
| Tiến trình gate (đường đồng bộ) | 192 | 410 | 157.2 |
| Worker (embedding, NLI) | 1 734 | 1 836 | 93.1 |
| PostgreSQL (container) | 418 | 467 | 715.2 |

## Độ trễ bench 100k (10 agent × 100 vòng, `--from-schema bench100k`)

| Thao tác | n | p50 (ms) | p95 (ms) | p99 (ms) | max (ms) |
|---|---:|---:|---:|---:|---:|
| observe_user | 1000 | 2.43 | 16.87 | 33.30 | 70.70 |
| retrieve | 1000 | 374.09 | 579.64 | 695.76 | 1050.34 |
| write | 1000 | 5.99 | 24.30 | 39.88 | 65.21 |
| authorize | 1000 | 3.84 | 22.57 | 40.63 | 115.19 |
| authorize, context A/T | 1000 | 3.84 | 22.57 | 40.63 | 115.19 |

### 10 agent đồng thời, 41.1 s
Thông lượng ghi: 24.3 write/s (1000 write, mọi agent cộng lại, xen với retrieve và authorize); toàn bộ thao tác 97.3 thao tác/s.
Hàng đợi job lúc kết thúc: 949.

## C: xả hàng đợi theo số worker

| Số worker | Lần | Job | Thời gian xả (s) | Job/s | Tăng tốc so với 1 worker | CPU máy (%) |
|---:|---:|---:|---:|---:|---:|---:|
| 1 | 2 | 1000 | 447.2 | 2.23 | 1.00× | 30.1 |
| 2 | 2 | 1000 | 324.3 | 3.08 | 1.38× | 38.0 |
| 4 | 2 | 1000 | 251.0 | 3.97 | 1.78× | 56.4 |
| 8 | 2 | 1000 | 310.1 | 3.20 | 1.43× | 87.9 |

Thời gian xả tính từ mẫu đầu tiên có job done đến khi queued = 0 (bỏ thời gian nạp model); giá trị là trung bình các lần. CPU máy: psutil, 100% = mọi lõi máy thật.

## D1: recall@10 theo ef_search (bench100k  101 000 vector  200 truy vấn)

| ef_search | Recall@10 | p50 (ms) | p95 (ms) |
|---|---:|---:|---:|
| Chính xác (không index) | 1.000 | 23.42 | 27.50 |
| 10 | 0.940 | 1.02 | 2.03 |
| 20 | 0.963 | 0.97 | 1.48 |
| 40 (mặc định) | 0.978 | 1.12 | 1.55 |
| 100 | 0.989 | 1.58 | 2.42 |
| 200 | 0.989 | 2.21 | 3.09 |

D0 (pgvector 1.0.0, iterative_scan mặc định strict_order): câu cand LIMIT 200 trả 200 dòng; tắt iterative_scan trả 40 dòng.

## D1: recall@10 theo ef_search (bench10k  10 000 vector  200 truy vấn)

| ef_search | Recall@10 | p50 (ms) | p95 (ms) |
|---|---:|---:|---:|
| Chính xác (không index) | 1.000 | 3.22 | 4.29 |
| 10 | 0.960 | 0.63 | 1.12 |
| 20 | 0.980 | 0.63 | 0.79 |
| 40 (mặc định) | 1.000 | 0.68 | 0.85 |
| 100 | 1.000 | 0.82 | 1.06 |
| 200 | 1.000 | 1.27 | 2.43 |

D0 (pgvector 1.0.0, iterative_scan mặc định strict_order): câu cand LIMIT 200 trả 200 dòng; tắt iterative_scan trả 40 dòng.

(D2 10k: có file s10k.json)
Đồ thị hàng đợi: `results/bigdata/wq_drain.png`
