#!/usr/bin/env bash
# Copies the client library (repository wb-smarthome) into the integration, so
# Home Assistant needs no package from PyPI.
#
#   tools/sync_lib.sh [path/to/wb-smarthome]           update the embedded copy
#   tools/sync_lib.sh --check [path/to/wb-smarthome]   exit 1 if the copy is outdated (CI)
#
# Default source: ../wb-smarthome next to this repository.
# The simulator is not copied: Home Assistant does not need it, the tests take
# it from the installed wb-smarthome package.
set -euo pipefail

HERE=$(cd "$(dirname "$0")/.." && pwd)
CHECK=0
if [ "${1:-}" = "--check" ]; then CHECK=1; shift; fi
SRC_REPO=$(cd "${1:-$HERE/../wb-smarthome}" && pwd)
SRC="$SRC_REPO/src/wb_smarthome"
DST="$HERE/custom_components/wb_smarthome/lib/wb_smarthome"
FILES="__init__.py const.py device.py display.py exceptions.py firmware.py hub.py models.py py.typed"

[ -f "$SRC/device.py" ] || { echo "wb-smarthome not found at $SRC_REPO" >&2; exit 2; }

if [ "$CHECK" -eq 1 ]; then
    status=0
    for f in $FILES; do
        if ! cmp -s "$SRC/$f" "$DST/$f"; then echo "outdated: lib/wb_smarthome/$f"; status=1; fi
    done
    [ "$status" -eq 0 ] && echo "embedded wb_smarthome is up to date"
    exit $status
fi

mkdir -p "$DST"
rm -f "$DST"/*.py
for f in $FILES; do cp "$SRC/$f" "$DST/$f"; done
version=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$SRC/__init__.py")
commit=$(git -C "$SRC_REPO" rev-parse --short HEAD 2>/dev/null || echo "uncommitted")
cat > "$HERE/custom_components/wb_smarthome/lib/SOURCE.txt" <<TXT
Embedded copy of the wb-smarthome client library. Do not edit here:
change https://gitlab.whirlingbits.de/whirlingbits/wb-smarthome and run tools/sync_lib.sh.

version: $version
commit:  $commit
TXT
echo "copied wb_smarthome $version ($commit) to custom_components/wb_smarthome/lib/"
