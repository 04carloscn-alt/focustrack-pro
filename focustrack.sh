#!/usr/bin/env sh
# Lanzador de FocusTrack Pro para Linux/macOS: crea el entorno la primera vez y abre el widget.
cd "$(dirname "$0")" || exit 1
if [ ! -x .venv/bin/python ]; then
    echo "Preparando FocusTrack Pro por primera vez..."
    python3 -m venv .venv && .venv/bin/python -m pip install -q -r requirements.txt
fi
nohup .venv/bin/python main.py >/dev/null 2>&1 &
