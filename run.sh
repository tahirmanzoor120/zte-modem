#!/bin/zsh
# Start the ZTE modem service. Extra arguments are passed through (see: ./run.sh --help).
set -e
cd "${0:A:h}"
if [[ ! -x .venv/bin/python ]]; then
  python3 -m venv .venv
  .venv/bin/pip install -q -r requirements.txt
fi
exec .venv/bin/python -m zte_modem "$@"
