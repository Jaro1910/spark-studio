#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

if ! command -v uv >/dev/null 2>&1; then
    echo "[BŁĄD] Brak uv. Zainstaluj:  curl -LsSf https://astral.sh/uv/install.sh | sh"
    echo "       potem zamknij i otwórz terminal ponownie."
    exit 1
fi

echo "=== 1/2  venv (API, XTTS, F0–F5, F7) ==="
[ -x venv/bin/python ] || uv venv --python 3.11 venv
uv pip install --python venv/bin/python \
    torch==2.5.1 torchvision==0.20.1 torchaudio==2.5.1 \
    --index-url https://download.pytorch.org/whl/cu121
uv pip install --python venv/bin/python -r requirements.txt \
    "numpy==1.26.4" "opencv-python==4.10.0.84"

echo "=== 2/2  venv-wan (WAN 2.2) ==="
[ -x venv-wan/bin/python ] || uv venv --python 3.11 venv-wan
uv pip install --python venv-wan/bin/python \
    torch==2.12.0 torchvision==0.27.0 \
    --index-url https://download.pytorch.org/whl/cu130
uv pip install --python venv-wan/bin/python -r requirements-wan.txt

echo
echo "Gotowe. Start: ./spark-start.sh"
