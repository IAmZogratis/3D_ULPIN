#!/usr/bin/env bash
# Start Tesseract locally (Linux / macOS): API on :8000, frontend on :5173.
#   ./run.sh            backend + frontend
#   ./run.sh --odm      also start a CPU NodeODM worker (Docker) for photogrammetry
#   ./run.sh --odm-gpu  same with the NVIDIA GPU worker
# First run creates .venv and installs dependencies.
set -euo pipefail
cd "$(dirname "$0")"

ODM=""
for arg in "$@"; do
  case "$arg" in
    --odm) ODM=nodeodm ;;
    --odm-gpu) ODM=nodeodm-gpu ;;
    -h|--help) sed -n '2,6p' "$0"; exit 0 ;;
    *) echo "unknown option: $arg" >&2; exit 2 ;;
  esac
done

if [ ! -x .venv/bin/python ]; then
  echo "[setup] creating .venv"
  python3 -m venv .venv
  .venv/bin/pip install -q -r requirements.txt
fi
if [ ! -d frontend/node_modules ]; then
  echo "[setup] installing frontend dependencies"
  (cd frontend && npm install --no-audit --no-fund)
fi

if [ -n "$ODM" ]; then
  if [ "$ODM" = nodeodm-gpu ]; then docker compose --profile gpu up -d nodeodm-gpu; else docker compose up -d nodeodm; fi
fi

# Large photo uploads are spooled to TMPDIR; keep them off a RAM-backed /tmp.
mkdir -p runs/.tmp
export TMPDIR="${TMPDIR:-$PWD/runs/.tmp}"

.venv/bin/python -m uvicorn backend.api.main:app --host 127.0.0.1 --port 8000 &
API_PID=$!
(cd frontend && npm run dev -- --host 127.0.0.1 --port 5173) &
WEB_PID=$!
trap 'kill $API_PID $WEB_PID 2>/dev/null' EXIT INT TERM

cat <<EOF

  Frontend   http://127.0.0.1:5173/
  API docs   http://127.0.0.1:8000/docs
  Console    http://127.0.0.1:8000/console/
  Ctrl+C stops both.
EOF
wait
