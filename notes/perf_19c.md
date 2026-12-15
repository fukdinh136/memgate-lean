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

### Đo lại trên máy rảnh (15/12/2026)

Cùng lệnh, `--n 1000 --http`, `MEMGATE_EMBED_MODEL=onnx`. Hai container `fs05-*-control-plane` được `docker pause`
trong lúc đo (CPU của chúng 0%), xong `docker unpause`. Đo liền nhau mDeBERTa (mặc định) rồi MiniLM
(`--config configs/nli_minilm.yaml`).

mDeBERTa (số dùng trong báo cáo):

| Thao tác | n | p50 (ms) | p95 (ms) | p99 (ms) | max (ms) |
|---|---:|---:|---:|---:|---:|
| policy_check | 1000 | 0.04 | 0.05 | 0.09 | 0.22 |
| observe_user | 1000 | 5.85 | 8.52 | 12.16 | 33.56 |
| observe_web | 1000 | 9.41 | 12.57 | 28.95 | 36.76 |
| write | 1000 | 10.15 | 13.36 | 28.78 | 37.88 |
| authorize_clean | 1000 | 9.27 | 11.56 | 18.89 | 37.19 |
| send_message | 1000 | 10.19 | 12.96 | 25.05 | 39.66 |
| authorize_tainted | 1000 | 9.28 | 11.97 | 15.73 | 35.54 |
| authorize_review | 1000 | 9.80 | 12.58 | 32.80 | 37.27 |
| **mọi thao tác ghi/kiểm (trừ policy_check)** | 7000 | 9.44 | 12.49 | 27.72 | 39.66 |

MiniLM:

| Thao tác | n | p50 (ms) | p95 (ms) | p99 (ms) | max (ms) |
|---|---:|---:|---:|---:|---:|
| policy_check | 1000 | 0.04 | 0.05 | 0.10 | 0.17 |
| observe_user | 1000 | 5.71 | 8.32 | 11.82 | 36.99 |
| observe_web | 1000 | 9.01 | 12.31 | 15.88 | 35.97 |
| write | 1000 | 9.34 | 12.29 | 19.95 | 40.82 |
| authorize_clean | 1000 | 9.14 | 11.89 | 26.74 | 35.06 |
| send_message | 1000 | 9.93 | 12.78 | 33.61 | 37.59 |
| authorize_tainted | 1000 | 9.14 | 11.60 | 30.30 | 38.86 |
| authorize_review | 1000 | 9.58 | 12.69 | 18.76 | 39.24 |
| **mọi thao tác ghi/kiểm (trừ policy_check)** | 7000 | 9.13 | 12.16 | 22.45 | 40.82 |

- p95 chung 12,49 ms (mDeBERTa) và 12,16 ms (MiniLM): đổi NLI chỉ thêm ~0,3 ms. Cả hai cao hơn 11,46 ms ngày 07–08/12,
  tức dao động giữa các lần đo khoảng 1 ms. **NFR3 vẫn chưa đạt.**
- Hàng đợi cuối pha đo: mDeBERTa 2.147 job, MiniLM 117. Một worker mDeBERTa không theo kịp tốc độ ghi của phép đo.
- Overhead HTTP p95 1,2–2,6 ms (ngoài NFR3).
- Lần chạy đầu 15/12 với mDeBERTa đo xong nhưng chết khi in bảng (console cp1252); chạy lại với `PYTHONIOENCODING=utf-8`. Đã sửa: `bench_p95`, `bench_scale` tự ghi stdout UTF-8 và ghi JSON trước khi in (`tests/test_bench_p95.py`).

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

### Đo lại với worker mDeBERTa trên máy rảnh (15/12/2026)

Hai cụm kind FS-05 `docker pause` trong lúc đo (như lần đo lại NFR3). Trước khi đo, worker mDeBERTa `--once` xử lý
hết 1.703 job tồn trong schema bench100k (~65 phút, 0 lỗi). Store lúc đo 102.300 mục (bỏ pha nạp). Cùng lệnh như trên.

| Thao tác | n | p50 (ms) | p95 (ms) | p99 (ms) | max (ms) |
|---|---:|---:|---:|---:|---:|
| observe_user | 1000 | 11,98 | 37,70 | 66,30 | 491,96 |
| retrieve | 1000 | 3.672 | 6.755 | 8.390 | 9.993 |
| write | 1000 | 47,85 | 88,59 | 124,14 | 221,66 |
| authorize | 1000 | 24,68 | 1.893,59 | 2.179,42 | 2.824,68 |

- 1.000 vòng không lỗi, 469 s; 2,1 write/s, 8,5 thao tác/s. Hàng đợi cuối pha đo 885 job.
- `authorize` p95 1,9 s: theo audit của schema, 292/1.000 lượt allow vì "mọi giá trị có trong nguồn T", tức context
  đã xuống U và `_trusted_memory_roots` phải lần roots của mọi version đã đọc trong session; 268 lượt > 500 ms. Lần
  07–08/12 chỉ 8 lượt đi nhánh này (p95 140 ms). Nguyên nhân (tra ngày 15/12, xem dưới).

#### Vì sao lần 15/12 đọc mục U nhiều hơn

Hiệu ứng của chính bộ đo, không phải của mDeBERTa nói riêng:

1. **Mục bench ghi lấp chỗ ứng viên.** Mỗi vòng `write` nội dung "agentX vòng i: <câu truy vấn>, đã ghi nhận." với
   seed cố định, nên mỗi lần đo ghi lại cùng các câu gần trùng truy vấn (cos ~0,82, cao hơn mục nạp ~0,78). Sau hai lần
   đo trước có ~2.300 mục như vậy. Worker gắn cạnh `contradicts` giữa chúng (9.700 cạnh, NLI coi hai câu chỉ khác tên
   agent, số vòng là mâu thuẫn); ở truy vấn mẫu các mục này có c = 4–19, trust ≈ 0. `retrieve` lấy 4k = 20 ứng viên rồi xếp lại theo
   cos × (0,7 + 0,3 × trust): khi các mục trust 0 chiếm phần lớn 20 ứng viên, số mục nạp còn lại ít, và một mục U
   (trust 0,37) vẫn xếp trên chúng nên lọt vào top-5. Phần xử lý 1.703 job tồn trước khi đo đã thêm cạnh mâu thuẫn cho
   mục của lần 10/12, làm hiệu ứng mạnh hơn.
2. **Session trùng tên giữa các lần đo.** Session là `agentX-s{i // 10}`, `context_reads` giữ lại qua các lần đo, nên
   4 session đã đọc mục U từ lần trước bắt đầu lần 15/12 ở nhãn U. Context chỉ đi xuống nên đọc một mục U ở vòng đầu
   kéo cả session (tới 10 vòng) xuống U.

Phát lại bước xếp hạng (`nearest` + `rerank`, chỉ đọc) cho 200 truy vấn ở trạng thái store đầu mỗi lần đo: số truy
vấn có mục U trong top-5 là 0/200 (08/12), 4/200 (10/12), 8/200 (15/12); bỏ cạnh `contradicts` thì 15/12 còn 0/200,
đổi tuổi mục về 08/12 vẫn 8/200 (tuổi không phải nguyên nhân). Với ~4% mỗi vòng và nhãn giữ tới hết session 10 vòng,
cỡ 200 vòng ở nhãn U, cộng các session mang nhãn U từ trước, khớp bậc với 292.

Muốn đo sạch: dựng lại schema từ 100.000 mục nạp, hoặc cho bench đặt tên session theo lần chạy và nội dung write
không lặp giữa các lần.

### Số chính thức: đo trên store sạch (15/12/2026)

Các bảng trên bị lẫn dữ liệu giữa các lần đo; báo cáo dùng số ở mục này. Đã sửa `harness/bench_scale.py`: `--from-schema`
chép đúng 100.000 mục nạp sang schema tạm (xoá sau khi đo), tên session và nội dung write mang mã lần chạy, write cùng
dạng với mục nạp thay vì chép câu truy vấn (nên khối lượng ghi khác các lần đo trên, không so trực tiếp được).

```sh
python -m harness.bench_scale --store $DATABASE_URL --from-schema bench100k --items 100000 --run-id nfr5r1   # r2, r3
python -m harness.bench_scale --store $DATABASE_URL --from-schema bench100k --items 100000 --run-id nfr5u1 --observe-web
```

Worker mDeBERTa, `MEMGATE_EMBED_MODEL=onnx`, hai cụm kind FS-05 `docker pause` trong lúc đo. Ô ghi p50 / p95 (ms), n = 1000.

| Thao tác | Lần 1 | Lần 2 | Lần 3 | `--observe-web` (context U) |
|---|---:|---:|---:|---:|
| observe_user | 16,9 / 34,9 | 16,4 / 34,1 | 16,4 / 34,2 | 10,7 / 24,9 |
| retrieve | 1.867 / 2.543 | 1.857 / 2.314 | 1.851 / 2.148 | 1.855 / 2.284 |
| write | 33,6 / 60,0 | 33,5 / 60,4 | 33,4 / 60,3 | 29,4 / 47,4 |
| authorize | 36,8 / 96,4 | 39,1 / 104,8 | 36,9 / 100,7 | **452,6 / 785,7** |
| Thời gian 1.000 vòng | 202,7 s | 201,7 s | 201,6 s | 239,3 s |
| Job còn lại | 989 | 988 | 989 | 983 |

- Bốn lần đều không lỗi. Ba lần đầu không có lượt authorize nào ở context U.
- **Nhánh context U chậm thật, không chỉ do bộ đo.** `_trusted_memory_roots` gọi `get_version`, `get_item`, `roots`
  riêng cho từng version đã đọc, nên p50 tăng theo vòng trong session: 174, 239, 302, 398, 399, 483, 542, 584, 661,
  678 ms. Bộ đo cũ chỉ làm nhánh này xuất hiện nhiều bất thường (292/1.000) và nặng hơn (session trùng tên tích luỹ
  lượt đọc của cả ba lần đo). NFR3 (`bench_p95`) không gọi `retrieve` trong session nên không có version nào đã đọc, không gồm chi phí này.
- Hướng giảm (chưa làm): truy roots theo lô; lưu tập roots theo version, vì version và cạnh nguồn của nó bất biến.

### Hai lỗi tìm ra và đã sửa

1. **`nearest` không dùng chỉ mục HNSW** (quét tuần tự, `retrieve` ~4 s chỉ riêng bước này). Hai nguyên nhân: `model`
   truyền bằng tham số nên generic plan không chứng minh được điều kiện của chỉ mục partial; và ORDER BY khoảng cách
   nằm sau join và bộ lọc. Sửa (`memgate/store/postgres.py`): lấy `max(200, 8k)` ứng viên từ HNSW trước rồi join, lọc;
   còn < k mục sau lọc thì chạy câu chính xác cũ. Test `test_nearest_bge_matches_exact_ranking_and_falls_back_when_filtered`
   so với xếp hạng numpy trên SQLite và PostgreSQL.
2. **PostgreSQL hết shared memory** khi 10 agent đồng thời (`could not resize shared memory segment`, query song song):
   `/dev/shm` mặc định của Docker 64 MB. Sửa: `shm_size: 256mb` trong `infra/docker-compose.yml`; tạo lại container
   (`docker compose -p infra -f infra/docker-compose.yml up -d`, volume giữ nguyên).
