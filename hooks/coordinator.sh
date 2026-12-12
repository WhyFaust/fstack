#!/bin/sh
set -eu
[ -n "${PLUGIN_ROOT:-}" ] || exit 0
. "$PLUGIN_ROOT/launchers/runtime.sh"

if resolve_runtime "$PLUGIN_ROOT"; then
    if runtime_file "$binary"; then
        exec "$binary" --package "$PLUGIN_ROOT" hook "$1"
    fi
    if [ "$1" = SessionStart ] && binary=$(/bin/sh "$PLUGIN_ROOT/launchers/fstack.sh" --prepare-session); then
        exec "$binary" --package "$PLUGIN_ROOT" hook "$1"
    fi
fi
if [ "$1" != SubagentStart ]; then
    command -p cat "$PLUGIN_ROOT/hooks/runtime-unavailable.json"
fi
