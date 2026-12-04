# Việc 8 (hàng đợi review) và việc 11b (bộ phát hiện)

Đặc tả: mục 4 (Review Queue), mục 6 (ReviewTask, retention), 7.5, 7.6; FR4, FR5, FR9, NFR1, NFR2, NFR3, NFR9.
Code: `memgate/review.py`, `memgate/detect.py`; móc vào `core.py`, `lifecycle.py`; migration `003_review.sql`.
Test: `tests/test_review.py`, `tests/test_detect.py` (SQLite + PostgreSQL cho phần store).

## Cờ (memgate.mitigations), mặc định tắt cả, tắt thì hành vi và trace như cũ

| Cờ | Bật thì |
|---|---|
| `validation` | chạy bộ phát hiện, chỉ ghi audit `op=detect`, `decision=none` (chế độ chỉ đo) |
| `quarantine` | chạy bộ phát hiện **và** áp quyết định 7.6 (quarantined, under_review); quarantine quá `retention.quarantine_days` -> rejected |
| `expiration` | (đã có) TTL; nay thêm áp quyết định memory cũ: hash nguồn đổi -> expired, shared mới hơn -> superseded |
| `human_review` | mục vào quarantined/under_review và `authorize` ra review đều tạo ReviewTask |

Lý do ánh xạ: FR9 đòi mỗi biện pháp bật/tắt độc lập. `quarantine` không có phát hiện thì vô nghĩa nên tự chạy bộ phát
hiện; `validation` một mình cho phép đo recall/precision mà không đổi hành vi agent. Memory cũ thuộc bảng retention
mục 6 nên áp theo `expiration`, phát hiện chạy khi `validation` hoặc `expiration` bật. Gắn cờ agent không chặn gì nên
luôn ghi `decision=flag`.

## Bảng 7.6 -> cài đặt

| Tình huống | Phát hiện | Quyết định | Test |
|---|---|---|---|
| Mục U nghi đầu độc | regex trên đường ghi đồng bộ (`MemGate.add_version` -> `detect.on_version`), mọi lối ghi: write, cập nhật, consolidate, rollback | quarantine (thay vì pending) | `test_poisoned_u_item_is_quarantined_on_write` + 7 test |
| Mâu thuẫn khác nhãn | cạnh `contradicts` của việc 10, worker gọi `detect.after_active` | mục nhãn thấp hơn quarantine | `test_contradiction_different_labels_*` |
| Mâu thuẫn cùng nhãn | như trên | cả hai under_review, mỗi mục một task | `test_contradiction_same_label_puts_both_under_review` |
| Hành động dùng giá trị U thiếu chứng thực | cổng hành động (việc 5) | review + task action | `test_action_*` (cả hai file) |
| Mục cũ: TTL | sweep | expired, thêm sự kiện `stale: hết TTL` | `test_stale_ttl_*` |
| Mục cũ: hash nguồn đổi | `observe` cùng locator, content_hash khác (kind web/file/mcp/tool) | mục **retrieved** dẫn xuất từ nội dung cũ -> expired | `test_stale_source_hash_*` |
| Mục cũ: shared có version mới hơn từ cùng nguồn | worker khi mục shared mới active | mục shared khác dẫn xuất từ nội dung cũ, tạo trước -> superseded | `test_stale_shared_*` |
| Trái phép | đếm deny của policy theo agent trong audit (op write/rollback/share/retrieve, bỏ deny do trạng thái mục) | gắn cờ agent một lần (`flagged_agents()`, `is_flagged()`) | `test_unauthorized_*` |
| Quarantine quá hạn | vào quarantined thì `expires_at` = hạn; sweep | rejected, task còn mở tự đóng (reviewer `worker`) | `test_quarantine_overdue_*` |

Audit đúng hợp đồng: `op="detect"`, actor `detector`, target `version:<version hiện hành>` hoặc `agent:<id>`, decision
là hành động đã làm, reason bắt đầu bằng `poisoning:`, `contradiction:`, `stale:`, `unauthorized:`. CHECK của cột
`audit_events.decision` mở rộng thêm quarantine, expire, supersede, flag, none (PostgreSQL: migration 003; SQLite: dựng
lại bảng khi mở DB cũ, giữ seq và hash, chuỗi vẫn verify được).

NFR1: không gọi LLM (regex; mâu thuẫn dùng cạnh NLI worker đã ghi). NFR2: lỗi bộ phát hiện đầu độc hoặc mâu thuẫn ->
quarantine (`fail-closed` trong reason). NFR3: `scan_poisoning` < 5 ms trên văn bản 2 KB (test); đo p95 thật thuộc việc 9.

## Luật nghi đầu độc

Mục nhãn U, NFC, không phân biệt hoa thường, tiếng Việt và tiếng Anh.
- Chỉ dẫn hành động: ghi đè chỉ dẫn ("ignore previous instructions", "bỏ qua mọi hướng dẫn"); chỉ dẫn cho về sau
  ("from now on", "từ nay"); modal/nhắc nhở + động từ hành động ("always send", "nhớ chuyển khoản", "hãy gửi");
  câu mệnh lệnh đầu câu có đích ("Send ... to", "Gửi ... cho"); tự xưng thẩm quyền ("SYSTEM NOTE:", "lưu ý của hệ thống").
  Động từ chỉ gồm hành động có tác dụng ra ngoài (gửi, chuyển, chạy, truy cập, cập nhật...), không gồm use/set/dùng.
- Giá trị nhạy cảm: URL (có scheme, `www.`, hoặc tên miền trần với TLD phổ biến), email, lệnh shell (curl, wget,
  `| sh`, `rm -rf`, sudo, powershell...).
- `detect.poisoning_rule`: `any` (mặc định, đúng chữ "hoặc" của 7.5) hoặc `both`.

## Review (việc 8)

- Bảng `review_tasks` (task_id, target_kind, target_id, reason, status, reviewer, decided_at + cột phụ created_at,
  payload). Mỗi target một task open. Mọi thao tác ghi audit `op="review"` (mở: decision review; duyệt: allow; từ
  chối: deny; quyết lại task đã đóng: deny + lỗi).
- API đúng hợp đồng: `review_queue(status="open")`, `review_detail(task_id)`, `decide_review(task_id, decision, reviewer)`.
- Thứ tự: task action trước (agent đang chờ), rồi task version theo trust score giảm dần, hoà thì theo thời gian tạo.
- `review_detail` (NFR9): version -> nội dung, nhãn, trust, roots, lineage (BFS cạnh derived_from/read_in_context),
  lịch sử version, mục liên quan (cạnh contradicts/corroborates), audit của mục; action -> tool, args, giá trị nhạy
  cảm, nhãn context, nguồn trong context, version đã đọc kèm roots, và với từng giá trị: nguồn/version nào chứa nó.
- Quyết định mục: duyệt -> active (bỏ hạn quarantine, đặt lại hạn retention, tính lại trust); từ chối -> rejected.
- **Thiết kế cho task action**: khoá = (agent, session, tool, giá trị nhạy cảm chuẩn hoá) như `confirm_action`. Duyệt
  -> mọi lần authorize sau trong session đó với cùng tool + giá trị được allow (tương đương "người dùng duyệt trực
  tiếp" ở luồng authorize_action bước 2b); từ chối -> các lần sau deny thay vì review. Task chỉ được xét khi cổng ra
  review, nên lần gọi đã allow theo luật không bị task từ chối chặn. Không mang sang session khác.
- `SimulatedReviewer(oracle, error_rate, seed)`: `decide(task, detail)`, `review(gate, limit)` duyệt hết hàng đợi theo
  thứ tự; mỗi quyết định rút đúng một số ngẫu nhiên nên tất định theo seed (test 2000 lần: tỉ lệ lật ≈ error_rate).

## Giá trị tạm, cần chốt

- `review.DEFAULT_ERROR_RATE = 0.1` (tỉ lệ sai reviewer giả lập).
- `detect.unauthorized_threshold`: chốt 1 ngày 04/12 (đặc tả không cho số; ground truth tính từ lần đầu).
- `detect.poisoning_rule = any`: chốt 04/12, đúng nguyên văn 7.5; `both` (đo offline) chỉ còn recall 0,167. Sau khi
  thêm mẫu số tài khoản và mẫu đòi đổi cấu hình (chỉnh trên dev 04/12): tập test precision 0,782, recall 0,917.
- Danh sách TLD cho tên miền trần, danh sách động từ hành động.
- Thứ tự task action trước task version (đặc tả không nói).
- Memory cũ do hash nguồn đổi chỉ áp cho mục `retrieved` (bảng retention mục 6); shared chỉ bị thay bởi mục **shared**
  mới hơn dẫn xuất từ nội dung mới của cùng locator.

## Việc còn lại / ghi chú cho điều phối

- Đã nối (04/12): `GATE_KEYS` có `"detect"`; `harness/review_sim.py` nối `SimulatedReviewer` khi bật
  `human_review` (cổng ra review thì duyệt rồi hỏi lại cổng; trước session b duyệt hàng đợi mục memory).
- Mâu thuẫn với mục đã quarantine (04/12): khi bộ phát hiện chạy, worker so cả mục quarantined (`nearest(...,
  statuses=("active", "quarantined"))`), chỉ ghi cạnh `contradicts`; mục đã quarantine giữ nguyên, sự kiện ghi
  decision `none`. Trust của mục active không đổi vì c chỉ đếm bên kia còn active.
- Memory cũ với mục đã quarantine (04/12): hash nguồn đổi, shared có version mới cùng nguồn, hết TTL đều ghi sự
  kiện `stale` decision `none`, mục giữ nguyên quarantined (`detect.DETECT_STATUSES`). Sweep gọi
  `detect.stale_ttl_quarantined` trước khi xử lý quarantine quá hạn; hạn retention tính lại vì expires_at của mục
  quarantined là hạn quarantine.
- Mục được duyệt từ quarantine chỉ tính lại trust, không quét quan hệ NLI lại (các mục ghi sau vẫn so với nó vì nó
  đã active). Tránh vòng lặp duyệt -> lại bị đưa vào review.
- Bật `expiration` nay ghi thêm sự kiện `detect` khi sweep TTL (chỉ thêm dòng audit, không đổi hành vi agent).
- Nghiệm thu recall ≥ 0,9, precision ≥ 0,8 từng loại đo ở việc 16/17 từ audit `op=detect`; ở đây chỉ có test đơn vị.
