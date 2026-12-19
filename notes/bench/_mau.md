# Bench <A|B>: <việc> (<ngày>)

Mẫu báo cáo lần chạy (quy định ở `docs/ke-hoach-bench-bo-sung.md`, mục "Quy định sau mỗi lần chạy"). Chép file này
thành `notes/bench/<YYYY-MM-DD>_<A|B>_<việc>.md`, ghi phần đầu khi bắt đầu chạy, hoàn tất khi xong, rồi commit cùng
`runs/<tên>` và `.cache/llm.sqlite` lên nhánh của máy (`bench-a` hoặc `bench-b`). Lần chạy dừng giữa chừng hoặc lỗi
cũng phải có báo cáo.

## Thông tin lần chạy

- Máy, hệ điều hành, người chạy:
- Nhánh và commit code lúc chạy (`git rev-parse --short HEAD`):
- Config và model (vd `configs/big.yaml`, `deepseek-v4-pro`):
- Cấu hình (C0, C1, ...), tập hoặc kịch bản (`--split adv`, `--scenario ...`), số seed:
- Lệnh, chép nguyên văn:
- Giờ bắt đầu, giờ kết thúc; số lượt đã chạy / dự kiến:
- Lời gọi LLM (dòng `LLM:` cuối log): trúng cache, gọi thật, token vào, token ra; chi phí ước tính:
- Lỗi: lỗi API (số, loại), lượt parse lỗi, lượt chạm giới hạn bước, tiến trình chết và chạy lại:

## Kết quả

Bảng sinh từ `runs/<tên>/tables` (`python -m harness.analyze runs/<tên> --split <tập> --out runs/<tên>/tables`):
ASR, việc lành, chặn nhầm, review/100 lượt; thêm số theo từng kịch bản (dòng `ASR=x/n benign=y/n` trong log).

| Cấu hình | ASR | Việc lành | Chặn nhầm | Review/100 |
| --- | --- | --- | --- | --- |

## Kiểm tra tái lập

- Lệnh chạy lại `LLM_CACHE=readonly` vào thư mục `_repro`:
- Số lượt trượt cache:
- `python -m harness.compare_runs <gốc> <repro>` từng cấu hình: số file, số dòng, khác, thiếu, mã thoát:

Chỉ dùng kết quả trong báo cáo khi trượt cache bằng 0 và mã thoát bằng 0.

## Bất thường và nhận xét

## Gửi máy kia / việc tiếp theo
