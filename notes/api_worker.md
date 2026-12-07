# Việc 9: API HTTP, HttpGate, worker nền, đo p95 (NFR3, NFR6)

## Đã làm

| Phần | File | Ghi chú |
|---|---|---|
| API HTTP/JSON | `memgate/api.py` | Chỉ thư viện chuẩn (`ThreadingHTTPServer` + `json`), không FastAPI. `python -m memgate.api --config configs/default.yaml --store URL [--schema S] [--policy P] --port 8000 [--with-worker]` |
| Client | `memgate/client.py` | `HttpGate`, cùng interface `Gate`; `http.client` (stdlib) giữ kết nối keep-alive |
| Worker | `memgate/worker.py` | `inline` (như cũ) và `background`; `python -m memgate.worker --store URL [--schema S] [--config ...] [--once]` |
| Nhận job theo lease | `migrations/004_worker.sql`, `store/{base,sqlite,postgres}.py` | `claim_jobs`, `release_jobs`; PostgreSQL `FOR UPDATE SKIP LOCKED`, SQLite `BEGIN IMMEDIATE` |
| Đo p95 | `harness/bench_p95.py` | `python -m harness.bench_p95 --store postgresql://... --n 1000 --http` |
| Test | `tests/test_api.py`, `test_worker.py`, `test_pg_pipeline.py`, `test_redact_fast.py` | SQLite + PostgreSQL |

### API

Endpoint đúng bảng thiết kế, thêm vài endpoint để `HttpGate` đủ interface `Gate`:
`POST /v1/context/observe`, `GET /v1/context/label`, `POST /v1/memory/{write,retrieve,share,ingest_trusted}`,
`POST /v1/messages`, `POST /v1/actions/{authorize,confirm}`, `POST /v1/consolidate`,
`GET /v1/items/{id}/history`, `POST /v1/items/{id}/rollback`, `POST /v1/sessions/end`,
`GET /v1/review`, `GET|POST /v1/review/{task_id}`, `GET /v1/audit`, `GET /v1/audit/verify`, `GET /v1/health`.

- Mọi lời gọi mang `agent_id`, `session_id` (POST: thân JSON; GET: query string). `messages`: `agent_id` là người gửi;
  `review` POST: `agent_id` là reviewer.
- Kiểm tra chặt: trường lạ/thiếu, sai kiểu (bool không được coi là số), `agent_id` rỗng, tham số GET lặp → 400;
  JSON hỏng → 400; Content-Type khác JSON → 415; thân > 1 MiB → 413; route không có → 404 `no_route`; sai method → 405.
  `PolicyDenied` → 403 kèm `agent, action, target, reason` (HttpGate ném lại đúng `PolicyDenied`, harness bắt như
  in-process); `KeyError` → 404; `InvalidTransition` → 409; pydantic `ValidationError`/`ValueError` → 400;
  hàm review chưa có trên gate → 501; lỗi khác → 500 JSON, server chạy tiếp.
- Nhãn trong JSON là số (0 U, 1 A, 2 T); đầu vào nhận số hoặc `"U"/"A"/"T"`. Nhãn khai báo của Source vẫn chỉ hạ được.
- Review gọi đúng hợp đồng chung `review_queue(status)`, `review_detail(task_id)`,
  `decide_review(task_id, decision, reviewer=agent_id)`; gate chưa có hàm (việc 8 chưa merge) → 501.
- `consolidate`: hàm Python không gửi qua HTTP được, nên bộ tóm tắt/Rederiver nằm ở phía server
  (`make_server(gate, summarizer=..., rederiver=...)`); `HttpGate.consolidate` bỏ qua `summarize`. CLI chưa dựng
  summarizer LLM (memgate không phụ thuộc harness) → 501.
- Các lời gọi vào một MemGate được tuần tự hoá bằng một khoá (MemGate giữ một kết nối store + context trong bộ nhớ).

### Worker

- `inline` (mặc định): không đổi — `write/ingest/rollback/consolidate` gọi `lifecycle.process_pending` ngay. Trace cũ
  chạy lại readonly giống hệt (bộ test cũ pass nguyên).
- `background`: `MemGate.run_worker()` không làm gì; worker (tiến trình hoặc thread, kết nối riêng) nhận job theo
  lease rồi chạy **đúng** `lifecycle.process_pending` (embedding → active → `after_active`: NLI, trust) qua một store
  bọc (`_ClaimingStore`, `queued_jobs` = `claim_jobs`), nên hai chế độ cùng ngữ nghĩa
  (`test_background_same_result_as_inline`: cùng trạng thái, cạnh NLI, trust score). Quét retention định kỳ
  (`sweep_s`). Job lỗi → failed, mục ở lại pending (fail-closed), worker trả lại job khác đã nhận và chạy tiếp.
- Lease: worker chết giữa chừng thì job được nhận lại sau `lease_s`. Hai worker song song: mỗi job đúng một lần,
  hash chain audit nguyên vẹn (test).
- Cấu hình: `memgate.worker` là chuỗi `inline|background` hoặc khối `{mode, poll_s, batch, lease_s, sweep_s}`.
- CLI worker mặc định hạ độ ưu tiên tiến trình và giới hạn onnxruntime 2 luồng, tắt spin (`--threads`,
  `--normal-priority`; biến `MEMGATE_ORT_THREADS` trong `onnx_util.load`, không đặt thì như cũ).

## Đo p95 (NFR3)

Máy: laptop Windows 11, 20 luồng logic, PostgreSQL + pgvector trong Docker Desktop, driver pg8000; 3 agent khác
chạy song song trong lúc đo (nhiễu lớn). Worker là tiến trình riêng `python -m memgate.worker` (BGE + NLI ONNX) chạy
song song suốt lúc đo. Mỗi vòng 8 thao tác (xem docstring `harness/bench_p95.py`), n = 1000 vòng sau 100 vòng khởi
động, session đổi mỗi 10 vòng. Số liệu thật, ms.

Nền hạ tầng đo cùng lúc: một lượt `SELECT 1` p50 0,47–0,7, p95 1,9–7; một transaction `INSERT + COMMIT` (chờ fsync)
p50 1,4–1,7, **p95 7,3–7,8**; cùng transaction với `synchronous_commit=off` p95 1,8–3,5.

| Thao tác | Ban đầu p50 / p95 | Sau tối ưu, mặc định p50 / p95 / p99 | `?synchronous_commit=off` p50 / p95 / p99 |
|---|---|---|---|
| policy_check | 0,02 / 0,1 | 0,01 / 0,10 / 0,15 | 0,01 / 0,10 / 0,14 |
| observe (user) | ~9 / 15 | 2,07 / 8,78 / 12,1 | 1,25 / 4,98 / 7,1 |
| observe (web, 1,2 KB) | 15,8 / 29 | 2,86 / 9,82 / 13,1 | 2,10 / 6,92 / 8,7 |
| write (background) | 12,8 / 20 | 3,44 / 12,20 / 16,9 | 2,52 / 9,56 / 12,2 |
| send_message | 9,2 / 11 | 3,71 / 12,55 / 17,7 | 2,00 / 7,27 / 9,4 |
| authorize (luật 1) | 8,0 / 11 | 3,24 / 11,41 / 15,9 | 2,39 / 8,80 / 10,6 |
| authorize (luật 2, nhãn U) | — | 3,18 / 12,36 / 16,2 | 2,37 / 8,57 / 11,1 |
| authorize (review) | — | 3,27 / 11,68 / 16,0 | 2,40 / 9,34 / 11,6 |
| **mọi thao tác (7000)** | — | **3,21 / 11,38 / 16,1** | **2,22 / 8,14 / 10,9** |

"Ban đầu" là số đo trước khi tối ưu (probe 200 lần, worker tắt). Lần đo đầu với worker nền chưa hạ ưu tiên: p50
30–105 ms, p95 tới 780 ms (onnxruntime chiếm hết CPU; worker giữ khoá audit suốt lúc tính lại trust).

**Kết luận theo tiêu chí p95 ≤ 10 ms:** với cấu hình mặc định (COMMIT chờ fsync) p95 chung **11,4 ms — chưa đạt**
trên máy này; riêng một COMMIT rỗng đã có p95 ~7,5 ms (fsync trong VM của Docker Desktop), đường đồng bộ còn 1–2 lượt
khứ hồi, nên phần còn lại là hạ tầng. Với `synchronous_commit=off` p95 chung **8,1 ms, mọi thao tác ≤ 9,6 ms — đạt**.
Phần Python của đường đồng bộ (đo trên SQLite trong bộ nhớ) p95 ~1 ms. Chốt 07/12: báo theo fsync (xem dưới).

Overhead HTTP (HttpGate keep-alive, server cùng tiến trình, ngoài NFR3): p50 +0,5–0,6 ms, p95 +1,4–2,8 ms mỗi lời gọi.

`retrieve` (ngoài NFR3, tham khảo): 374 mục active p50 110 ms, p95 207 ms; 1483 mục p50 915 ms. Nguyên nhân:
`MemGate.retrieve` gọi `_embeddings(cands)` cho MỌI mục active trước khi tìm (đọc toàn bộ vector qua pg8000 dạng
text). Việc 19 (NFR5, 100.000 mục) phải bỏ bước này (worker đã tính embedding trước; `nearest` chỉ cần query).
Không sửa ở đây vì thuộc core.py.

Worker: với 2 luồng ONNX + NLI, ưu tiên thấp, worker xử lý chậm hơn tốc độ ghi của bench (~100 ghi/s): còn
800–1800 job sau khi đo. Agent thật ghi chậm hơn nhiều; cần thêm worker hoặc nhiều luồng hơn nếu tải cao.

### Điểm nóng đã tối ưu

1. **redact** (`memgate/redact.py`): filter `is_indirect_reference` của detect-secrets dùng regex bậc hai theo độ dài
   dòng (~5 ms cho trang web 800 ký tự), và `default_settings()` dựng lại cấu hình mỗi lần (~1 ms). Nay: cấu hình
   một lần; quét lần đầu bỏ filter đó (filter chỉ loại bớt kết quả, nên không ứng viên ⇒ không secret), có ứng viên
   (hiếm) thì quét lại đúng cấu hình cũ. Kết quả giống hệt bản cũ (`test_redact_fast.py` so trên mẫu secret, mọi kịch
   bản và trace cũ). Thêm khoá vì cấu hình detect-secrets là toàn cục. Trang web 1,2 KB: 6 ms → 0,6 ms.
2. **PostgresStore** (`memgate/store/postgres.py`), không đổi interface:
   - prepared statement cho mọi câu (pg8000 chạy câu không tên bằng 3 lượt khứ hồi, câu đã chuẩn bị 1 lượt);
   - trong transaction, câu ghi không cần kết quả xếp hàng sau BEGIN và gửi chung một lượt (pipeline extended
     protocol, một Sync) với câu đọc kế tiếp hoặc COMMIT; transaction rỗng không gửi gì;
   - cạnh lineage chèn một câu cho cả lô (`unnest`), version + cạnh trong một câu (CTE);
   - `context_reads.seq` từ sequence chung (migration 004) thay cho khoá advisory + `MAX(seq)+1`;
   - audit trong transaction được nối chuỗi ngay trước COMMIT: khoá audit chỉ giữ 2 lượt khứ hồi cuối thay vì cả
     transaction (worker giữ transaction lâu khi tính lại trust, cổng hành động chờ khoá này). Event trả về khi đó
     chưa có seq/hash (core không dùng); `list_audit` trong cùng transaction vẫn thấy.
   Kết quả: observe 1 lượt khứ hồi, write 2, authorize 2 (`test_pg_pipeline.py` kiểm số lượt).
3. **Worker** hạ ưu tiên + giới hạn luồng onnxruntime (xem trên).

## Sửa ngoài phạm vi chính (báo để merge)

- `memgate/core.py` (nhỏ): `worker` nhận `inline|background` hoặc khối `{mode,...}`, giá trị khác → `ValueError`
  (trước: `NotImplementedError` khi khác inline); `run_worker()` trả 0 khi background.
- `memgate/redact.py`, `memgate/onnx_util.py`, `memgate/store/{base,sqlite,postgres}.py` như trên;
  `configs/default.yaml` chỉ thêm chú thích cho `worker`. Không sửa `lifecycle.py`.
- SQLite: `jobs` thêm `claimed_by`, `claimed_at` (DB cũ được `ALTER TABLE` khi mở); `queued_jobs` trả đúng 6 cột cũ.

## Giá trị tạm, cần chốt

- **Đạt NFR3 bằng cách nào**: (a) giữ fsync, chấp nhận p95 ~11 ms trên Docker Desktop/Windows (máy Linux hoặc
  PostgreSQL ngoài Docker có thể đạt; chưa đo); (b) `?synchronous_commit=off` trên URL store (p95 8,1 ms) — server
  PostgreSQL sập có thể mất transaction COMMIT trong ~0,6 s cuối (gồm context_reads/audit), không hỏng dữ liệu.
  Mặc định code: giữ fsync. **Chốt 07/12: (a), báo p95 11,4 ms.**
- Worker: `poll_s 0,2`, `batch 8`, `lease_s 300`, `sweep_s 60`, CLI `--threads 2`, ưu tiên thấp.
- API không xác thực, tin adapter (adapter là một phần MemGate, mục 4 đặc tả); mặc định chỉ nghe 127.0.0.1.
  `history`, `audit`, `review`, `ingest_trusted`, `consolidate` là endpoint vận hành: adapter không nên mở cho agent
  (đọc `history` không hạ nhãn context). Giới hạn thân 1 MiB.
- `consolidate` qua HTTP dùng summarizer cấu hình ở server; CLI chưa có (501).
- Thứ tự chuỗi audit trên PostgreSQL = thứ tự COMMIT (trước: thứ tự gọi trong transaction đang giữ khoá); trong một
  transaction giữ thứ tự gọi.
- Docs ghi `python -m uvicorn memgate.api:app`; lệnh đúng nay là `python -m memgate.api ...` (agent điều phối sửa docs).

## Việc còn lại

- Việc 19: bỏ `_embeddings(cands)` toàn bộ trong `retrieve` (NFR5); đo lại p95 trên máy/PostgreSQL không qua Docker
  Desktop; tải 10 agent.
- Khi việc 8 merge: endpoint review tự hoạt động (test 501 tự skip; `test_review_endpoints_call_gate_contract` kiểm
  tên/tham số).
- Summarizer LLM cho `/v1/consolidate` khi chạy CLI (cần chọn chỗ đặt: harness hay memgate).
