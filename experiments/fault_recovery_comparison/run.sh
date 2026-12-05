#!/bin/sh
set -eu
here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
repo=$(CDPATH='' cd -- "$here/../.." && pwd)
exec "${CMP_PYTHON:-$repo/.venv/bin/python}" "$here/scripts/run.py" "$@"
