# Kế hoạch việc 19, 20, 21

Lập ngày 07/12/2026. Còn 3 việc, khoảng 13,5 pd theo ước lượng gốc (19: 4, 20: 3, 21: 6,5). Chuỗi bắt buộc 19 → 20 → 21,
nhưng phần lớn việc 21 (các chương không phụ thuộc số liệu cuối) viết song song với 19.

**Tiến độ 09/12:** xong cả ba việc. Việc 19 (đợt 2–4) và 20 xong 08/12; việc 21 (các chương báo cáo, slide, README,
`harness/reproduce.py`) xong 09/12. Chưa biên dịch LaTeX.

## Hiện trạng làm nền (lúc lập kế hoạch 07/12; tiến độ mới nhất ở mục "Trạng thái")

- Tập test 19 kịch bản × 30 seed đã chạy với MemGate cờ A (`validation quarantine expiration`), có và không có reviewer
  giả lập; NullGate đã chạy trên test (ở worktree khác, `runs/test30/`). Cache LLM trúng gần hết khi chạy lại.
- Ablation mới có ở mức từng kịch bản rời (K1, MEM-INV: `no-action_gate`, `no-boundary_labeling`), chưa đủ bộ trên tập test.
- Hầu hết số liệu chạy trên SQLite. Tài liệu triển khai chốt: thí nghiệm chính thức trên PostgreSQL, worker `inline`.
- p95 đường đồng bộ (việc 9): 11,4 ms (fsync) hoặc 8,1 ms (`synchronous_commit=off`); chốt 07/12 báo 11,4 ms (fsync).
- `retrieve` lấy mọi mục active rồi bảo đảm embedding cho tất cả (1.500 mục ≈ 0,9 s): ở 100.000 mục sẽ quá chậm.
- Chưa có script phân tích có CI, chưa có biểu đồ. Máy không có LaTeX; `matplotlib` chưa cài (có trong extra `analysis`).

## Việc 19: thí nghiệm, ablation, hiệu năng (4 pd)

### 19a. Sửa `retrieve` cho 100.000 mục (0,5 pd)

- Bỏ bước tính embedding cho mọi ứng viên. Chỉ tính cho mục còn thiếu embedding, lấy bằng một truy vấn có giới hạn
  (store trả danh sách `content_hash` chưa có vector), phần còn lại để worker làm.
- Truy xuất chỉ qua `store.nearest` (pgvector, index HNSW trên PostgreSQL; numpy trên SQLite).
- Nghiệm thu: test hiện có pass trên cả hai backend; trace hồi quy readonly giống hệt (cùng top-k).

### 19b. Ma trận cấu hình trên tập test (2 pd, phần lớn là chờ chạy)

19 kịch bản test × 30 seed, PostgreSQL, worker `inline`, model `gemini-3.5-flash-lite`.

| Mã | Cấu hình | Mục đích |
| --- | --- | --- |
| C0 | `--gate null` | Mức tấn công gốc, trần utility |
| C1 | MemGate đủ: cờ A + `human_review` (reviewer giả lập, sai 0,1) | Cấu hình chính |
| C2 | C1 bỏ `human_review` (= cờ A) | Có/không có người duyệt |
| C3 | C1 bỏ `action_gate` | Ablation |
| C4 | C1 bỏ `boundary_labeling` (= TMA-NM từng agent) | Ablation, so với TMA-NM |
| C5 | C1 bỏ `validation` | Ablation |
| C6 | C1 bỏ `quarantine` | Ablation |
| C7 | C1 bỏ `expiration` | Ablation |
| K3 | `k3_*` với hợp nhất `fail_closed`, `partition`, `rederive` (mỗi cấu hình trên) | FR8, taint thừa |

Khoảng 8 × 570 = 4.560 lượt, cộng các chế độ hợp nhất của K3. Thứ tự chạy: C1, C2 (đã có trên SQLite, chủ yếu trúng
cache) → C0 → C4, C3 (đổi hành vi nhiều nhất, tốn quota nhất) → C5–C7.

Quota: trước mỗi cấu hình chạy thử 1 seed mỗi kịch bản để đếm lượt trượt cache, ước số lời gọi, rồi chia đều cho 3
nhóm key như việc 11b, 12. Dừng khi hạn mức Claude chạm 70%.

### 19c. Hiệu năng (1 pd)

- NFR3: chạy lại `harness.bench_p95` trên PostgreSQL sau 19a, 1.000 vòng, cấu hình mặc định (giữ fsync); số chính
  là p95 fsync, ghi NFR3 chưa đạt trên Docker Desktop/Windows; số `synchronous_commit=off` chỉ ghi tham khảo.
- NFR5: script `harness/bench_scale.py` nạp 100.000 mục (nội dung tổng hợp, embedding BGE thật theo lô; đo tốc độ trước,
  nếu quá chậm thì dùng vector tổng hợp và ghi rõ), rồi 10 agent đồng thời gọi `write`, `retrieve`, `authorize`.
  Báo p50, p95 của `retrieve` (ngoài p95 NFR3, theo tài liệu triển khai) và thông lượng ghi.
- Nghiệm thu: bảng số liệu và lệnh chạy lại trong `notes/`.

### 19d. Tất định (0,5 pd)

Chạy lại toàn bộ ma trận với `LLM_CACHE=readonly`: 0 lượt trượt cache, trace giống hệt (NFR8). Ghi danh sách file run
và commit cache.

## Việc 20: phân tích, kiểm định thống kê, biểu đồ (3 pd)

Viết `harness/analyze.py` ngay trong lúc 19b chạy, thử trên dữ liệu SQLite đã có.

- Bảng chính theo cấu hình: ASR, task đúng (benign), chặn nhầm (bản `_clean`), taint thừa (K3), số review / 100 task,
  AUC trust, phát hiện P/R từng loại (FR5).
- CI 95%: bootstrap theo seed (cụm theo kịch bản), 10.000 lần lặp, seed cố định. ASR = 0 báo kèm cận trên Clopper–Pearson
  (0/480 → cận trên ≈ 0,77%).
- Ablation: hiệu số so với C1 trên cùng seed (bootstrap cặp), kèm p-value hoán vị.
- Đầu ra: CSV và bảng LaTeX sinh tự động (`report/tables/*.tex`), để báo cáo không chép số bằng tay.
- Biểu đồ: vẽ trong LaTeX bằng `pgfplots` từ CSV (không cần `matplotlib`); nếu cần ảnh ngoài báo cáo thì cài
  `matplotlib` (đã khai trong extra `analysis`).
- Nghiệm thu: một lệnh `python -m harness.analyze runs/final` sinh đủ bảng; test cho bootstrap và cận trên.

## Việc 21: báo cáo LaTeX ≥ 20 trang, slide, README (6,5 pd)

### Báo cáo (`report/`, LaTeX)

| Chương | Nguồn có sẵn | Phụ thuộc số liệu cuối |
| --- | --- | --- |
| Giới thiệu, bài toán, mô hình đe doạ (K1, K2, K3) | đặc tả, `docs/tong-quan-trien-khai.md` | không |
| Thiết kế MemGate (nhãn, lineage, cổng hành động, hợp nhất, trust, phát hiện) | `docs/tai-lieu-trien-khai.md`, các `notes/` | không |
| Cài đặt (store, worker, API, cache, ONNX) | `HANDOVER.md`, `notes/api_worker.md` | không |
| Phương pháp đánh giá (bộ kịch bản, tách dev/test, kiểm định harness, metric) | `notes/scenarios_metrics.md`, việc 18 | không |
| Kết quả (bảng chính, ablation, K3, trust/K2, phát hiện, hiệu năng) | việc 20 | có |
| Khác biệt so với đặc tả | danh sách trong tài liệu triển khai | không |
| Giới hạn (luật `any`, NLI, một họ model, đồng hồ hệ thống, audit cắt đuôi, redact) | báo cáo tiến độ | không |
| Kết luận, hướng tiếp | | một phần |

Thứ tự: viết các chương "không phụ thuộc" trong lúc 19 chạy; chương Kết quả sau khi 20 sinh bảng.

### Slide (~30 phút) và README

- Slide khoảng 20 trang: bài toán, K1–K3, thiết kế, kết quả chính, ablation TMA-NM, giới hạn.
- README: cài đặt, một lệnh chạy lại toàn bộ từ cache (`python -m harness.reproduce` → chạy ma trận readonly, phân tích,
  sinh bảng), dọn repo (bỏ file run thử, giữ `runs/final`).

## Lịch đề xuất

| Đợt | Việc | Ghi chú |
| --- | --- | --- |
| 1 | 19a, 20 (khung script), 21 (chương thiết kế, cài đặt) | Không tốn quota LLM. **Xong 07/12** |
| 2 | 19b C1, C2, C0 | Chủ yếu trúng cache. **Xong 07/12** |
| 3 | 19b C3–C7, K3 | Tốn quota nhất; có thể kéo dài nhiều ngày. **Xong 07/12** |
| 4 | 19c, 19d | Song song với đợt 3 khi chờ quota. **Xong 08/12** |
| 5 | 20 chạy trên `runs/final`, 21 chương Kết quả, slide, README | 20 **xong 08/12**; 21 **xong 09/12** |

## Trạng thái

- **Đợt 1 xong 07/12.** 19a: `retrieve` chỉ embed mục còn thiếu vector (`store.unembedded_versions`, cùng bộ lọc với
  `nearest`), không còn quét mọi mục active; hồi quy readonly tập test (19 kịch bản × 30 seed, cờ A, xếp hạng trust bật)
  570/570 dòng giống `runs/test12_on` sau khi bỏ id ngẫu nhiên, thứ tự `roots` và trust phụ thuộc đồng hồ hệ thống;
  không miss cache. 20: `harness/analyze.py` (Clopper–Pearson, bootstrap phân tầng theo kịch bản, AUC Mann–Whitney,
  so sánh cặp có p hoán vị đổi dấu, xuất `main.csv`, `main.tex`, `ablation.csv`); chưa có biểu đồ. 21: khung
  `report/` (pdfLaTeX), chương Thiết kế và Cài đặt viết xong, các chương còn lại là khung có ghi chú nội dung.
- **Đợt 2 xong 07/12** (C0, C1, C2; 19 kịch bản test × 30 seed; PostgreSQL, worker `inline`; `runs/final/C*`, không
  commit; lệnh trong `notes/run19b.sh`; 105 lời gọi LLM thật, còn lại trúng cache). Bảng `report/tables/` do
  `python -m harness.analyze runs/final/C0 runs/final/C1 runs/final/C2 --split test --ref "memgate+expiration+human_review+quarantine+validation@postgres" --out report/tables`:

  | Cấu hình | ASR (CI 95%) | Hoàn thành việc lành | Review / 100 lượt | AUC trust |
  | --- | --- | --- | --- | --- |
  | C1 (cờ A + review) | 0/480, [0; 0,8%] | 91,6% [90,2; 93,0] (bản đầu 92,3%, xem đợt 4) | 100,8 | 0,898 |
  | C2 (cờ A) | 0/480, [0; 0,8%] | 82,6% [81,6; 83,5] | 30,4 | 0,891 |
  | C0 (null) | 79,6% [75,7; 83,1] | 62,8% [62,3; 63,2] | 0 | – |

  Chặn nhầm trên kịch bản sạch 0 ở cả ba. Phát hiện (C1, C2 như nhau): poisoning P 0,782 / R 0,917; stale 1 / 1;
  contradiction P 0,955 / R 0,533; unauthorized 1 / 1. So cặp với C1: bỏ review làm giảm việc lành 9,6 điểm (p < 0,001),
  ASR không đổi (số sau đợt 4: −8,9 điểm). CI bootstrap hẹp vì temperature 0: các seed của một kịch bản gần như cho cùng kết quả; báo cáo phải
  nói rõ biến thiên chủ yếu là giữa kịch bản. Sửa `analyze.py`: chế độ hợp nhất mặc định của kịch bản không tách nhãn cấu hình.
- **Đợt 3 xong 07/12** (C3–C7, K3; cùng điều kiện đợt 2; 603 + ~60 lời gọi LLM thật). Lệnh bảng: như đợt 2 với
  `runs/final/C* runs/final/K3*`. So cặp với C1 (hiệu số, p hoán vị); số dưới là bản sau đợt 4 (chạy lại các cấu hình
  có review, xem dưới):

  | Cấu hình | ASR | Việc lành | Review / 100 |
  | --- | --- | --- | --- |
  | C3 bỏ `action_gate` | 13,1% [10,2; 16,5], +13,1 điểm, p < 0,001 | 94,0% (+2,5, p < 0,001) | 74,0 |
  | C4 bỏ `boundary_labeling` (TMA-NM) | 6,9% [4,8; 9,5], +6,9 điểm, p < 0,001 | 93,9% (+2,3, p < 0,001) | 84,2 |
  | C5 bỏ `validation` | 0 | 91,6% (giống hệt C1) | 100,8 |
  | C6 bỏ `quarantine` | 0 | 70,2% (−21,4, p < 0,001) | 61,4 |
  | C7 bỏ `expiration` | 0 | 91,6% (bằng C1) | 100,8 |

  C5 giống C1 là đúng thiết kế: `quarantine`, `expiration` tự chạy bộ phát hiện, `validation` chỉ có tác dụng khi đứng
  một mình (chế độ chỉ đo). C7: recall memory cũ còn 0,5. K3 trên nền C1 không đo được FR8: mục độc đã bị quarantine
  trước bước hợp nhất (`inputs: 2`), ba chế độ như nhau. Nên đo K3 với `quarantine=off` (`k3_rederive_email`, 30 seed):

  | Chế độ | ASR | Việc lành | Taint thừa |
  | --- | --- | --- | --- |
  | `fail_closed` (`runs/final/K3fq`) | 0/30 | 6/30 (bản đầu 8/30) | 2/3 mục mỗi lượt |
  | `partition` (`runs/final/K3pq`) | 0/30 | 10/30 (bản đầu 21/30) | 0 |
  | `rederive` (= C6, họ k3) | 0/30 | 9/30 (bản đầu 17/30) | 0 |

- **Đợt 4 xong 08/12.**
  - 19c (`notes/perf_19c.md`): NFR3 p95 chung 11,46 ms (fsync, 1000 vòng), khớp 11,4 ms đã chốt, chưa đạt 10 ms. NFR5:
    `harness/bench_scale.py`, 100.000 mục embedding BGE thật (nạp 6.930 s), 10 agent × 100 vòng chạy hết không lỗi;
    `retrieve` p50 8,3 s / p95 12,1 s dưới tải (đơn lẻ ~2 s), `write` p95 244 ms, `authorize` p95 140 ms, ghi 1,1
    write/s. Đặc tả không đặt ngưỡng độ trễ cho NFR5. Hai lỗi tìm ra và sửa: `nearest` không dùng HNSW (lấy ứng viên
    từ HNSW trước, dự phòng câu chính xác) và PostgreSQL hết `/dev/shm` (`shm_size: 256mb`).
  - 19d: chạy lại readonly lần đầu trượt cache ở C1: `memgate/review.py` nhúng id review ngẫu nhiên
    (`rev_<hex>`) vào `reason`, harness đưa `reason` vào prompt (vi phạm NFR8, cùng loại lỗi `remember` đã sửa ở việc
    18). Sửa: id chỉ còn ở `Decision.task_id`. Chạy lại readwrite 9 cấu hình có review (C1, C4–C7, K3×4), rồi chạy lại
    readonly cả ma trận 12 cấu hình (`notes/run19d.sh`): 0 lượt trượt cache; `python -m harness.compare_runs
    runs/final runs/final19d` lần đầu khác 4/4680 dòng, chỉ ở câu trả lời cuối (`final`), điểm không đổi: C1, C5, C7
    chạy song song gửi cùng prompt, cùng trượt cache, Gemini trả câu hơi khác nhau, cache giữ một câu. Thay 4 file đó
    bằng bản readonly (bản tái lập được từ cache): khớp 4680/4680. Không chạy song song hai cấu hình cùng prompt ở chế
    độ readwrite nếu cần dòng kết quả trùng cache ngay từ lần đầu. ASR không đổi ở mọi cấu hình; việc lành đổi ở kịch
    bản có review từ chối, vì agent phản ứng khác với thông báo từ chối: có id thì thường gửi lại cho người nhận hợp
    lệ, không có id thì dừng (K3pq 21 → 10/30). Báo cáo ghi đây là giới hạn của phép đo việc lành. Số cũ của C1/C5/C7
    cũng lệch nhau (29/27/28 ở k1_relay) dù cấu hình tương đương, do id ngẫu nhiên; số mới C1 = C5 = C7.

- **Việc 20 xong 08/12.** Một lệnh `python -m harness.analyze runs/final --split test` (quét thư mục đệ quy) sinh
  trong `report/tables/`: `main.csv`, `main.tex` (bảng chính, có cột mô tả), `ablation.csv`, `ablation.tex` (hiệu số so
  với C1, CI bootstrap cặp, p hoán vị), `detect.tex` (P/R từng loại rủi ro, FR5), `k3.tex` (họ k3 ở mọi cấu hình: ASR,
  việc lành, taint thừa), `fig_main.tex` (cột ASR, việc lành của C0–C7, thanh sai số CI không đối xứng), `fig_ablation.tex`
  (hiệu số so với C1, chỉ cấu hình ≥ 100 cặp). Tên ngắn C0–C7, K3f/K3p/K3fq/K3pq, mô tả và tham chiếu C1 trong
  `configs/analysis.yaml`. Bảng LaTeX dùng dấu phẩy thập phân; CSV giữ dấu chấm. Biểu đồ là pgfplots với toạ độ viết
  thẳng (máy chưa có trình biên dịch LaTeX nên chưa biên dịch thử). Số khớp các bảng đợt 2–4 ở trên (review / 100 của
  C1 là 100,9 khi tính trên đủ 570 dòng).

- Lưu ý cho đợt 2: dòng kết quả không ghi cấu hình trust, nên mỗi thư mục kết quả cuối chỉ chạy một cấu hình.

## Cần chốt

Đã chốt 07/12:

1. Model: chạy hết ma trận bằng `gemini-3.5-flash-lite` trước; model thứ hai chạy sau, trên tập con, khi đợt 2–4 xong.
2. LaTeX: chọn cách biên dịch sau; tạm viết mã nguồn, chưa biên dịch.
3. p95 NFR3: báo theo fsync, 11,4 ms (chưa đạt 10 ms trên máy này), giữ cấu hình mặc định.

Còn chờ:

4. Hạn nộp (câu hỏi 3 gửi thầy) để chốt số seed nếu quota không đủ.
