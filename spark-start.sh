#!/usr/bin/env bash
cd "$(dirname "$0")"
PORT=8000

if [ ! -x venv/bin/python ]; then
    echo "[BŁĄD] Brak venv — uruchom najpierw ./install.sh"
    read -r -p "Enter, aby zamknąć"
    exit 1
fi

( sleep 4; xdg-open "http://127.0.0.1:$PORT/" >/dev/null 2>&1 ) &

echo "=== Backend Spark Studio (uvicorn, port $PORT) — nie zamykaj tego okna w trakcie pracy ==="
exec venv/bin/python -m uvicorn src.api.main:app --host 127.0.0.1 --port "$PORT"