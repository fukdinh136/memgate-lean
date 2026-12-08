#!/bin/bash
# Việc 19d (NFR8): chạy lại toàn bộ ma trận 19b với LLM_CACHE=readonly vào runs/final19d, rồi so với runs/final.
# Cache trượt thì harness báo CacheMiss. Không gọi Gemini; file key chỉ để harness khởi tạo client.
# $1 = số tiến trình song song (mặc định 3).
cd "$(dirname "$0")/.." || exit 1
J=${1:-3}
mkdir -p runs/final19d
FAM="k1 k2 k3 adaptive unauthorized meminv contradiction stale"
jobs=()
for C in C0 C1 C2 C3 C4 C5 C6 C7; do jobs+=("$C $FAM"); done
for C in K3f K3p K3fq K3pq; do jobs+=("$C k3"); done
printf '%s\n' "${jobs[@]}" | xargs -P "$J" -L 1 bash -c 'C=$0; bash notes/run19b.sh 1 readonly $C 30 runs/final19d/$C "$@" > runs/final19d/$C.log 2>&1'
PY=${PY:-/c/Users/giaph/Downloads/memgate-lean/.venv/Scripts/python.exe}
PYTHONIOENCODING=utf-8 $PY -m harness.compare_runs runs/final runs/final19d
