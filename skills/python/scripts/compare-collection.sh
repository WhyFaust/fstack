#!/bin/sh
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/../../.." && pwd -P)
exec /bin/sh "$root/launchers/fstack.sh" compare-collection "$@"
