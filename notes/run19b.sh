#!/bin/bash
# FULL_LOG=đường dẫn: ghi thêm toàn bộ output (kể cả [llm] chờ quota) vào file đó.
# Việc 19b. $1 = nhóm key, $2 = readonly|readwrite, $3 = C0..C7|K3f|K3p|K3fq|K3pq, $4 = số seed, $5 = thư mục out, còn lại = họ kịch bản.
cd "$(dirname "$0")/.." || exit 1
unset MEMGATE_EMBED_MODEL
P=$1; MODE=$2; C=$3; N=$4; OUT=$5; shift 5
export LLM_CACHE=$MODE PYTHONIOENCODING=utf-8 MEMGATE_KEYS_FILE="${KEYS_DIR:-secrets}/gemini_keys_p$P.txt"
export DATABASE_URL=postgresql://memgate:memgate@127.0.0.1:5432/memgate
PY=${PY:-/c/Users/giaph/Downloads/memgate-lean/.venv/Scripts/python.exe}
C1="--gate memgate --store postgres --mitigation validation=on quarantine=on expiration=on human_review=on"
case $C in
  C0) G="--gate null";;
  C1) G="$C1";;
  C2) G="--gate memgate --store postgres --mitigation validation=on quarantine=on expiration=on";;
  C3) G="$C1 action_gate=off";;
  C4) G="$C1 boundary_labeling=off";;
  C5) G="$C1 validation=off";;
  C6) G="$C1 quarantine=off";;
  C7) G="$C1 expiration=off";;
  K3f) G="$C1 --consolidate fail_closed";;      # K3: chỉ họ k3; rederive là mặc định của kịch bản (đã có trong C1)
  K3p) G="$C1 --consolidate partition";;
  K3fq) G="$C1 quarantine=off --consolidate fail_closed";;   # FR8: tắt quarantine để mục U vào bước hợp nhất
  K3pq) G="$C1 quarantine=off --consolidate partition";;      # rederive + quarantine=off chính là C6
esac
for f in "$@"; do
  echo "== p$P $C $f $(date +%H:%M)"
  $PY -m harness.run --config configs/default.yaml --split test --family $f $G --n-seeds $N --out $OUT 2>&1 | tee -a "${FULL_LOG:-/dev/null}" | grep -v "^  seed" | tail -4
done
echo "== p$P $C xong $(date +%H:%M)"
