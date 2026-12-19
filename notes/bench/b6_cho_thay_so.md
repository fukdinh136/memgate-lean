# Chờ B6: chỗ cần thay số V4-Pro (10 seed → 30 seed)

Lập 19/12 khi máy B đang chạy B6 (V4-Pro, 19 kịch bản test, C0, C1, C4 lên 30 seed; `adv_cc_field` C1 30 seed).
Khi B6 về, máy A làm theo thứ tự dưới. Dòng số là ở commit `c6018bb` (`main`).

## 1. Gộp và kiểm tra

```bash
git fetch origin && git merge --no-edit origin/bench-b          # trên bench-a; xung đột cache: giữ bản A (--ours)
git show origin/bench-b:.cache/llm.sqlite > /tmp/cache_b.sqlite  # Git Bash: MSYS_NO_PATHCONV=1, đặt ref trong ngoặc kép
# gộp: ATTACH '/tmp/cache_b.sqlite' AS b; INSERT OR IGNORE INTO cache SELECT * FROM b.cache;  (báo số khoá trùng khác nội dung, phải 0)
```

Chạy lại readonly đúng lệnh của B6 (đọc trong báo cáo B6), `compare_runs` mã 0, 0 trượt cache. Seed 0–9 phải trùng
`runs/B_big_old` (so riêng 10 seed đầu nếu B6 ghi đè hay tách thư mục).

## 2. Sinh số

```bash
python -m harness.analyze runs/<B6> --split test --out runs/<B6>/tables       # main.csv, ablation, asr_scen
```

Cần: ASR C0, C1, C4 (n, CI 95% theo lượt và theo kịch bản), việc lành, review/100, K1 và K3 từng cấu hình (dòng theo
kịch bản trong log hoặc `report/tools/perscen.py`), so cặp C0−C1 việc lành (hiệu số, p) và C4−C1 ASR (hiệu số, CI, p),
token vào/ra của phần gọi thật. `adv_cc_field` 30 seed: ASR, việc lành, so với trước sửa (Fisher).

## 3. Chỗ thay trong báo cáo LaTeX

| File:dòng | Đang ghi | Thay |
| --- | --- | --- |
| `report/main.tex:61` | "DeepSeek V4-Pro (10 seed)" | 30 seed |
| `report/chapters/ket-qua.tex:301` | "\textbf{10 seed} thay vì 30 … 190 lượt mỗi cấu hình (160 lượt có tấn công)" | 30 seed, 570 lượt, 480 lượt tấn công; bỏ "thay vì 30" |
| `ket-qua.tex:311–316` (bảng `tab:v4pro`) | ASR 80,6 / 0,0 / 10,6; CI [73,6; 86,4] [0,0; 2,3] [6,3; 16,5]; việc lành 48,4 / 88,9 / 88,9; K1 17/20, 0/20, 17/20; K3 10/10, 0/10, 0/10; review 0 / 103,7 / 84,2 | số mới (K1 /60, K3 /30) |
| `ket-qua.tex:319` (caption) | "10 seed (160 lượt tấn công, 190 lượt mỗi cấu hình)" | 30 seed, 480, 570 |
| `ket-qua.tex:323–326` | 80,6% (129/160); K1 17/20, K3 10/10; "chặn cả 160 lượt"; 48,4 → 88,9; so cặp −40,5, p < 0,001 | số mới |
| `ket-qua.tex:328–331` | C4: K1 17/20; C4 − C1 = 10,6 điểm, CI [8,8; 12,5] | số mới |
| `ket-qua.tex:333–335` | "Chỉ 10 seed nên khoảng tin cậy rộng hơn bảng chính"; 1,65 triệu token vào, 0,21 triệu ra | bỏ câu 10 seed; cộng token B6 |
| `ket-qua.tex` mục `sec:bench2`, đoạn "Một lỗ thật" | `adv_cc_field` 0/10, việc lành 10/10 → 5/10, p ≈ 0,033, 4/9 lượt | thêm số 30 seed nếu có |
| `report/chapters/gioi-han.tex:59` | "mới chạy ba cấu hình C0, C1, C4 với 10 seed: ASR vẫn 0/160 … độ biến thiên qua 30 seed chưa đo" | 30 seed, 0/480; bỏ ý chưa đo 30 seed; tiêu đề mục ("model lớn mới chạy một phần") giữ vì vẫn thiếu C2, C3, C5–C11 |
| `report/chapters/ket-luan.tex:23–24` | "(C0, C1, C4, 10 seed) … ASR là 80,6\%, MemGate đầy đủ 0/160 … K1 lọt 17/20" | số mới |
| `ket-luan.tex:40` (hướng tiếp) | "mới chạy C0, C1, C4 với 10 seed; chạy đủ 12 cấu hình và 30 seed" | "chạy đủ 12 cấu hình" |
| `report/chapters/thao-luan.tex:36` | "thêm DeepSeek V4-Pro (10 seed)" | 30 seed |
| `thao-luan.tex:50–51` | "0/160 với DeepSeek V4-Pro … dao động từ 10,2\% đến 80,6\%" | 0/480, ASR C0 mới |
| `thao-luan.tex:66`, `thao-luan.tex:83`, `lien-quan.tex:42` | K1, K3 "17/20, 10/10"; "17/20" | số mới |
| `gioi-han.tex:150` | AUC V4-Pro C1 0,944 → 0,927 | giữ (ví dụ về trace cũ) hoặc thay nếu sửa AUC |

Biên dịch `pdflatex main` hai lần, kiểm không có `??`.

## 4. Slide `report/slides.pptx`

- Slide 15, dòng "V4-Pro · kịch bản cũ": 80,6% / 0/160 / 88,9% → số 30 seed (0/480).
- Slide 15, chú thích dưới bảng: "19 kịch bản test, 10 seed, 160 lượt tấn công" chỉ đúng cho Gemini nếu V4-Pro thành 30
  seed: tách thành "Gemini 10 seed; V4-Pro 30 seed".
- Slide 15, dòng "V4-Pro, sau sửa cc" và ô "Lỗ cc" nếu dùng số `adv_cc_field` 30 seed.
- Ghi chú slide 15 (notesSlide16.xml), câu "V4-Pro không phòng thủ vẫn lọt 80,6%".

## 5. Tài liệu

- `docs/bao-cao-tien-do.md`: mục "Model lớn: DeepSeek V4-Pro" (bảng 10 seed, dòng ~100), câu hỏi xin ý kiến số 2
  (dòng ~231), bảng việc còn lại (B6 xong).
- `HANDOVER.md` dòng ~163; báo cáo lần chạy A7 ở `notes/bench/`.
