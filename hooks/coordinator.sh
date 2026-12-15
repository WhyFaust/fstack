#!/bin/sh
set -eu
[ -n "${PLUGIN_ROOT:-}" ] || exit 0

unavailable() {
    if [ "$1" != SubagentStart ]; then
        command -p cat "$PLUGIN_ROOT/hooks/runtime-unavailable.json"
    fi
    exit 0
}

resolver=$PLUGIN_ROOT/launchers/runtime.sh
[ -f "$resolver" ] && [ ! -L "$resolver" ] && [ -r "$resolver" ] || unavailable "$1"
. "$resolver"
resolve_runtime "$PLUGIN_ROOT" || unavailable "$1"
if ! runtime_file "$binary"; then
    [ "$1" = SessionStart ] || unavailable "$1"
    binary=$(/bin/sh "$PLUGIN_ROOT/launchers/fstack.sh" --prepare-session) || unavailable "$1"
fi
exec "$binary" --package "$PLUGIN_ROOT" hook "$1"
