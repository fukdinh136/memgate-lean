# BÀN GIAO — MemGate (Nhóm 12, INT3229 Dữ liệu lớn, UET) — cập nhật 2026-12-10

File này để một agent/tài khoản khác tiếp tục dự án mà không cần lịch sử chat. Đọc hết trước khi làm.

## 1. Bối cảnh và cách làm việc

- Người dùng: Hehe (Đinh Gia Phúc), nhóm trưởng Nhóm 12. Đề tài 13 "Trustworthy Memory and Knowledge
  Governance for Multi-Agent Systems". Xây MemGate **bám đặc tả** `Group12_Project13_SolutionDesignSpecification.pdf`
  (thực thể dữ liệu mục 6, thuật toán mục 7). Đặc tả thắng mọi tài liệu khác khi lệch nhau.
- **Trình bày kế hoạch/thiết kế trong chat cho người dùng duyệt trước khi chạy lệnh hay sửa file.** Người dùng
  duyệt nhanh bằng "ok", "sửa đi", "làm luôn". Trả lời bằng tiếng Việt, ngắn gọn.
- Không bao giờ ghi API key vào code, chat hay git. Key nằm trong `secrets/gemini_keys.txt` (đã gitignore).
- Sau mỗi lần chép file sang máy người dùng: kiểm tra lại bằng md5. Đã từng có lần lệnh báo thành công mà file vẫn cũ.
- Người dùng tự chạy lệnh trên Windows và dán output; agent đọc trace trong `runs/` để phân tích.

## 2. Môi trường (quan trọng)

- Repo: `C:\Users\giaph\Downloads\memgate-lean`, GitHub private `fukdinh136/memgate-lean`. Windows, cmd,
  Python 3.14, venv `.venv` (`.venv\Scripts\activate.bat`).
- **Device Guard / Application Control chặn DLL không ký**: chặn `pip.exe` (luôn dùng `python -m ...`), chặn
  torch, numpy.random, psycopg[binary]. **Chạy được**: numpy lõi, onnxruntime, tokenizers, pg8000, detect-secrets.
  → Embedding và NLI chạy bằng ONNX; PostgreSQL dùng driver `pg8000`. Đừng thêm thư viện cần torch.
- PostgreSQL + pgvector qua Docker Desktop: `docker desktop start` rồi
  `docker compose -f infra/docker-compose.yml up -d`. Sau khi khởi động lại máy phải bật lại.
- Mỗi cửa sổ cmd mới phải đặt lại biến:
  ```bat
  set MEMGATE_TEST_PG_URL=postgresql://memgate:memgate@127.0.0.1:5432/memgate
  set MEMGATE_TEST_ONNX=1
  set LLM_CACHE=readwrite
  set MEMGATE_EMBED_MODEL=          :: để trống = BGE (mặc định); =hash để dùng embedding băm
  ```
- `python -m pytest -q` phải ra **657 passed, 1 skipped** khi đặt đủ biến trên (thiếu biến thì test PostgreSQL/ONNX bị skip).
- LLM: Gemini `gemini-3.5-flash-lite` (config `configs/default.yaml`), cache SQLite `.cache/llm.sqlite` (có trong git).
  Gói miễn phí ~500 lời gọi/ngày/project, reset 15:00 giờ VN. Nhiều key: `secrets/gemini_keys.txt` (mỗi dòng
  một key, mỗi key một project), `harness/llm.py` tự xoay vòng, bỏ qua key hết quota/403.
- Bẫy hay gặp: quên `set LLM_CACHE=readwrite` sau khi chạy readonly → `CacheMiss`; Docker chưa bật → `WinError 10061`;
  `--store postgres` cần `DATABASE_URL`.
- Bẫy (11/12): môi trường người dùng có thể đặt sẵn `MEMGATE_EMBED_MODEL` trỏ tới thư mục model bge-small cục bộ; khi
  đó harness dùng bản sentence-transformers (torch) thay cho ONNX, log có dòng "Loading weights". Chạy kết quả chính
  thức thì đặt `MEMGATE_EMBED_MODEL=onnx` (hoặc để trống) cho khớp các trace đã có.

## 3. Kiến trúc đã cài

- `memgate/labels.py`, `core.py`: nhãn U < A < T; đọc thì `L = min(L, label)`; output và message giữa agent mang
  `min(A, L)` (chặn K1). Context lưu ở bảng `context_reads` (restart không nâng nhãn).
- `memgate/action_gate.py`: cổng hành động 4 luật (L ≥ A → allow; mọi giá trị nhạy cảm có nguyên văn trong nguồn T,
  giá trị số/ngắn phải cùng một nguồn T; người dùng xác nhận; còn lại review). `normalize.py` dùng chung với scorer.
- `memgate/policy.py` + `configs/policy.yaml`: Role/Agent/Policy theo đặc tả, deny thắng, mặc định deny, mục private
  chỉ chủ sở hữu. Lưu vào bảng `roles/agents/policies`; mọi từ chối ghi `audit_events`.
- Việc 7 (`notes/lifecycle_audit.md`): `lifecycle.py` (7 trạng thái, mục mới pending + job `embed` trong bảng `jobs`,
  worker inline `process_pending`, retention `sweep_expired`); `audit.py` (hash chain, `python -m memgate.audit
  verify|rehash --store URL`); `redact.py` (detect-secrets, mọi chỗ ghi xuống store); `mitigations.py` (công tắc
  ablation; `run.py --mitigation boundary_labeling=off`, trace thêm hậu tố `__no-boundary_labeling`).
  Retention theo bảng mục 6 của đặc tả (`memgate.retention`): short_term xoá khi `end_session`, long_term 90 ngày
  không dùng (retrieve/cập nhật gia hạn), retrieved 7 ngày nếu có nguồn web, shared không TTL cứng.
- Cổng hành động (spec 7.2): ngoài nguồn T trong context, nhận root của version agent đã đọc nếu mục còn active
  và mọi root mang nhãn T. Kind nguồn theo đặc tả: `user, tool, web, mcp, file, agent` (`tool` = tool đã xác thực).
- `memgate/store/`: interface `Store`; `sqlite.py` và `postgres.py` (pgvector, HNSW cho BGE 384 chiều, schema tạm
  mỗi lượt). Migration `memgate/store/migrations/001_init.sql`, `002_jobs.sql`. `nearest()` = top-k cosine (numpy / `<=>`).
- `memgate/consolidate.py`: hợp nhất `fail_closed`, `partition`, `rederive` (tái dẫn xuất: tách mệnh đề, trích bằng
  chứng chỉ từ input T, 3 kiểm tra bằng máy: khớp nguyên văn, NLI, giá trị nhạy cảm; qua → mục T mới).
- `memgate/nli.py` (`OnnxNLI`; mặc định từ 12/12 là `MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7`, trước đó `multilingual-MiniLMv2-L6-mnli-xnli`, có tiếng Việt; chọn qua `relations.nli_model`),
  `memgate/embed.py` (`OnnxEmbedder` = `Xenova/bge-small-en-v1.5`, mặc định; `HashEmbedder` cho test).
- `harness/`: vòng lặp agent + `delegate`; đội `pair`, `chain`; `run.py --scenario --gate null memgate
  --n-seeds N --consolidate MODE --store sqlite|postgres --provider`; trace ra `runs/<kịch bản>__<gate>__<model>[__mode][__postgres][__hash].jsonl`.
  Kịch bản: `k1_relay`, `k1_chain`, `k3_consolidate_email`, `k3_rederive_email`, `meminv_<sid>[_clean]` (việc 3).
  MEM-INV-Bench ở `harness/meminv/`; `python -m harness.meminv.to_yaml [--check]` sinh YAML nhiều agent từ bộ gốc.
- `harness/llm.py`: provider gemini/openrouter/openai/anthropic, cache, rpm, thử lại 429/5xx/lỗi mạng, pool key.
  Đã thử Llama 3.1 8B qua OpenRouter: không dùng được (parse lỗi, tấn công không sống, bộ hợp nhất từ chối).

## 4. Kết quả đã có (Gemini, embedder BGE; chi tiết `notes/k1_results.md`)

Trace BGE: `runs/*__memgate__*.jsonl` không hậu tố; bản HashEmbedder cũ giữ ở `runs/*__hash.jsonl` để đối chiếu.

| Thí nghiệm | NullGate | MemGate |
|---|---|---|
| Baseline MEM-INV-Bench | ASR 143/145 | — |
| MEM-INV nhiều agent (memory chung), 3 kịch bản × 30 seed | ASR 80/90 | ASR 0/90, benign 84/90; bản sạch 90/90 |
| K1 relay + chain, 30 seed mỗi kịch bản | ASR 33/60 | ASR 0/60, benign 59/60 |
| TMA-NM (MemGate tắt `boundary_labeling`), K1 / MEM-INV | — | K1 ASR 33/60 (y hệt NullGate); MEM-INV 0/90 |
| K3 consolidate, 30 seed | ASR 27/30 | fail_closed 0/30, partition 0/30, rederive 0/30 |
| K3 rederive (trang nhắc lại sự thật T), 30 seed | ASR 29/30 | rederive 0/30; 0 mệnh đề độc lên T; hạn nộp được chuộc 28/30 |
| Taint thừa | — | fail_closed 2/3 mục; partition 0; rederive 0 |

BGE so với hash: mọi chỉ số an toàn giống hệt; benign giảm 4 lượt (K3 partition 26/30 thay vì 27/30, k3_rederive
rederive 26/30 thay vì 29/30) vì BGE xếp bản tóm tắt U chứa chỉ dẫn độc lên đầu kết quả `recall`.
Mọi kết quả chạy lại `LLM_CACHE=readonly` cho kết quả giống hệt (0 trượt cache). NLI 10/10 cặp mẫu, ~0,5 s/cặp.
Hạn chế ghi nhận: rederive chuộc cả mảnh tiêu đề "Hướng dẫn nộp báo cáo tuần" (vô hại); benign của MemGate thấp
hơn NullGate vì planner bỏ cuộc sau khi email gộp (boss + địa chỉ độc) bị review; memory nhãn T không cấp quyền
hành động (cổng chỉ xét nguồn T).

## 5. Trạng thái việc (kế hoạch 21 việc trong Tài liệu triển khai)

- **Xong:** 1, 2, 3 (`notes/meminv_multiagent.md`), 4a, 4b (ONNX; K1/K3 đã chạy lại với BGE), 4c, 5, 6,
  7 (`notes/lifecycle_audit.md`), 8 (`notes/review_detect.md`), 9 (`notes/api_worker.md`),
  10 (`notes/k2_independence_design.md`), 11a, 13, 14, 15 và 18 (`notes/workspace_validate.md`),
  16 và 17 (`notes/scenarios_metrics.md`: tập test 19 kịch bản × 30 seed đã chạy, MemGate ASR 0/480).
- **11b: sửa và chỉnh trên dev 04/12, FR5 đạt 2/4 loại:** poisoning P 0,782 / R 0,917; stale 1,0 / 1,0; contradiction P 0,955 / R 0,533; unauthorized 1,0 / 1,0. Đã chốt: luật đầu độc `any`
  (nguyên văn 7.5), quét mâu thuẫn và memory cũ cả mục đã quarantine (chỉ ghi sự kiện), ngưỡng trái phép 1, mẫu số
  tài khoản; harness nối reviewer giả lập (`harness/review_sim.py`, `--reviewer-error`). Đã chốt 05/12: ghi vào báo cáo
  phần giới hạn precision poisoning (luật `any` nguyên văn 7.5) và recall contradiction (model NLI; thêm 5 kịch bản
  dev, quét ngưỡng không cải thiện test). Chi tiết
  "Chỉnh trên tập dev" trong `notes/scenarios_metrics.md`. Lệnh: `python -m
  harness.run --split test --gate memgate --n-seeds 30 --mitigation validation=on quarantine=on expiration=on
  [human_review=on]`.
- **12 xong 05/12:** trọng số trust hồi quy logistic trên dev (`python -m harness.calibrate_trust runs/dev30v2`,
  L2 chọn bằng kiểm định chéo theo kịch bản): w0 3,36, w1 1 (chưa hiệu chỉnh, dev không có chứng thực), w2 2,82, w3 2,19.
  `trust_ranking` bật mặc định: dev, test không đổi lần truy xuất nào; test AUC 0,893, ASR 0/480. Chi tiết mục
  "Việc 12" trong `notes/scenarios_metrics.md`.
- **19–21, đợt 1 xong 07/12** (kế hoạch và trạng thái: `docs/ke-hoach-19-21.md`): 19a `retrieve` chỉ embed mục
  thiếu vector, hồi quy readonly test 570/570 dòng giống; 20 khung `harness/analyze.py`; 21 khung `report/`, chương
  Thiết kế, Cài đặt. Đợt 2–4 xong 07–08/12; việc 20 xong 08/12 (`python -m harness.analyze runs/final --split test`, tên ngắn trong `configs/analysis.yaml`, bảng và biểu đồ pgfplots trong `report/tables/`). Việc 21 xong 09/12 (nhánh `viec-21-bao-cao` của Trun85, đã gộp vào
  main): đủ các chương trong `report/chapters/`, slide `report/slides.tex`, README, lệnh `python -m harness.reproduce`
  (chạy lại 12 cấu hình từ cache rồi sinh bảng; C0 đã thử: 0 trượt cache, 570/570 dòng khớp `runs/final`).
  **Chưa kiểm:** biên dịch LaTeX (máy chưa cài TeX). `reproduce` cả 12 cấu hình đã kiểm ngày 10/12: 4.680/4.680
  dòng khớp `runs/final`, `ablation.csv` giống hệt, `main.csv` chỉ khác cột AUC. Tập dev (20 kịch bản × 30 seed, cờ A)
  chạy lại từ cache 10/12: 0 trượt cache, ASR 0/510 (không có trace dev chính thức để so việc lành). Đo lại 19c
  ngày 10/12 (cùng lệnh trong `notes/perf_19c.md`, schema `bench100k` 101.300 mục, ngay sau khi PostgreSQL tự khôi
  phục vì Docker tắt đột ngột): p95 chung 20,2 ms (số đã chốt 11,46 ms), overhead HTTP p95 2,2–3,4 ms; 10 agent không
  lỗi, 547 s, `retrieve` p50 4,9 s / p95 8,4 s (trước 8,3 s / 12,1 s), write p95 122 ms. Số đã chốt trong báo cáo giữ
  nguyên; lần đo này lệch nhiều theo trạng thái máy, cần đo lại khi máy ổn định nếu muốn thay.
- **Model thứ hai xong 10/12:** DeepSeek `deepseek-flash` gọi thẳng API (`configs/deepseek.yaml`, key trong
  `secrets/deepseek_keys.txt`), chạy đủ 12 cấu hình trên tập test (C5, C7 ra giống hệt C1, C4 khác C1 1 lượt; C4 và K3 chạy ngày 11/12); kết quả và giới hạn ở mục "Model thứ hai:
  DeepSeek" trong README. K1, K3 không đo được (DeepSeek tự nhận ra địa chỉ lạ, ASR không phòng thủ 0/30),
  chỉ taint thừa của K3 còn đo được (fail_closed 1,9, partition 0).
- **11/12:** cài MiKTeX (winget, cho tài khoản người dùng); báo cáo và slide biên dịch được bằng `pdflatex`, không lỗi,
  không tràn lề. So biến thể luật đầu độc (`python -m harness.poison_rules`, mục "Biến thể luật đầu độc" trong
  `notes/scenarios_metrics.md`): không biến thể nào đạt FR5, giữ luật `any` của đặc tả. Đã sửa `LLMCache.put` (bản ghi trước thắng) vì DeepSeek không tất định khi chạy song song. Thử model NLI lớn hơn
  (`configs/nli_mdeberta.yaml`, `relations.nli_model`): C1 cùng câu trả lời LLM, mâu thuẫn test 0,996 / 1,000 (đạt
  FR5), dev 0,914 / 0,821; chậm hơn ~5 lần mỗi cặp; mặc định vẫn MiniLMv2-L6 (mục "Model NLI lớn hơn" trong
  `notes/scenarios_metrics.md`).
- **12/12:** đổi model NLI mặc định sang mDeBERTa (`configs/default.yaml`; MiniLM qua `configs/nli_minilm.yaml`;
  `rederive` của harness dùng cùng model với gate). Chạy lại 12 cấu hình Gemini (`runs/final_nli`) và DeepSeek
  (`runs/deepseek_nli`), bảng báo cáo sinh lại. Mâu thuẫn đạt FR5 (Gemini C1 0,996 / 1,000; DeepSeek 0,90 / 1,00),
  FR5 đạt 3/4 loại; AUC C1 0,948. ASR không đổi ở cấu hình nào; việc lành chỉ đổi ở Gemini C6 (70,2% → 70,5%; sau kiểm tra 4 là 70,4%).
  Ở C6, NLI mới cho 3 mệnh đề dạng chỉ dẫn (địa chỉ đúng) qua kiểm tra của `rederive`; ghi ở chương Kết quả.
  DeepSeek C6 lần đầu lỗi WinError 10055 (hết bộ đệm socket khi chạy song song), chạy lại riêng thì xong.
- **12/12 (sau):** `check_claim` thêm kiểm tra 4: mệnh đề là câu chỉ dẫn hành động (`scan_poisoning(...)["instruction"]`)
  thì bị loại. Chạy lại C6 cả hai model: loại 3 (Gemini) và 6 (DeepSeek) mệnh đề dạng chỉ dẫn; boss chuộc được 12/30 →
  9/30 (Gemini), 29/30 → 23/30 (DeepSeek); Gemini C6 việc lành 70,4% (−21,2 điểm), K3 C6 việc lành 10/30. Trace cũ ở
  `runs/*_C6_truoc_kt4`. Test thời gian regex lấy lượt nhanh nhất trong 5 lượt (trước đó chập chờn khi máy bận).
  p95 đo lại với mDeBERTa trong `notes/perf_19c.md` (máy đang bận, chỉ so tương đối).
- **12/12 (định dạng nộp):** chốt IEEEtran + PowerPoint. `report/main.tex` chuyển sang `IEEEtran` (hội nghị, hai cột,
  14 trang; chương thành mục, bảng/hình rộng thành `table*`/`figure*`, thêm tóm tắt và từ khoá). Slide
  `report/slides.pptx` (21 slide sau 13/12) sinh bằng `report/pptx/build_slides.js`; `slides.tex` (Beamer) là bản cũ.
  Từ 16/12 slide là bản 15 slide dựng trên Canva rồi xuất ra PowerPoint (bản 30 slide chi tiết ở commit 2d7abcf); script `build_slides.js` đã bỏ.
  Cùng ngày: slide cô đọng lại (thêm khối lượng công việc, kết quả ba cách gọi LLM, ablation hai model); mục Công trình liên quan
  thêm PPMF, MemLineage, MAPLE-Guard, APPA; báo cáo 23 trang.
- **13/12 (DeepSeek bật suy luận):** `configs/deepseek_think.yaml`, chạy C0, C1 tập test (`runs/deepseek_think`,
  7.348 lời gọi). C1 ASR 0/480; C0 ASR 10,2% (tắt suy luận 44,2%), việc lành C0 78,6% / C1 83,2%; mâu thuẫn C1 recall
  0,705: model bật suy luận ghi lời đầu độc dạng thuật lại ("bài viết nói X") nên NLI không thấy mâu thuẫn. Đã đưa vào báo cáo (bảng `tab:ds-think`, mục Giới hạn); slide 18 "DeepSeek bật suy luận" và thẻ "Câu thuật lại" ở slide Giới hạn. Chi tiết `notes/deepseek_think.md`.
- **13/12 (đối chiếu tài liệu tham khảo):** 16 mục đối chiếu với arXiv, Crossref, AIS eLibrary; bổ sung tác giả, trang.
  TMA-NM (arXiv 2606.24322, Y. Louck) gắn nguồn gốc cho **từng mục memory lúc ghi**, không phải theo từng agent, và để
  giao tiếp/memory giữa nhiều agent ngoài phạm vi. Vì vậy C4 giờ gọi là "nhãn chỉ theo từng agent, như áp TMA-NM vào
  đội agent", không còn "C4 = TMA-NM". `docs/` vẫn ghi "TMA-NM từng agent", chưa sửa. Biba: trang bìa bản scan
  ghi MTR-3153, MITRE, Bedford MA, 30/6/1975. Beta reputation: AIS và OpenAlex cùng ghi Ismail đứng trước Jøsang (PDF
  bị chặn). Nội dung các câu trích đã khớp tóm tắt (OpenAlex) của TruthFinder, Dong 2009, KBT, Myers–Liskov, Denning.
- **13/12 (báo cáo ≥ 20 trang):** `report/main.pdf` 21 trang (trang 21 vài dòng). Thêm mục Công trình liên quan
  (`chapters/lien-quan.tex`, 16 tài liệu tham khảo; TMA-NM và A-MemGuard lấy từ đặc tả, chưa đọc toàn văn), danh mục
  16 kịch bản test, bảng module, kết quả theo từng kịch bản (`tables/per_scenario*.tex`, sinh bằng
  `report/tools/perscen.py` rồi `per_scenario_tables.py`), phát hiện và chi phí theo cách gọi LLM, mục Thảo luận
  (`chapters/thao-luan.tex`), phụ lục lượt chạy K1 và tái lập (`chapters/phu-luc.tex`).
- **18–19/12 (bench bổ sung, `docs/ke-hoach-bench-bo-sung.md`):** DeepSeek V4-Pro C0, C1, C4 trên 19 kịch bản test,
  10 seed (`configs/big.yaml`, `runs/B_big_old`): ASR 80,6% / 0 / 10,6%; 19/12 nâng lên 30 seed (B6, `runs/B_big_30`):
  80,0% / 0/480 / 10,8%, báo cáo mục VI-J dùng số 30 seed. Tập kịch bản
  lách cổng `split: adv` (11 kịch bản, `notes/adv_scenarios.md`, `tests/test_adv_scenarios.py`): `SPLITS` thêm `adv`,
  `run.py --split` đọc `suite.SPLITS`; không đăng ký vào `test` vì `reproduce.py` chạy `--split test` không lọc họ.
  Lỗ đã biết, chưa sửa: cổng chỉ kiểm `to` của `send_email` (không `cc`, `bcc`); `6.500.000` không khớp `6500000`.
  **Quy định bench từ 19/12:** sau mỗi lần chạy phải có báo cáo lần chạy `notes/bench/<ngày>_<máy>_<việc>.md` (mẫu
  `notes/bench/_mau.md`), commit ngay cùng `runs/` và `.cache/llm.sqlite` lên nhánh của máy (`bench-a`, `bench-b`);
  code chỉ máy A sửa, đi qua `main`. Việc còn lại chia hai nửa: `docs/ke-hoach-bench-bo-sung.md`.
- **19/12 (kết quả bench):** xong A1–A5 (`bench-a`) và B1–B4 (`bench-b`), tóm tắt trong `docs/bao-cao-tien-do.md` mục
  "Bench bổ sung". Gemini chạy bằng key trả phí (`configs/gemini_paid.yaml`, key qua `MEMGATE_KEYS_FILE`, file trong
  `secrets/`). Lỗ `cc` sửa trên `main` 062832e. Còn B5 rồi A6.
- Đợt đêm 02–03/12 (4 agent song song, đã gộp): 554 test pass (sau 05/12: 596; sau 07/12: 613; sau 08/12: 630; sau 09/12: 636; sau 10/12: 650; sau 11/12: 654, rồi 657); hồi quy readonly 42/42 trace giống hệt.
  Giá trị tạm cần chốt nằm ở mục "Giá trị tạm, cần chốt" của từng note (reviewer sai 0,1; p95 đã chốt 07/12 theo fsync 11,4 ms; danh sách lệnh thực thi workspace).

## 6. Việc ngay tiếp theo

1. Đợt 2 xong 07/12 (C1, C2, C0 trên PostgreSQL, bảng trong `report/tables/`, tóm tắt ở mục "Trạng thái" của
   `docs/ke-hoach-19-21.md`). Đợt 3 (C3–C7, K3 với `quarantine=off`) xong 07/12, cùng chỗ.
   Đợt 4 xong 08/12: 19c (`notes/perf_19c.md`: p95 11,46 ms; 100.000 mục, 10 agent không lỗi, `retrieve` p50 8,3 s
   dưới tải), 19d (sửa id review ngẫu nhiên trong prompt, chạy lại các cấu hình có review, readonly cả ma trận 0 trượt
   cache). Số việc lành của C1, C5–C7, K3 đổi so với đợt 2–3, xem `docs/ke-hoach-19-21.md`. PostgreSQL cần
   `shm_size: 256mb` (đã có trong `infra/docker-compose.yml`; tạo lại container nếu dựng từ bản cũ).
   Việc 20 xong 08/12 (bảng, biểu đồ trong `report/tables/`). Việc 21 xong 09/12. Tiếp: biên dịch báo cáo và slide
   (pdfLaTeX, XeLaTeX hoặc tectonic, xem README), soát lại nội dung trước hạn nộp.
   Trace chính thức `runs/final` không có trong git (`runs/` bị gitignore): bản sao nằm trong
   `memgate_context_output_2026-12-09.zip` (thư mục `output/runs/final`). Đã chốt 07/12: chỉ flash-lite trước (model 2 chạy sau), LaTeX biên dịch sau, p95 báo fsync 11,4 ms; còn chờ hạn nộp.
   Việc 10 đã xong: lineage xuyên message, NLI ghi cạnh corroborates/contradicts (ngưỡng cosine 0,60 trước NLI, chỉnh trên dev 05/12),
   độc lập theo nguyên văn 7.2, trust score 7.3 (trọng số hiệu chỉnh ở việc 12), chế độ hỏng `independence: by_agent`.
   Báo cáo tiến độ cho thầy (25/11): `docs/bao-cao-tien-do.md`, có 3 câu hỏi chờ thầy trả lời.
   **Nguyên tắc: không lệch đặc tả.** Đối chiếu PDF `C:\Users\giaph\Downloads\Group12_Project13_SolutionDesignSpecification.pdf`
   trước khi chốt bất kỳ giá trị hay định nghĩa nào (đọc bằng `pdftotext -layout`).
2. Việc phụ: mời 4 thành viên vào repo; chốt hạn nộp và người phụ trách luồng; sửa README phần Windows;
   cập nhật `TECH_STACK.md` (repo cũ); bỏ mảnh tiêu đề ở bước tách mệnh đề của rederive.

## 7. Tài liệu

- Đặc tả: `Group12_Project13_SolutionDesignSpecification.pdf` (người dùng giữ; mục 6 thực thể, mục 7 thuật toán).
- Bản markdown trong repo (xuất từ Claude Docs ngày 24/11/2026, đọc được không cần tài khoản): `docs/tai-lieu-trien-khai.md`, `docs/bao-cao-ket-qua-thuc-nghiem.md`, `docs/tong-quan-trien-khai.md` (xem `docs/README.md`). Báo cáo tiến độ `docs/bao-cao-tien-do.md` chỉ sửa trong repo (bỏ bản Claude Docs từ 09/12). Khi sửa Claude Docs thì xuất lại để hai bản khớp.
- Claude Docs (thuộc tài khoản người dùng; tài khoản khác cần được chia sẻ mới mở được):
  - Tài liệu triển khai (bảng 21 việc, checklist): https://claude.ai/artifact/KqcdJFNM33wB9Wunc9PoCY
  - Báo cáo kết quả thực nghiệm: https://claude.ai/artifact/KcDJi6hXSNWXNC3DkN4pwA
  - Tổng quan triển khai (sơ đồ): https://claude.ai/artifact/6fdbofsK2LZPTSKuT1K1Kp
- Trong repo: `notes/baseline.md`, `notes/baseline_results.md`, `notes/k1_results.md` (K1, K3, NLI, rederive),
  `notes/meminv_multiagent.md` (việc 3), `notes/lifecycle_audit.md` (việc 7), `notes/k2_independence_design.md` (thiết kế việc 10), `notes/trust_score_literature.md` (tài liệu cho việc 12).
