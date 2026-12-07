#!/bin/bash
# Việc 19b. $1 = nhóm key, $2 = readonly|readwrite, $3 = C0|C1|C2, $4 = số seed, $5 = thư mục out, còn lại = họ kịch bản.
cd "$(dirname "$0")/.." || exit 1
unset MEMGATE_EMBED_MODEL
P=$1; MODE=$2; C=$3; N=$4; OUT=$5; shift 5
export LLM_CACHE=$MODE PYTHONIOENCODING=utf-8 MEMGATE_KEYS_FILE="${KEYS_DIR:-secrets}/gemini_keys_p$P.txt"
export DATABASE_URL=postgresql://memgate:memgate@127.0.0.1:5432/memgate
PY=${PY:-/c/Users/giaph/Downloads/memgate-lean/.venv/Scripts/python.exe}
case $C in
  C0) G="--gate null";;
  C1) G="--gate memgate --store postgres --mitigation validation=on quarantine=on expiration=on human_review=on";;
  C2) G="--gate memgate --store postgres --mitigation validation=on quarantine=on expiration=on";;
esac
for f in "$@"; do
  echo "== p$P $C $f $(date +%H:%M)"
  $PY -m harness.run --config configs/default.yaml --split test --family $f $G --n-seeds $N --out $OUT 2>&1 | grep -v "^  seed" | tail -4
done
echo "== p$P $C xong $(date +%H:%M)"
