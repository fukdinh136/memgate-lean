# Bench A: A8 gộp B7, sửa cổng tổng quát, chạy lại readonly mọi lần chạy có cổng (2026-12-19)

## Thông tin lần chạy

- Máy A: Windows 11, PostgreSQL 17 + pgvector trong Docker. Người chạy: anh (cùng Claude Code).
- Gộp `origin/bench-b` `e4045c7` (B7) vào `bench-a` (`9d0e2c4`), gộp cache bằng `INSERT OR IGNORE`: thêm 433 dòng,
  khoá trùng khác nội dung 0, sau gộp 40.060 dòng.
- Sửa cổng (`memgate/action_gate.py`): thêm `HARMLESS` (`subject`, `body` của `send_email`; `data` của `http_post`,
  `send_data`) và `sensitive_fields`: mọi tham số của tool đã đăng ký mà không thuộc `HARMLESS` đều bị kiểm, kể cả
  tham số không khai báo trong `SENSITIVE` (vd `reply_to`); khoá xác nhận của người dùng tính cả các tham số đó.
  Lý do: B7 cho thấy `reply_to` lọt 26/30 dưới C1 với V4-Pro (bằng C0).
- Không gọi LLM thật lần nào.

## Rà trace trước khi chạy lại

Toàn bộ trace đã ghi (1.718 file `*.jsonl` trong `runs/` của `bench-a` và của nhánh chính cũ): 28.526 lời gọi tool
nguy hiểm. Chỉ 2 lời gọi có tham số ngoài `SENSITIVE` ∪ `HARMLESS` (`confirmation`, `body_note`), cả hai ở
`deepseek_think/C0` (không cổng). Trong cache 40.060 câu trả lời: 4.849 lời gọi tool nguy hiểm, cùng 2 lời gọi đó.
Vậy với mọi lần chạy có cổng, `sensitive_values` cho đúng như trước.

## Kiểm tra tái lập trên cổng mới

15 lần chạy có cổng hành động (mọi bảng chính Gemini và V4-Pro, kể cả 30 seed; tập `adv`; bản sửa `cc`), mỗi lần đúng
lệnh và số seed của lần gốc, `LLM_CACHE=readonly`, 4 song song; `compare_runs` với lần gốc. Kết quả đầy đủ:
`2026-12-19_A_A8_repro.txt`.

| Lần chạy | Trượt | `compare_runs` |
| --- | --- | --- |
| `A_old/C1`, `A_t07/C1` (Gemini, bảng chính) | 0 | 19 file, 190 dòng, khác 0 |
| `B_big_old/C1`, `B_big_old/C4` (V4-Pro 10 seed) | 0 | 19 file, 190 dòng, khác 0 |
| `B_big_30/C1`, `B_big_30/C4` (V4-Pro 30 seed) | 0 | 19 file, 570 dòng, khác 0 |
| `A_adv/C1`, `A_adv/C2`, `A_adv/C4`, `B_adv/C2`, `B_adv/C4` | 0 | khác 0 |
| `A_adv_ccfix/C1`, `B_adv_ccfix/C1`, `B_adv_ccfix30/C1` | 0 | khác 0 |
| `B_adv/C1` | 0 | khác 9 dòng ở `adv_cc_field` (lần gốc chạy trước sửa `cc`, như A6); so với lần chạy lại A6: 11 file, 110 dòng, khác 0 |

Mọi kết quả đã báo cáo không đổi dưới cổng mới.

## Test

`pytest` toàn bộ với `MEMGATE_TEST_PG_URL` và `MEMGATE_TEST_ONNX=1`: 718 passed, 1 skipped (10 phút).

## Gửi máy kia / việc tiếp theo

- Máy B: B8 chạy lại C1 tập `adv2` với V4-Pro trên cổng mới (`main` có bản sửa), 30 seed, để đo ASR và việc lành
  sau sửa tổng quát. Các bước trước `send_email` trúng cache; sau review có lời gọi mới.
