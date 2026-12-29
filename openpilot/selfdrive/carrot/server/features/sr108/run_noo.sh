#!/usr/bin/env bash
set -eu
features="$(cd "$(dirname "$0")/.." && pwd)"
root="$(cd "$features/../../../../.." && pwd)"
cd "$root"
export PYTHONPATH="$root:$features${PYTHONPATH:+:$PYTHONPATH}"
exec python3 -m sr108.noo_replay "$@"
