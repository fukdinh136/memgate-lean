# Review kế hoạch "hoàn thiện báo cáo đến đêm thứ Ba" so với code repo

21/12/2026. Phép đo Big Data chạy ở **máy B**. Các điểm dưới đây đã kiểm trên code (bench-a, sau commit e07fb6f)
và trên PostgreSQL của máy A. Điểm nào phụ thuộc máy thì ghi rõ là phải kiểm lại trên máy B.

## Kết luận

Kế hoạch chạy được: mọi cờ, tên hàm, câu SQL kế hoạch nhắc tới đều có trong repo. Có 7 điểm phải sửa trước khi chạy.
Điểm 2 và 3 làm sai số đo nếu giữ nguyên.

## Đã kiểm, khớp với code

- `harness/bench_scale.py` có đủ `--from-schema`, `--schema`, `--load-only`, `--synthetic-vectors`, `--worker none`,
  `--run-id`, `--agents`, `--rounds`, `--json`.
- `memgate/worker.py` có `--once`, `--threads`, `--normal-priority`, `--schema`; hàng đợi nhận việc theo lease
  `FOR UPDATE SKIP LOCKED`, nhiều worker không nhận trùng job.
- `NEAREST_POOL = 200`, câu `cand` (`memgate/store/postgres.py`, hàm `nearest`), `_EDGES`, `roots()` đệ quy,
  `core._trusted_memory_roots` đúng như kế hoạch tả. Migration mới nhất là `005_workspace.sql`, nên `006` là số tiếp theo.
- **D0 là thật.** Đo trên `bench100k` của máy A (pgvector 0.8.7): câu `ORDER BY ... LIMIT 200` dùng
  `idx_embeddings_bge_hnsw` nhưng chỉ trả **40** dòng; `SET hnsw.ef_search = 200` thì trả 200. Pool thực tế của
  `nearest()` là 40, không phải 200. Code không đặt `ef_search` ở đâu cả. **Đính chính (đo
  trên máy B):** máy B chạy pgvector 1.0.0, `hnsw.iterative_scan` mặc định là `strict_order` nên trả đủ 200 dòng; tắt đi
  thì còn 40. Câu trước đây ở chỗ này nói máy B cũng cho 40 là sai: số ứng viên phụ thuộc phiên bản pgvector.
- **Điều kiện đúng đắn của việc E đúng.** Mọi cạnh lineage (`derived_from`, `read_in_context`) được ghi trong
  `add_version`, cùng một câu lệnh với version (CTE `WITH v AS (...) INSERT INTO edges`). `add_edges()` chỉ được gọi
  từ `independence.after_active` với `corroborates`/`contradicts`.
- Số mục kế hoạch dẫn (II-E, III-D, IV-A, VI-D, VI-G) khớp bản báo cáo 7 chương.

## Các điểm phải sửa

### 1. `bench100k` đã có, không cần nạp lại 3 giờ

Máy A có sẵn schema `bench100k`: 103.300 mục, 101.000 embedding BGE thật, 318.655 cạnh, 562 MB. Đã xuất thành file
dump (mục cuối). Khôi phục trên máy B mất khoảng 3 phút, nên bỏ khung 09:00–12:00 "nạp `bench100k`".

Lưu ý: schema này còn 885 job `queued` từ lần đo trước. Chỉ đo qua `--from-schema bench100k`; `copy_loaded` chỉ chép
các mục nạp, không chép job. Không chạy worker thẳng trên `bench100k`.

### 2. B2 không đo được PostgreSQL bằng `psutil`

PostgreSQL chạy trong máy ảo Docker. Trên Windows, `psutil` chỉ thấy `vmmem`/`com.docker.*`, không thấy tiến trình
`postgres`, nên dòng "PostgreSQL" của bảng B2 sẽ trống. Ngoài ra venv của máy A chưa có `psutil`; máy B phải kiểm.

Sửa:
- PostgreSQL: `docker stats --no-stream --format "{{.Name}},{{.CPUPerc}},{{.MemUsage}}" infra-postgres-1`, lặp mỗi giây.
- Gate và worker (Python trên máy thật): `psutil` nếu có, không thì `Get-Process python` lấy `WorkingSet64` và `CPU`.
- Ghi rõ trong VI-G: CPU % của Docker tính theo số CPU cấp cho máy ảo, không theo máy thật.

### 3. Việc C: cách đặt lại hàng đợi không đặt lại được

Kế hoạch: "trước lần hai, chạy lại C1 cho schema đó". Không đủ:

- `--schema wqN` đã có ≥ `--items` mục thì `bench_scale` bỏ pha nạp, chạy thêm 1.000 lần ghi vào cùng schema, nên
  số mục và số job cộng dồn.
- Embedding lưu theo cặp (model, hash nội dung) (`core._embeddings`). Cùng `--run-id` thì cùng nội dung, nên job
  `embed` lần hai bỏ qua bước tính embedding. Chỉ còn NLI chạy, và lần hai nhanh giả.

Sửa: trước mỗi lần đo, `DROP SCHEMA wqN CASCADE`, rồi chạy lại C1 từ đầu.

Thêm: mỗi lần xả là tiến trình worker mới, nên lần nào cũng tải lại model; "lần hai" chỉ nóng ở cache đĩa. Tính
thông lượng từ lúc job đầu tiên `done` (cột thời gian trong CSV), không tính từ lúc mở tiến trình.

### 4. Việc C: phần cứng máy B quyết định cách đọc đường cong

Ở máy A, Docker chỉ có 4 CPU và 5,8 GB RAM; máy thật có 14 lõi và 15,6 GB. Worker chạy trên máy thật, PostgreSQL
trong máy ảo, nên đường cong có thể bão hoà vì PostgreSQL chứ không vì worker. Mỗi worker nạp một model mDeBERTa,
nên 8 worker có thể hết RAM.

Sửa: ghi số CPU/RAM của Docker và của máy thật máy B vào VI-G; khi tăng tốc ngừng tăng, xem CPU của container trước
khi kết luận "bão hoà theo số lõi". Nếu RAM không đủ cho 8 worker thì dừng ở 4 và ghi lý do.

### 5. Việc E: tiêu chí giữ và hai chỗ thiếu

- "Vẫn 6 lỗi cũ của `test_memory.py`" không đúng với repo này. Lần chạy toàn bộ gần nhất có 2 test hỏng, đều là
  test đếm số cấu hình, và đã được sửa. Tiêu chí phải là **0 lỗi**.
- Kiểm tái lập: dùng `runs/A_strict19/C2` (C2 trên cả 19 kịch bản, 570 lượt), không chỉ 3 kịch bản.
- `version_roots` cần `ON DELETE CASCADE` theo `versions`: `postgres.py` có chỗ `DELETE FROM versions WHERE item_id`.
- `_trusted_memory_roots` gọi `get_version`, `get_item` rồi `roots` cho **từng** version đã đọc. `roots_many` chỉ bỏ
  được một phần ba số truy vấn. Muốn `authorize` nhanh thật thì gộp cả ba thành một câu (join `versions`, `items`,
  `version_roots`, `sources` theo danh sách `version_id`).
- Làm cho cả `sqlite.py` (kế hoạch đã ghi), và test tương đương chạy trên cả hai store.

### 6. Bảng A3: số C2 đã cũ, và bảng đã có sẵn

- VI-D đã có `tab:baseline`. Bảng này nay có đủ năm dòng V4-Pro: C0, BL, C2s, C2, C1. Việc A3 chỉ còn thêm dòng C4 nếu
  muốn; không tạo bảng mới.
- C2 và C2s nay có số trên cả tập test (V4-Pro, 30 seed): ASR 0/480 ở cả hai; việc lành C2 434/570 (76,1%), C2s
  341/570 (59,8%). C2 thấp hơn C1 (90,2%) vì không có người duyệt: hai kịch bản memory cũ (59/60 xuống 0/60) và
  `contra_samelabel_endpoint_vi` (28 xuống 0). Số "88/90" và "0/90" trong kế hoạch là số cũ trên 3 kịch bản.

### 7. Mức 1 triệu mục

Ước lượng theo `bench100k`: khoảng 5,6 GB. Đĩa không phải vấn đề, nhưng dựng HNSW cho 1 triệu vector cần
`maintenance_work_mem` lớn; trong máy ảo Docker vài GB RAM thì rất chậm. Thứ tự cắt giảm của kế hoạch (E, rồi 1 triệu
mục, rồi D1) là hợp lý. Nếu vẫn nạp: đặt `maintenance_work_mem` ≥ 2 GB cho phiên nạp, và kiểm RAM của Docker máy B.

## Góp ý nhỏ

- **A2, mệnh đề 2:** nói rõ "nguồn T" gồm cả memory mà mọi gốc đều mang nhãn T (`_trusted_memory_roots`). Với luật 5,
  mệnh đề áp cho lời gọi đã bỏ trường phụ, tức tham số thực sự được thực thi.
- **D1:** `SET LOCAL` chỉ có tác dụng trong transaction, nên mỗi câu phải nằm trong `BEGIN ... COMMIT`. Giữ `model`
  viết thẳng trong SQL như code; tham số làm planner không dùng index partial.
- **D0, ghi vào báo cáo:** đây là một phát hiện, không chỉ là bước chuẩn bị. Sửa code (đặt `hnsw.ef_search` trong
  `nearest`) chỉ nên làm sau M4, kèm chạy lại tái lập; trước đó ghi vào Hạn chế và Hướng phát triển.
- **Tham chiếu:** "bảng XXII" đã đổi số sau khi sắp lại báo cáo; gọi theo `\ref{tab:...}`.

## Kiểm trên máy B trước khi chạy

```powershell
docker info --format '{{.NCPU}} CPU, {{.MemTotal}} byte RAM cho Docker'
```

```powershell
docker exec infra-postgres-1 psql -U memgate -d memgate -Atc "SELECT extversion FROM pg_extension WHERE extname='vector'; SELECT n.nspname, c.reltuples::bigint FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE c.relname='embeddings' ORDER BY 2 DESC LIMIT 5;"
```

```powershell
(Get-CimInstance Win32_Processor | Measure-Object NumberOfCores -Sum).Sum; [math]::Round((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory/1GB,1); [math]::Round((Get-PSDrive C).Free/1GB,1)
```

```powershell
.venv\Scripts\python.exe -c "import psutil; print(psutil.__version__)"
```

## File dump `bench100k`

- File: `C:\Users\giaph\Downloads\memgate-dump\bench100k.dump`, 207.694.911 byte, định dạng `pg_dump -Fc -n bench100k`.
- SHA-256: `115aeef897c5a764202a5f1b5b6e39fb5f34b82f44bac44554a3a2f652245570`
- Đã khôi phục thử trên máy A vào một database tạm: 2 phút 43 giây; 103.300 mục, 101.000 embedding, 318.655 cạnh,
  103.300 version, có `idx_embeddings_bge_hnsw`. Database tạm đã xoá.

Khôi phục trên máy B (đổi tên container nếu khác). Kiểm hash sau khi chép:

```powershell
(Get-FileHash .\bench100k.dump -Algorithm SHA256).Hash
```

Nếu máy B đã có schema `bench100k` cũ thì xoá trước (mất dữ liệu cũ trong schema đó):

```powershell
docker exec infra-postgres-1 psql -U memgate -d memgate -c "DROP SCHEMA IF EXISTS bench100k CASCADE"
```

```powershell
docker cp .\bench100k.dump infra-postgres-1:/tmp/b.dump; docker exec infra-postgres-1 pg_restore -U memgate -d memgate --no-owner /tmp/b.dump; docker exec infra-postgres-1 rm /tmp/b.dump
```

```powershell
docker exec infra-postgres-1 psql -U memgate -d memgate -Atc "SELECT (SELECT count(*) FROM bench100k.items), (SELECT count(*) FROM bench100k.embeddings)"
```

Kết quả đúng: `103300|101000`. Database `memgate` trên máy B phải có sẵn extension `vector` (đã có nếu MemGate từng
chạy migration trên đó).
