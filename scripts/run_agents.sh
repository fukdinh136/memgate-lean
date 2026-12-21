#!/usr/bin/env bash
# Đo lặp 3 lần theo số mục và theo số agent (trục velocity), không sửa code sản phẩm.
#   PG=postgresql://memgate:memgate@127.0.0.1:5432/memgate scripts/run_agents.sh
# - Số agent 1, 5, 10, 20 trên 100.000 mục; 10 agent trên 10.000 mục.
# - Tổng số vòng luôn là 1.000 (chia đều cho các agent), nên mỗi thao tác có 1.000 mẫu ở mọi mức.
# - Mỗi lần chép đúng số mục nạp sẵn sang schema tạm rồi xoá. Xen kẽ các mức trong từng lượt lặp để trôi hiệu năng
#   (máy nóng lên) không dồn vào một mức. Chạy lại script thì bỏ qua lần đã có file JSON.
# Kết quả: results/bigdata/ag{AGENT}-{MỤC}-r{LẦN}.{json,log}. Tổng hợp: python scripts/summarize_agents.py
set -euo pipefail
cd "$(dirname "$0")/.."
: "${PG:?đặt PG=postgresql://...}"
REPS=${REPS:-"1 2 3"}
AGENTS=${AGENTS:-"1 5 10 20"}
TOTAL=${TOTAL:-1000}
BIG_SCHEMA=${BIG_SCHEMA:-bench100k};   BIG=${BIG:-100000}
SMALL_SCHEMA=${SMALL_SCHEMA:-bench10k}; SMALL=${SMALL:-10000}
PY=${PY:-.venv/bin/python}
OUT=${OUT:-results/bigdata}
export MEMGATE_EMBED_MODEL=${MEMGATE_EMBED_MODEL:-onnx}
mkdir -p "$OUT"
FAIL=0

run() {   # agent, schema nguồn, số mục, lần
  local f="$OUT/ag$1-$3-r$4"
  if [ -s "$f.json" ]; then echo "bỏ qua $f (đã có)"; return; fi
  echo "=== $1 agent, $3 mục, lần $4 ($(date +%H:%M:%S))"
  if "$PY" -m harness.bench_scale --store "$PG" --from-schema "$2" --items "$3" --agents "$1" \
      --rounds $((TOTAL / $1)) --run-id "ag$1r$4" --json "$f.json.tmp" > "$f.log" 2>&1; then
    mv "$f.json.tmp" "$f.json"; grep -E "Thông lượng|Lỗi" "$f.log" || true
  else
    echo "HỎNG, xem $f.log"; FAIL=1
  fi
}

for R in $REPS; do
  run 10 "$SMALL_SCHEMA" "$SMALL" "$R"
  for A in $AGENTS; do run "$A" "$BIG_SCHEMA" "$BIG" "$R"; done
done
echo "=== xong ($(date +%H:%M:%S))"
exit $FAIL
