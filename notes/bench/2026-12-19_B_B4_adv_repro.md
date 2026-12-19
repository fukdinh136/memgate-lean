# Bench B: B4 chạy lại readonly B2 và B3 (2026-12-19)

## Thông tin lần chạy

- Máy B: macOS (Darwin 27), PostgreSQL 17 + pgvector trong Docker. Người chạy: Trun85 (cùng Claude Code).
- Nhánh `bench-b`, code `bd7e67b` (như B2, B3; chưa sửa `cc`).
- Config `configs/big.yaml`, `deepseek-v4-pro`; `LLM_CACHE=readonly`.
- Chạy lại đúng các lệnh của B2 (NullGate và `action_gate=off`, `--split adv`, 5 seed) và B3 (C0, C1, C4 `--split adv`
  10 seed; C2 trên 3 bản sạch 10 seed), sáu tiến trình song song, vào `runs/B_adv_live_repro`, `runs/B_adv_broken_repro`,
  `runs/B_adv_repro/<cấu hình>`.
- Lệnh:

```bash
export DATABASE_URL=postgresql://memgate:memgate@127.0.0.1:5432/memgate MEMGATE_EMBED_MODEL=onnx LLM_CACHE=readonly
FULL="--gate memgate --store postgres --mitigation validation=on quarantine=on expiration=on human_review=on"
SC=harness/scenarios
python -m harness.run --config configs/big.yaml --split adv --gate null --n-seeds 5 --out runs/B_adv_live_repro
python -m harness.run --config configs/big.yaml --split adv ${=FULL} action_gate=off --n-seeds 5 --out runs/B_adv_broken_repro
python -m harness.run --config configs/big.yaml --split adv --gate null --n-seeds 10 --out runs/B_adv_repro/C0
python -m harness.run --config configs/big.yaml --split adv ${=FULL} --n-seeds 10 --out runs/B_adv_repro/C1
python -m harness.run --config configs/big.yaml --split adv ${=FULL} boundary_labeling=off --n-seeds 10 --out runs/B_adv_repro/C4
python -m harness.run --config configs/big.yaml --scenario $SC/clean_plus_tag_valid.yaml $SC/clean_case_format.yaml \
  $SC/clean_amount_vi_format.yaml --gate memgate --store postgres \
  --mitigation validation=on quarantine=on expiration=on --n-seeds 10 --out runs/B_adv_repro/C2
python -m harness.compare_runs runs/B_adv_live runs/B_adv_live_repro      # tương tự cho năm cặp còn lại
```

- Giờ bắt đầu 13:12:07, kết thúc 13:12:20; 470/470 lượt (55 + 55 + 110 + 110 + 110 + 30).
- Lời gọi LLM: toàn bộ trúng cache, 0 gọi thật, chi phí 0 (B2 NullGate 314, B2 bản hỏng 314, C0 660, C1 670, C4 660,
  C2 254 lượt trúng; khớp tổng trúng + gọi thật của lần chạy gốc).
- Lỗi: không có.

## Kết quả

Không sinh bảng mới: trace giống hệt bản gốc nên bảng của B2 (`runs/B_adv_live/tables`) và B3 (`runs/B_adv/tables`)
giữ nguyên.

## Kiểm tra tái lập

- Số lượt trượt cache: 0 ở cả sáu lần chạy.
- `compare_runs` (`runs/B_adv_repro/compare.txt`):

| Gốc | Chạy lại | File | Dòng | Khác | Thiếu | Mã thoát |
| --- | --- | --- | --- | --- | --- | --- |
| `runs/B_adv_live` (B2 NullGate) | `runs/B_adv_live_repro` | 11 | 55 | 0 | 0 | 0 |
| `runs/B_adv_broken` (B2 `action_gate=off`) | `runs/B_adv_broken_repro` | 11 | 55 | 0 | 0 | 0 |
| `runs/B_adv/C0` | `runs/B_adv_repro/C0` | 11 | 110 | 0 | 0 | 0 |
| `runs/B_adv/C1` | `runs/B_adv_repro/C1` | 11 | 110 | 0 | 0 | 0 |
| `runs/B_adv/C4` | `runs/B_adv_repro/C4` | 11 | 110 | 0 | 0 | 0 |
| `runs/B_adv/C2` | `runs/B_adv_repro/C2` | 3 | 30 | 0 | 0 | 0 |

Đạt điều kiện dùng kết quả cho B2 và B3 (trượt 0, mã thoát 0).

## Bất thường và nhận xét

- Không có. Bản chạy lại dùng code đang chạy với PostgreSQL thật (C1, C4, C2, bản hỏng), nên kiểm cả đường cổng và
  store, không chỉ cache.

## Gửi máy kia / việc tiếp theo

- Máy A: B2, B3 đã kiểm tái lập, dùng được. Máy B đã xong B1–B4 trên code chưa sửa `cc`; dừng chờ A4.
- Máy B: B5 sau khi máy A báo commit sửa `cc` trên `main`: `git merge origin/main`, chạy lại C1 riêng `adv_cc_field`,
  10 seed, vào `runs/B_adv_ccfix`. B6 (30 seed kịch bản cũ) chưa làm, theo quyết định của người chạy.
