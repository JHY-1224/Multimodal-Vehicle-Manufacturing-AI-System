#!/bin/sh
# Original cosmetics LoRA release installer. See README.md for the automotive assistant launch.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
exec python3 scripts/setup_finetuned.py "$@"
