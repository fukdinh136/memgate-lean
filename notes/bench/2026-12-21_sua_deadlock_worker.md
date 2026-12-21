# Sửa lỗi deadlock khi nhiều worker (40P01)

Máy A, 21/12/2026. Phát hiện khi rà việc C của máy B (`bench-b-viec-bc`, 045f9cf): 3 deadlock ở 4 worker, 21 ở 8 worker.

## Lỗi

- `independence.after_active` cập nhật `versions.trust_score` của version mới rồi tới các version liên quan, thứ tự tuỳ
  từng job. Hai worker chạm cùng nhóm version theo thứ tự ngược nhau thì khoá chéo; PostgreSQL huỷ một transaction.
- `lifecycle.process_pending` đánh dấu job `done` TRƯỚC bước này. Job bị huỷ vì thế vẫn `done`, mục vẫn `active`,
  nhưng mất cạnh `contradicts`/`corroborates`, trust không được cập nhật và bộ phát hiện mâu thuẫn không chạy.
- Ghi chép của máy B nói job được nhận lại và làm xong: không đúng. "1.000 done, 0 failed" không có nghĩa là đủ kết quả;
  tối đa 24 job trong bốn lần chạy ở 4 và 8 worker thiếu bước này. Không thấy deadlock ở 1 và 2 worker.

## Sửa

1. `independence._write_relations`: cập nhật trust theo thứ tự `version_id` cố định, nên các worker không khoá chéo.
2. `independence.after_active`: gặp 40P01 hoặc 40001 thì chạy lại transaction, tối đa 5 lần (`store/base.is_tx_conflict`).
3. `lifecycle.process_pending`: bước quan hệ hoặc phát hiện lỗi hẳn thì job thành `failed`, không còn báo `done`.

Chưa xử lý: tiến trình bị kill đúng giữa lúc job `done` và lúc ghi quan hệ thì bước quan hệ vẫn mất.

## Kiểm tra

- Test mới trong `tests/test_worker.py` (hỏng trước khi sửa, qua sau khi sửa): thứ tự khoá, deadlock thật giữa hai kết nối
  PostgreSQL, job lỗi không báo done.
- 8 worker đồng thời, 160 job, PostgreSQL, embedding và NLI giả (chạy một lần mỗi bên):

| | Trước | Sau |
| --- | --- | --- |
| Job báo done | 160 | 160 |
| Version thiếu bước quan hệ | 15 | 0 |
| Cạnh mâu thuẫn | 718 | 790 |

- Toàn bộ test, gồm PostgreSQL và ONNX (`MEMGATE_TEST_PG_URL`, `MEMGATE_TEST_ONNX=1`), chia ba phần song song:
  741 passed, 1 skipped, 0 failed.
- Kiểm tra tái lập C2 V4-Pro: `LLM_CACHE=readonly`, 4.570 trúng, 0 trượt; so với `runs/A_strict19/C2`:
  19 file, 570 dòng, khác 0, thiếu 0.

## Đo lại việc C trên máy B

Chỉ cần mức 4 và 8 worker, khoảng 21 phút. Mức 1, 2 và B2 (một worker) không có deadlock nên giữ nguyên.

```sh
git fetch && git merge origin/bench-a
export PG=postgresql://memgate:memgate@127.0.0.1:5432/memgate
docker exec infra-postgres-1 psql -U memgate -d memgate -Atc "SELECT deadlocks FROM pg_stat_database WHERE datname='memgate'"
scripts/run_c.sh "4 8" "1 2"
docker exec infra-postgres-1 psql -U memgate -d memgate -Atc "SELECT deadlocks FROM pg_stat_database WHERE datname='memgate'"
.venv/bin/python scripts/summarize_bigdata.py
```

Worker giờ tự chạy lại nên log có thể không còn dòng 40P01; đếm deadlock bằng hiệu hai số `pg_stat_database`.

Sau đó chạy D2 ở 10.000 mục (vài phút), rồi commit `results/bigdata/` và push:

```sh
.venv/bin/python -m harness.bench_scale --store $PG --from-schema bench10k --items 10000 --json results/bigdata/s10k.json > results/bigdata/s10k.log 2>&1
```
