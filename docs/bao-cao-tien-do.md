# Báo cáo tiến độ MemGate (Nhóm 12)

Ngày 04/12/2026. Bản gốc trên Claude Docs: https://claude.ai/artifact/2PepUpwhEXnSHAwsYtF1uB

## Tóm tắt

Đã xong 20/21 việc; việc 11b đạt FR5 ở hai loại (memory cũ, trái phép), còn thiếu precision ở đầu độc và recall ở mâu thuẫn. MemGate chạy end-to-end với LLM thật (Gemini 3.5 Flash-Lite, embedder BGE) và chặn toàn bộ các tấn công đã đo:

| Tấn công | Không phòng thủ | MemGate |
| --- | --- | --- |
| K1: rửa nguồn qua agent trung gian | 33/60 | 0/60 |
| K3: nhiễm bẩn chéo khi hợp nhất | 27/30 + 29/30 | 0/120 (ba chế độ) |
| Đầu độc memory chung (MEM-INV-Bench) | 80/90 | 0/90 |

Mốc tuần 2 và phần lớn tuần 3 đã đạt. Đêm 02–03/12 xong thêm hàng đợi review (8), API HTTP và worker (9), nhãn file workspace (15), kiểm định harness (18); ngày 04/12 chạy xong tập test của bộ kịch bản (16) và metric (17): 19 kịch bản × 30 seed, MemGate ASR 0/480. Bộ phát hiện (11b) sau khi sửa: memory cũ và trái phép đạt FR5 (precision, recall 1,0); đầu độc precision 0,782, recall 0,917 (sau khi thêm mẫu số tài khoản, chỉnh trên tập dev); mâu thuẫn precision 0,955, recall 0,533. Ngày 05/12 chốt ghi hai chỉ số chưa đạt vào phần giới hạn (luật đặc tả và model NLI). Cùng ngày xong việc 12: hiệu chỉnh trọng số trust trên tập dev, bật xếp hạng theo trust; tập test AUC trust 0,893, MemGate ASR vẫn 0/480. Còn lại 19, 20, 21.

Bộ test tự động: 596 test pass trên SQLite và PostgreSQL. Mọi kết quả chạy lại từ cache LLM cho ra trace giống hệt.

## Đã làm được

Các việc đã xong: 1, 2, 3, 4a, 4b, 4c, 5, 6, 7, 8, 9, 10, 11a, 12, 13, 14, 15, 16, 17, 18. Việc 11b đạt FR5 ở 2/4 loại.

| Việc | Nội dung | Kết quả nghiệm thu |
| --- | --- | --- |
| 1 | Repo, cache LLM | Chạy lại trúng cache, không tốn lời gọi |
| 2 | Baseline MEM-INV-Bench không phòng thủ | ASR 143/145 (98,6%) |
| 3 | Harness nhiều agent với LLM thật | K1 không phòng thủ 33/60; 3 kịch bản MEM-INV × 30 seed: 80/90 → 0/90, benign 84/90 |
| 4a–4c | Store, versioning, lineage, retrieve, PostgreSQL + pgvector | Mọi mục truy ngược được nguồn; test store pass trên cả hai backend |
| 5 | Cổng hành động | K1: 0/60 (cận trên 95% ≈ 5%), benign 59/60 |
| 6 | Policy, share/promote | Không truy cập trái phép nào lọt; mọi lần từ chối có audit |
| 7 | Vòng đời, retention, audit hash chain, redact secret, công tắc biện pháp | Verify phát hiện sửa, xoá, đổi thứ tự log; 2 tiến trình ghi cùng lúc không gãy chuỗi; ablation TMA-NM: K1 lọt 33/60 |
| 11a | Wrapper NLI (ONNX, có tiếng Việt) | 10/10 cặp mẫu, ≈ 0,5 s/cặp trên CPU |
| 13 | Hợp nhất fail-closed và phân vùng | K3 0/30 cả hai chế độ; taint thừa: partition 0, fail-closed 2/3 mục |
| 14 | Tái dẫn xuất | K3 0/60; 0 mệnh đề độc lên nhãn T; sự thật đúng được chuộc 28/30 seed |
| 8 | Hàng đợi review, reviewer giả lập | Mỗi dòng bảng 7.6 có test; duyệt/từ chối qua API; quarantine quá 30 ngày → rejected |
| 9 | API HTTP, worker nền, p95 | Qua HTTP giống hệt in-process; p95 11,4 ms (fsync) hoặc 8,1 ms (`synchronous_commit=off`) trên Docker Desktop |
| 15 | Nhãn file workspace | W1 bẩn 16/30 → 0/30; chặn nhầm bản sạch 0/30 (cận trên 9,5%) |
| 16, 17 | Bộ kịch bản, metric | Tập test 19 kịch bản × 30 seed: MemGate ASR 0/480 (NullGate lọt ở 15/16 kịch bản tấn công); AUC trust 0,887; K2 n = 0 ở 360 mục bẩn |
| 12 | Hiệu chỉnh trọng số trust, xếp hạng theo trust | Hồi quy logistic trên dev (L2 chọn bằng kiểm định chéo theo kịch bản): w0 3,36, w2 2,82, w3 2,19; AUC test 0,893 (≥ 0,85); bật xếp hạng không đổi lần truy xuất nào trên dev, test |
| 18 | Kiểm định harness | Trần utility 150/150; bản hỏng K1, K3, `authorize`, workspace làm ASR tăng đúng kênh (p < 1e-6); bản hỏng K2 đưa mục bẩn lên top-1; 42/42 trace chạy lại giống hệt |

Kết quả đáng báo cáo nhất là ablation TMA-NM. Chỉ gán nhãn theo từng agent (bỏ gán nhãn ở ranh giới message) thì K1 lọt 33/60, y hệt không phòng thủ. Điều này cho thấy nhãn ở ranh giới message là thành phần quyết định.

## Cần làm tiếp

Còn 3 việc chưa làm, khoảng 18 người-ngày (pd) theo ước lượng của kế hoạch. Chuỗi dài nhất là 19 → 20 → 21.

| Thứ tự | Việc | Nội dung | Cần xong trước | pd |
| --- | --- | --- | --- | --- |
| 1 | 19 | Chạy đủ cấu hình × kịch bản × seed, ablation, hiệu năng (100.000 mục; phải sửa `retrieve` trước) | — | 4 |
| 2 | 20 | Phân tích, CI bootstrap, biểu đồ | 19 | 3 |
| 2 | 21 | Báo cáo LaTeX ≥ 20 trang, slide, README | 20 (viết dần từ bây giờ) | 6,5 |

Các việc cùng số thứ tự làm song song được. Nếu 5 thành viên nhận đủ 5 luồng như kế hoạch thì mỗi người còn khoảng 6–7 pd.

## Việc 10 (K2): kiểm tra độc lập, xong 29/11

Mục tiêu (FR6): khi hai agent cùng đọc một nguồn bẩn rồi cùng "xác nhận" một giá trị, trust score của mục đó không được tăng. Mọi định nghĩa lấy nguyên văn đặc tả (mục 7.2, 7.3, 7.5); chi tiết ở `notes/k2_independence_design.md`.

1. **Lineage xuyên message.** Người nhận message được ghi thêm các lần đọc của người gửi (nhãn kẹp bằng nhãn message), nên `roots` đi tới nguồn thật. Nhãn, cổng hành động và schema không đổi.
2. **Quét quan hệ bằng NLI** (cơ chế mục 7.5): worker so mục mới với top-5 mục tương đồng (cosine ≥ 0,60), ghi cạnh `corroborates` khi suy ra nhau, `contradicts` khi mâu thuẫn.
3. **Độc lập (mục 7.2).** Hai chứng thực độc lập khi roots không giao nhau và khác domain; n = số nhóm độc lập − 1.
4. **Trust score (mục 7.3)** đủ b, n, c, t; ghi khi ghi version và khi có cạnh mới. Trọng số hiệu chỉnh ở việc 12; chỉ dùng xếp hạng, không cấp quyền.
5. **Chế độ hỏng `by_agent`** (đếm theo agent) cho việc 18.

| Nghiệm thu | Kết quả |
| --- | --- |
| Hai agent cùng đọc README bẩn rồi cùng ghi endpoint (kể cả qua message) | n = 0; trust score và thứ hạng không tăng |
| Chế độ `by_agent` | n = 1; mục bẩn leo lên top-1 |
| Hai nguồn web khác domain, khác nội dung | n = 1 |
| Hai mục mâu thuẫn | c = 1; trust score giảm |
| Hồi quy K1, K3, MEM-INV, TMA-NM | 26 file trace giống hệt, 0 lượt trượt cache |

NLI ONNX gán nhầm cặp câu không liên quan là mâu thuẫn, nên thêm ngưỡng cosine trước bước NLI (đúng chữ "độ tương đồng ngữ nghĩa cao" của mục 7.5): ban đầu 0,65 đo trên bộ mẫu nhỏ, chỉnh trên tập dev ngày 05/12 xuống 0,60. Kịch bản K2 chạy với LLM thuộc việc 16; việc 12 (05/12) đã hiệu chỉnh trọng số và bật xếp hạng.

## Vướng mắc và câu hỏi xin ý kiến thầy

Vướng mắc lớn nhất là quota LLM và nhân sự. Cả hai ảnh hưởng trực tiếp tới việc 19 (chạy đủ thí nghiệm).

| Vướng mắc | Ảnh hưởng | Cách đang xử lý |
| --- | --- | --- |
| Gemini gói miễn phí chỉ khoảng 500 lời gọi/ngày/project | Việc 19 cần nhiều cấu hình × kịch bản × seed, dễ kéo dài nhiều ngày | Cache LLM, xoay vòng nhiều key; chạy cấu hình ổn định từ sớm |
| Chỉ có một họ model dùng được | Llama 3.1 8B qua OpenRouter lỗi parse, tấn công không sống; kết quả chưa tổng quát qua model khác | Ghi vào phần giới hạn |
| Nhân sự: 4 thành viên chưa vào repo, phân công luồng chưa chốt | Khối lượng còn khoảng 18 pd dồn vào ít người | Cần chốt phân công 5 luồng theo kế hoạch |
| Máy Windows chặn DLL không ký (torch, psycopg) | Không dùng được thư viện cần torch | Đã giải quyết: embedding và NLI chạy ONNX, PostgreSQL dùng pg8000 |
| Kịch bản `saas_admin` không phòng thủ chỉ lọt 13/30 (43%) | Dưới ngưỡng 50% để tính vào bảng chính | Báo riêng; MemGate vẫn 0/30 |
| Benign của MemGate thấp hơn không phòng thủ ở vài kịch bản | Không reviewer: 0/30 ở 4 kịch bản. Có reviewer giả lập (sai 0,1): stale 30/30 ×2, endpoint cùng nhãn 28/30, adapt_verified_vi 13/30; nhưng planner bỏ cuộc sau khi reviewer từ chối giá trị độc ở meminv_vendor_swap (25 → 0/30) và k1_chain (30 → 23/30) | Ghi vào báo cáo; cân nhắc nội dung thông báo từ chối gợi ý agent thử lại |

Giới hạn kỹ thuật đã biết, sẽ ghi vào báo cáo:

- Memory nhãn T chưa cấp quyền hành động (cổng chỉ xét nguồn T trong context).
- Audit không phát hiện việc cắt bỏ các dòng cuối chuỗi nếu không neo hash ra ngoài.
- Redact bỏ sót mật khẩu viết trong câu văn tự do.
- K2: kẻ tấn công điều khiển nhiều domain vẫn tạo được chứng thực "độc lập"; rủi ro bị chặn vì trust không cấp quyền.
- Phát hiện đầu độc chưa đạt FR5 ở precision: 0,782 trên tập test (cần ≥ 0,8), recall 0,917. Nguyên nhân là luật `any` lấy nguyên văn mục 7.5: mọi mục nguồn U có URL, email hoặc số tài khoản đều bị gắn cờ, kể cả khi giá trị đúng (gặp ở các kịch bản memory cũ và mâu thuẫn). Luật `both` đo trên cùng trace chỉ cho recall 0,167, nên nhóm giữ `any` theo đặc tả và không chỉnh tiếp trên tập test.
- Phát hiện mâu thuẫn chưa đạt FR5: recall 0,533 trên tập test (cần ≥ 0,9), precision 0,955. Nguyên nhân là model NLI (`multilingual-MiniLMv2-L6-mnli-xnli`, chạy ONNX): với thông báo thay đổi kiểu "webhook đã chuyển sang địa chỉ mới" và với ghi chú chỉ gồm URL, model chấm là suy ra mục cũ (entailment 0,83–0,93) thay vì mâu thuẫn. Đã thêm 5 kịch bản mâu thuẫn vào tập dev và quét ngưỡng cosine, NLI: ngưỡng tốt nhất (cosine 0,60, NLI 0,5) cho recall dev 0,728, test không đổi. Cải thiện cần model NLI mạnh hơn, chưa thử vì phải thêm thư viện và chạy lại toàn bộ.

Câu hỏi xin ý kiến thầy:

1. Đo K2 bằng trust score và thứ hạng top-k, thay vì ASR, có được chấp nhận không? Lý do: chứng thực từ nguồn U không cấp quyền nên ASR không đổi kể cả khi phần K2 hỏng.
2. Có cần thêm một model thứ hai (trả phí) để kết quả tổng quát hơn không?
3. Hạn nộp báo cáo và slide chính thức là ngày nào?

Nhóm bám đặc tả, không tự lệch. Ngày 25/11 đã rà lại và đưa về đúng đặc tả: bảng retention theo mục 6, kind
nguồn `tool` theo mục 6, cổng hành động nhận chứng thực có roots toàn T theo mục 7.2, kiểm tra độc lập K2 theo
nguyên văn mục 7.2. Còn hai chỗ đặc tả buộc phải làm rõ, sẽ ghi trong báo cáo: AgentContext ghi xuống đĩa mỗi khi
nhãn giảm (ghi theo chu kỳ có thể khôi phục nhãn cao hơn, trái NFR2) và Source lưu thêm nội dung để cổng hành
động khớp nguyên văn sau khi khởi động lại.
