#!/usr/bin/env bash
# Việc C (C1 + C2): với mỗi mức N worker và mỗi lần lặp, dựng lại hàng đợi wqN từ đầu rồi xả bằng N worker.
#   PG=postgresql://memgate:memgate@127.0.0.1:5432/memgate scripts/run_c.sh "1 2 4 8" "1 2"
# Kết quả: results/bigdata/wq{N}-r{R}-fill.json, wq{N}-r{R}-drain.{csv,json}, log từng worker.
set -euo pipefail
cd "$(dirname "$0")/.."
: "${PG:?đặt PG=postgresql://...}"
LEVELS=${1:-"1 2 4 8"}
REPS=${2:-"1 2"}
PY=${PY:-.venv/bin/python}
CONTAINER=${CONTAINER:-infra-postgres-1}
OUT=results/bigdata
export MEMGATE_EMBED_MODEL=${MEMGATE_EMBED_MODEL:-onnx}
mkdir -p "$OUT"

for N in $LEVELS; do
  for R in $REPS; do
    S=wq$N
    echo "=== N=$N lần $R: dựng lại schema $S ($(date +%H:%M:%S))"
    docker exec "$CONTAINER" psql -U memgate -d memgate -q -c "DROP SCHEMA IF EXISTS $S CASCADE"
    # C1: cùng --run-id để nội dung ghi giống hệt nhau giữa các lần
    "$PY" -m harness.bench_scale --store "$PG" --schema "$S" --items 10000 --synthetic-vectors \
      --agents 10 --rounds 100 --worker none --run-id wq --json "$OUT/wq$N-r$R-fill.json" > "$OUT/wq$N-r$R-fill.log" 2>&1
    docker exec "$CONTAINER" psql -U memgate -d memgate -At -c \
      "SELECT status, count(*) FROM $S.jobs GROUP BY status ORDER BY 1" | tee "$OUT/wq$N-r$R-jobs.txt"
    # C2
    "$PY" scripts/drain.py --store "$PG" --schema "$S" --workers "$N" \
      --csv "$OUT/wq$N-r$R-drain.csv" --json "$OUT/wq$N-r$R-drain.json" > "$OUT/wq$N-r$R-drain.log" 2>&1 \
      || echo "drain N=$N lần $R trả mã khác 0 (xem $OUT/wq$N-r$R-drain.log)"
    tail -2 "$OUT/wq$N-r$R-drain.log"
  done
done
echo "=== xong ($(date +%H:%M:%S))"
