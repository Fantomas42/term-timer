#!/usr/bin/env bash
#
# Install (or refresh) the daemon of term-timer as a systemd user
# service, or take it back with --remove.
#
# The unit is a template: the paths are stamped in here, so the file of
# the repository stays free of anything machine-specific. The directory
# and the configuration are the ones of the shell running this script:
#     TERM_TIMER_HOME=~/elsewhere deploy/install.sh
#
# Optional: without this unit, the first client starts the daemon.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
UNIT_NAME="${TERM_TIMER_UNIT:-term-timer.service}"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
UNIT="$UNIT_DIR/$UNIT_NAME"

if [ "${1:-}" = "--remove" ]; then
    systemctl --user disable --now "$UNIT_NAME" || true
    rm -f "$UNIT"
    systemctl --user daemon-reload
    echo "$UNIT_NAME is removed. The solves are untouched."
    exit 0
elif [ $# -gt 0 ]; then
    echo "Usage: $0 [--remove]" >&2
    exit 2
fi

# The program next to this checkout wins over the one on the PATH, that
# may well name another virtualenv, or an older one
if [ -x "$ROOT/bin/term-timer" ]; then
    PROGRAM="$ROOT/bin/term-timer"
    PYTHON="$ROOT/bin/python"
else
    PROGRAM="$(command -v term-timer || true)"
    PYTHON="$(command -v python3 || true)"
fi

if [ -z "$PROGRAM" ] || ! "$PYTHON" -P -c 'import term_timer.daemon'; then
    echo "term-timer is missing: run 'pip install .' first." >&2
    exit 1
fi

DATA="$(realpath -m "${TERM_TIMER_HOME:-$HOME/.term_timer}")"
CONFIG="${TERM_TIMER_CONFIG:+$(realpath -m "$TERM_TIMER_CONFIG")}"

# One started by a client holds the directory: it leaves first, and this
# stops here if a session is under way
"$PROGRAM" daemon stop

mkdir -p "$UNIT_DIR"
sed -e "s|__ROOT__|$ROOT|g" \
    -e "s|__PROGRAM__|$PROGRAM|g" \
    -e "s|__PYTHON__|$PYTHON|g" \
    -e "s|__HOME__|$DATA|g" \
    -e "s|__CONFIG__|$CONFIG|g" \
    -e "s|__DEBUG__|${TERM_TIMER_DEBUG:-}|g" \
    "$ROOT/deploy/term-timer.service" > "$UNIT"

systemctl --user daemon-reload
systemctl --user enable --now "$UNIT_NAME"

echo
systemctl --user --no-pager status "$UNIT_NAME" || true
