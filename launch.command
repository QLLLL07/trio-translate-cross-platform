#!/bin/sh
set -eu

# macOS double-clickable entry. For a launcher without a Terminal window run
# `python3 install.py` to create ~/Applications/Trio Translate.app.
self=$0
while [ -L "$self" ]; do
    link=$(readlink "$self")
    case $link in
        /*) self=$link ;;
        *) self=$(dirname "$self")/$link ;;
    esac
done
root=$(CDPATH= cd "$(dirname "$self")" && pwd -P)

if [ -x "$root/.venv/bin/python" ]; then
    python="$root/.venv/bin/python"
elif command -v python3 >/dev/null 2>&1; then
    python=$(command -v python3)
else
    python=/usr/bin/python3
fi

if [ ! -x "$python" ]; then
    echo "Trio Translate needs Python 3.11 or newer. Install Python or create $root/.venv." >&2
    exit 1
fi

exec "$python" "$root/launch.py" "$@"
