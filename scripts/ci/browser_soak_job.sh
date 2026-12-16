#!/usr/bin/env bash
# The same controller, browser and app live for the whole job. The two foreground
# steps each wait under the Actions step limit. The first cannot certify a run.
set -euo pipefail
run=${1:?expected a new per-job directory}
part=${2:?first, finish or stop}
control="$run/control"
report="$run/evidence"
py="$run/venv/bin/python"

case "$part" in
  first)
    browser=${3:?missing Chromium}
    mkdir "$control"
    (
      code=0
      "$py" scripts/ci/browser_soak.py --web "$run/web" --browser "$browser" --out "$report" || code=$?
      printf '%s\n' "$code" >"$control/exit.tmp"
      mv "$control/exit.tmp" "$control/exit"
    ) </dev/null >"$control/progress.log" 2>&1 &
    echo $! >"$control/pid"
    ;;
  finish) ;;
  stop)
    [[ -e "$control/pid" && ! -e "$control/exit" ]] || exit 0
    touch "$control/stop"
    ;;
  *) exit 2 ;;
esac

pid=$(<"$control/pid")
[[ "$pid" =~ ^[1-9][0-9]*$ ]]
SECONDS=0
while [[ ! -e "$control/exit" ]]; do
  # Liveness only. Cancellation uses a private marker, never a signal to a saved PID.
  if ! kill -0 "$pid" 2>/dev/null && [[ ! -e "$control/exit" ]]; then
    echo "Browser soak controller disappeared"
    exit 1
  fi
  case "$part" in
    first) if ((SECONDS >= 4 * 3600)); then exit 0; fi ;;
    stop) if ((SECONDS >= 150)); then echo "No clean shutdown"; exit 1; fi ;;
  esac
  sleep 5
done
[[ "$part" != stop ]] || exit 0
tail -5 "$control/progress.log"
[[ "$(<"$control/exit")" == 0 ]]
"$py" - "$report/report.json" "${TARGET_SHA:?missing checkout hash}" <<'PY'
import json, sys
from pathlib import Path
result = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
if (result["sha"] != sys.argv[2] or result["qualified"] is not True
    or result["smoke"] is not False or result["failures"] != []):
    sys.exit("Missing or mismatched browser qualification")
PY
