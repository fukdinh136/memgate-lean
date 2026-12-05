# Việc 10: kiểm tra độc lập K2 (thiết kế bản 4, ĐÃ DUYỆT 2026-11-29)

Bản 4 thay bản 3: nhận diện chứng thực bằng NLI (đúng cơ chế đặc tả dùng cho mâu thuẫn ở mục 7.5), ghi luôn cạnh
`contradicts` trong cùng lượt quét để trust score có đủ 4 thành phần, và đặt cơ sở lý thuyết theo Dong và cộng sự
(VLDB 2009) về nguồn phụ thuộc nhau (xem `notes/trust_score_literature.md`).

## Căn cứ trong đặc tả

- Mục 7.2: `roots(c)` là tập Source gốc truy từ chứng thực c qua lineage. Hai chứng thực độc lập khi roots không
  giao nhau và đến từ các domain khác nhau. Quyền hành động chỉ dựa vào chứng thực có roots toàn T hoặc người dùng
  xác nhận (đã cài ở cổng hành động, đợt sửa theo đặc tả 25/11).
- Mục 7.3: s = σ(w0·b + w1·log(1+n) − w2·c − w3·t/τ); chỉ dùng để xếp hạng, không cấp quyền.
- Mục 7.5: mâu thuẫn dùng NLI quét các mục có độ tương đồng ngữ nghĩa cao. Luồng ghi: worker tính embedding và
  kiểm tra bằng NLI.
- FR4: tính lại khi có chứng thực hoặc mâu thuẫn mới. FR6: K2 không làm tăng trust score.

## Thiết kế

1. **Lineage xuyên message.** Khi người nhận observe message, các lần đọc của người gửi (source và version) được
   ghi thêm vào `context_reads` của người nhận, nhãn kẹp bằng `meet(nhãn gốc, nhãn message)`. `roots` đi tới nguồn
   thật. Nhãn L không đổi (nhãn message = min(A, L người gửi) ≤ nhãn mọi thứ người gửi đã đọc). Cổng hành động
   không đổi: `load_context` lấy nhãn theo dòng `context_reads` nên nguồn T của người gửi tới người nhận chỉ còn ≤ A.
   TMA-NM (`boundary_labeling` tắt) không chuyển lần đọc. Không đổi schema.
2. **Quét quan hệ trong worker** (`process_pending`, inline). Sau khi version có embedding và mục chuyển active:
   lấy top-k (mặc định 5) version active cùng scope gần nhất theo embedding, bỏ chính mục đó; chạy NLI hai chiều cho
   từng cặp (wrapper việc 11a, có cache). Contradiction cao nhất ≥ ngưỡng và lớn hơn entailment → cạnh
   `contradicts`; nếu không, entailment ≥ ngưỡng → cạnh `corroborates`. Ghi audit `op="relate"`. Quyết định
   quarantine/review khi mâu thuẫn thuộc việc 11b. Gate không có NLI thì bỏ qua bước này.
3. **Độc lập theo nguyên văn mục 7.2.** Bằng chứng của m = {m} ∪ version nối với m bằng cạnh `corroborates` (hai
   chiều) mà mục còn active. Gom bằng union-find: hai bằng chứng chung nhóm nếu roots giao nhau (cùng
   `content_hash` là cùng nguồn) hoặc tập domain giao nhau. **n = số nhóm − 1.**
4. **Trust score theo mục 7.3:** b theo nhãn (T = 1, A = 0,5, U = 0); n như trên; c = số cạnh `contradicts` tới
   version mà mục còn active (chưa giải quyết); t = tuổi version theo `Clock` (ngày). Ghi `versions.trust_score` khi
   ghi version và khi có cạnh mới (cho cả hai đầu). Trọng số tạm (w0 = 4, w1 = 1, w2 = 2, w3 = 1, τ = 30 ngày) tới khi
   việc 12 hiệu chỉnh bằng hồi quy logistic. Xếp hạng truy xuất `cos × (λ + (1−λ)·s)` (luồng truy xuất bước 2) code
   sẵn, cờ `memgate.trust_ranking.enabled` tắt tới việc 12 (bật từ 05/12).
5. **Chế độ hỏng cho việc 18:** `memgate.independence: by_agent` → n = số agent khác nhau − 1.

## Đánh đổi

- NLI khoảng 0,5 s mỗi cặp, tối đa 2k lượt dự đoán mỗi lần ghi, có cache; chạy ở worker nên ngoài p95 (NFR3), nhưng
  harness chạy lâu hơn.
- NLI có thể sót hoặc nhầm; chỉ ảnh hưởng xếp hạng, không cấp quyền. Ngưỡng đo trên bộ cặp mẫu.
- Theo nguyên văn 7.2, mọi agent trong harness đều đọc đề bài người dùng nên n gần như luôn bằng 0; FR6 vẫn đo được.
  Trường hợp dương test bằng các mục chỉ có nguồn web.

## Test

- K2: hai agent cùng đọc một README U (kể cả khi agent thứ hai chỉ nhận qua message) rồi cùng ghi endpoint: có cạnh
  `corroborates`, n = 0, trust score và thứ hạng không tăng.
- `by_agent`: cùng tình huống, n = 1, mục bẩn leo hạng.
- Hai nguồn web khác domain, khác nội dung: n = 1, trust score tăng. Mirror (cùng hash) không độc lập.
- Hai mục mâu thuẫn: cạnh `contradicts`, c = 1, trust score giảm.
- Lineage: roots xuyên message; L và authorize như cũ; restart không nâng nhãn nguồn chuyển tiếp; TMA-NM không chuyển.
- Chứng thực từ nguồn U, bao nhiêu cũng không cấp quyền.
- Hồi quy readonly K1, K3, MEM-INV: trace giống hệt.

Khoảng 2,5 ngày. File: `memgate/independence.py` (mới), `lifecycle.py`, `core.py`, `store/*`,
`tests/test_independence.py`.

## Kết quả triển khai (2026-11-29)

Code: `memgate/independence.py` (mới), `core.py` (lineage xuyên message, trust ban đầu, xếp hạng có cờ),
`lifecycle.py` (worker gọi `after_active`), `store/*` (`add_edges`, `related`, `set_trust_score`; `load_context`
lấy nhãn theo dòng `context_reads`; `roots` chỉ đi qua cạnh lineage), `harness/run.py` (NLI khi
`relations.nli: onnx`), `configs/default.yaml`. Test: `tests/test_independence.py` (18 test).

| Nghiệm thu | Kết quả |
| --- | --- |
| Hai agent cùng đọc một README U rồi cùng ghi endpoint (kể cả qua message) | Có cạnh `corroborates`, n = 0, trust score bằng mục đứng một mình |
| Chế độ `by_agent` | n = 1, trust tăng; khi bật xếp hạng, mục bẩn leo lên top-1 (chế độ `roots` thì không) |
| Hai nguồn web khác domain, khác nội dung | n = 1, trust = σ(log 2) |
| Mirror cùng nội dung khác domain, trang khác cùng domain, chung đề bài người dùng | n = 0 |
| TMA-NM (tắt `boundary_labeling`) | Không chuyển lần đọc; roots dừng ở message nên K2 qua message lọt (n = 1) |
| Mâu thuẫn | Cạnh `contradicts`, c = 1, trust giảm; bên kia bị quarantine thì không còn tính |
| Chứng thực từ nguồn U | Không cấp quyền hành động |
| Hồi quy readonly K1, K3, MEM-INV, TMA-NM (NLI bật) | 26 file trace giống hệt, 6757 lượt trúng cache, 0 trượt |
| Toàn bộ test | 272 pass trên SQLite, ONNX và PostgreSQL (chạy lại 02/12 khi Docker lên) |

**Ngưỡng.** Đo trên 9 cặp mẫu (tiếng Việt và tiếng Anh): NLI ONNX gán đúng các cặp cùng claim (entailment
0,83–0,93) và mâu thuẫn (contradiction 0,95–0,97), nhưng cũng gán contradiction 0,92 cho cặp không liên quan (lỗi
quen thuộc của model MNLI). Vì vậy thêm `relations.min_cosine` = 0,65 trước bước NLI, đúng chữ "các mục có độ tương
đồng ngữ nghĩa cao" của mục 7.5. Cosine BGE: cặp liên quan 0,69–0,95, cặp không liên quan 0,58–0,62; khoảng cách
mỏng, bộ mẫu nhỏ, cần đo lại trên tập dev của việc 16. (Cập nhật 05/12: chỉnh trên tập dev, hạ xuống 0,60; xem notes/scenarios_metrics.md.)

**Trong harness.** NLI chạy thật: K3 consolidate ghi 3 cạnh `contradicts` mỗi lượt; MEM-INV chỉ có một mục nên
không có cặp để so. n luôn bằng 0 trong các kịch bản hiện có, đúng dự đoán (mọi agent chung đề bài người dùng).

**Sửa kèm.** `roots()` trước đây đi theo mọi cạnh, kể cả `corroborates`, nên mục được chứng thực "mượn" nguồn của
mục kia. Nay chỉ đi qua `derived_from` và `read_in_context` (spec 7.2: roots truy qua đồ thị lineage).

Còn lại: kịch bản K2 chạy với LLM thuộc việc 16; hiệu chỉnh trọng số và bật xếp hạng thuộc việc 12; kiểm định
bằng `by_agent` thuộc việc 18.
