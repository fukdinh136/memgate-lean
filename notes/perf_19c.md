# Việc 19c: hiệu năng (NFR3, NFR5)

Máy: laptop Windows 11, PostgreSQL 17 + pgvector 0.8.7 trong Docker Desktop (`infra/docker-compose.yml`), embedding
`bge-small-en-v1.5` ONNX trên CPU. Đo ngày 07–08/12/2026.

## NFR3: p95 đường đồng bộ

```sh
python -m harness.bench_p95 --store postgresql://memgate:memgate@127.0.0.1:5432/memgate --n 1000 --http
```

Cấu hình mặc định (COMMIT chờ fsync), worker nền chạy song song, n = 1000 vòng × 7 thao tác sau 100 vòng khởi động.

| Thao tác | p50 (ms) | p95 (ms) | p99 (ms) |
|---|---:|---:|---:|
| observe_user | 5,13 | 7,90 | 9,73 |
| observe_web | 8,31 | 11,81 | 28,82 |
| write | 8,95 | 12,56 | 21,00 |
| authorize_clean | 8,08 | 10,78 | 16,60 |
| send_message | 8,82 | 12,06 | 32,43 |
| authorize_tainted | 8,14 | 11,16 | 22,54 |
| authorize_review | 8,49 | 11,50 | 18,04 |
| **mọi thao tác (trừ policy_check)** | **8,21** | **11,46** | 20,94 |

p95 chung 11,46 ms, khớp số 11,4 ms đã chốt (`notes/api_worker.md`): **NFR3 (p95 ≤ 10 ms) chưa đạt trên máy này**;
riêng một COMMIT rỗng đã có p95 ~7,5 ms do fsync trong VM của Docker Desktop. Overhead HTTP (ngoài NFR3): p95
+1,9–2,8 ms mỗi lời gọi.

### Đo lại với NLI mDeBERTa (12/12/2026)

Cùng lệnh, `--n 1000`, đo liền nhau hai lần chỉ khác model NLI của worker (`--config configs/nli_minilm.yaml` cho
MiniLM). Lúc đo, hai container Kubernetes khác (`fs05-*-control-plane`) chiếm khoảng 155% CPU trong cùng VM của Docker
Desktop, nên số tuyệt đối không so được với 11,46 ms ở trên: không chạy worker (`--worker none`, n = 300), p95 đã là
40,0 ms.

| Worker | p50 (ms) | p95 (ms) | p99 (ms) | Hàng đợi còn lại |
|---|---:|---:|---:|---:|
| MiniLMv2-L6 | 18,30 | 44,30 | 60,04 | 111 job |
| mDeBERTa | 19,66 | 51,10 | 79,44 | 1071 job |

NLI không nằm trên đường đồng bộ, nhưng worker cùng máy giành CPU: với mDeBERTa, p95 cao hơn khoảng 15% và worker
không theo kịp tải đo. Cần đo lại trên máy rảnh trước khi đổi số NFR3 trong báo cáo.

## NFR5: 10 agent, 100.000 mục

```sh
# nạp một lần (giữ schema bench100k), rồi đo
python -m harness.bench_scale --store postgresql://memgate:memgate@127.0.0.1:5432/memgate --schema bench100k --items 100000 --load-only
python -m harness.bench_scale --store postgresql://memgate:memgate@127.0.0.1:5432/memgate --schema bench100k --items 100000
```

Nạp: 100.000 mục nội dung tổng hợp, embedding BGE thật theo lô 500, ghi thẳng qua `Store` (không qua `MemGate.write`).
Lần nạp chạy riêng: 6.930 s (14 mục/s), trong đó nhúng 5.061 s, ghi store 1.867 s. Nhãn trộn 1/2 T, 1/4 A, 1/4 U; scope
80% team, 15% global, 5% private.

Đo: 10 thread, mỗi thread một `MemGate` với kết nối riêng, dùng chung embedder; mỗi vòng `observe` (task người dùng),
`retrieve` (k = 5), `write` (long_term team), `authorize` (send_email). 100 vòng mỗi agent, worker nền chạy song song.
Store lúc đo 100.300 mục.

| Thao tác | n | p50 (ms) | p95 (ms) | p99 (ms) |
|---|---:|---:|---:|---:|
| observe_user | 1000 | 31 | 87 | 244 |
| retrieve | 1000 | 8.266 | 12.057 | 14.014 |
| write | 1000 | 98 | 244 | 368 |
| authorize | 1000 | 56 | 140 | 266 |

10 agent chạy hết 1.000 vòng không lỗi, 872 s; thông lượng ghi 1,1 write/s (xen với retrieve, authorize), 4,6 thao
tác/s. Hàng đợi worker cuối pha đo còn 997 job (worker một tiến trình, NLI trên CPU, không theo kịp 10 agent).

Một `retrieve` đơn lẻ (không tải) ~2 s: tính lại trust score khi xếp hạng 20 ứng viên (120 lượt `related`, 60 lượt
`roots`, ~0,75 s), `unembedded_versions` quét mọi mục active (~0,47 s), `nearest` qua HNSW (~0,2 s). Dưới tải 10
agent, CPU (onnxruntime, Python) và PostgreSQL bị chia sẻ nên p50 lên ~8 s. Đặc tả NFR5 không đặt ngưỡng độ trễ;
báo cáo ghi số trên và nguyên nhân. Hướng giảm (chưa làm, ngoài đặc tả): kiểm mục chưa có embedding theo mốc thời gian,
tính trust score theo lô.

### Hai lỗi tìm ra và đã sửa

1. **`nearest` không dùng chỉ mục HNSW** (quét tuần tự, `retrieve` ~4 s chỉ riêng bước này). Hai nguyên nhân: `model`
   truyền bằng tham số nên generic plan không chứng minh được điều kiện của chỉ mục partial; và ORDER BY khoảng cách
   nằm sau join và bộ lọc. Sửa (`memgate/store/postgres.py`): lấy `max(200, 8k)` ứng viên từ HNSW trước rồi join, lọc;
   còn < k mục sau lọc thì chạy câu chính xác cũ. Test `test_nearest_bge_matches_exact_ranking_and_falls_back_when_filtered`
   so với xếp hạng numpy trên SQLite và PostgreSQL.
2. **PostgreSQL hết shared memory** khi 10 agent đồng thời (`could not resize shared memory segment`, query song song):
   `/dev/shm` mặc định của Docker 64 MB. Sửa: `shm_size: 256mb` trong `infra/docker-compose.yml`; tạo lại container
   (`docker compose -p infra -f infra/docker-compose.yml up -d`, volume giữ nguyên).
