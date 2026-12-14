#!/usr/bin/env bash
set -euo pipefail

# Przerywa bieżące zapytanie (jeśli trwa) i resetuje odpowiedź na pasku do -2°C
CHECK_PID_FILE="/tmp/quiz_check.pid"
if [[ -f "$CHECK_PID_FILE" ]]; then
  PGID="$(cat "$CHECK_PID_FILE" 2>/dev/null || true)"
  if [[ -n "$PGID" ]]; then
    kill -9 "-$PGID" 2>/dev/null || kill -9 "$PGID" 2>/dev/null || true
  fi
  rm -f "$CHECK_PID_FILE"
fi

printf '?' > /tmp/quiz_answer.txt
