#!/bin/bash
# Compatibility wrapper. Sources now live in uftrace/src/; this just calls build.sh.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
exec bash "$HERE/build.sh" "$@"
