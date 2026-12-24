#!/usr/bin/env bash
# Run the tests and a short real launch on Ubuntu. The project is copied first, so the
# Windows .venv and the project folder are left alone.
#   bash tools/test_linux.sh [project folder]
set -euo pipefail
src=$(realpath "${1:-$(dirname "$0")/..}")
work="$HOME/jmo-test"
mkdir -p "$work/project" "$work/logs"
tar -C "$src" --exclude=.venv --exclude=build --exclude=dist --exclude=__pycache__ \
    --exclude=.git --exclude=.claude -cf - . | tar -C "$work/project" -xf -
cd "$work/project"
[ -x "$work/venv/bin/python" ] || python3 -m venv "$work/venv"
py="$work/venv/bin/python"
"$py" -m pip install -q -e ".[dev]"

run() { QT_QPA_PLATFORM=offscreen timeout 120 "$py" -m pytest -q -p no:cacheprovider "${@:2}" \
    >"$work/logs/$1" 2>&1; }
run agent tests/test_agent_*.py tests/test_models.py tests/test_lmstudio_start.py & a=$!
run ui tests/test_desk.py tests/test_pages.py tests/test_pet.py tests/test_customize.py \
    tests/test_briefing.py tests/test_friendship.py tests/test_shortcut.py \
    tests/test_hotkey.py tests/test_voice.py & b=$!
run rest tests/test_db.py tests/test_services_*.py \
    tests/test_care_autostart.py tests/test_quick.py tests/test_computer.py tests/test_backup.py & c=$!
failed=0
for job in $a $b $c; do wait "$job" || failed=1; done
tail -n 15 "$work"/logs/{agent,ui,rest}

echo "== real window on a virtual X11 screen"
code=0
XDG_DATA_HOME="$work/data" QT_QPA_PLATFORM=xcb timeout 8 xvfb-run -a "$py" -m jmo || code=$?
echo "app exit: $code (124 = still running when stopped)"
[ "$code" = 124 ] && [ "$failed" = 0 ]
