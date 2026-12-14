#!/bin/zsh
set -e
cd -- "${0:A:h}"
export PATH="/usr/local/bin:/opt/homebrew/bin:$PATH"
exec .venv/bin/python scripts/start_local.py
