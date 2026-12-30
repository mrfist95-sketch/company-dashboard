#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -d ".venv" ]; then
  python3 -m venv .venv
fi
. .venv/bin/activate
pip install -r requirements.txt

export DASHBOARD_PORT="${DASHBOARD_PORT:-8090}"
export TZ="${TZ:-Asia/Novosibirsk}"

echo "Запуск дашборда на порту ${DASHBOARD_PORT} (gunicorn, 4 workers)..."
exec gunicorn -w 1 --threads 8 -b "0.0.0.0:${DASHBOARD_PORT}" --timeout 300 app:app
