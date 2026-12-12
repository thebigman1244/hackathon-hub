#!/bin/zsh
set -eu
cd -- "${0:A:h}/.."

if ! command -v uv >/dev/null; then
    print -u2 "Install uv and run this launcher again."
    exit 1
fi
if [[ ! -f frontend/dist/companion.html ]]; then
    if ! command -v npm >/dev/null; then
        print -u2 "Install Node.js and npm to build the Companion control page."
        exit 1
    fi
    npm --prefix frontend ci
    npm --prefix frontend run build
fi
python_bin="$(uv run --locked python -c 'import sys; print(sys.executable)')"
exec "$python_bin" -m hub.companion "$@"
