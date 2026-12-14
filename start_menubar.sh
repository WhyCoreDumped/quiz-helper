#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PID_FILE="/tmp/quiz_menubar.pid"

# Zatrzymaj poprzednią instancję, jeśli istnieje
if [[ -f "$PID_FILE" ]]; then
  OLD_PID="$(cat "$PID_FILE" 2>/dev/null || true)"
  if [[ -n "$OLD_PID" ]] && kill -0 "$OLD_PID" 2>/dev/null; then
    kill -9 "$OLD_PID" 2>/dev/null || true
  fi
  rm -f "$PID_FILE"
fi
pkill -9 -f "$SCRIPT_DIR/menubar_app.py" 2>/dev/null || true

# Uruchom w tle odpięte od terminala, żeby Ctrl+C / zamknięcie terminala nie zawiesiło widgetu
nohup "$SCRIPT_DIR/.venv/bin/python" "$SCRIPT_DIR/menubar_app.py" </dev/null >/tmp/quiz_menubar.log 2>&1 &
disown || true
echo "Uruchomiono widget na pasku zadań (PID: $!). Aby go wyłączyć: kliknij ikonę na pasku -> Zakończ albo uruchom stop_menubar.sh"
