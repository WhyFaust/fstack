# Общий поиск runtime для хука и ручного запуска. Не скачивает файлы.
runtime_file() {
    [ -f "$1" ] && [ ! -L "$1" ] && [ -x "$1" ]
}

read_stamp() {
    # read может пропустить нулевой байт. Допускаем только одну строку с LF.
    IFS= read -r stamp < "$1" && [ "$(command -p wc -c < "$1")" -eq "$((${#stamp} + 1))" ]
}

read_version() {
    read_stamp "$1" || return 1
    case "$stamp" in
        *[!0123456789.]*|.*|*.|*..*|*.*.*.*|0[0123456789]*|*.0[0123456789]*) return 1 ;;
        *.*.*) version=$stamp ;;
        *) return 1 ;;
    esac
}

read_runtime_id() {
    read_stamp "$1" && [ "${#stamp}" -eq 64 ] || return 1
    case "$stamp" in
        *[!0123456789abcdef]*) return 1 ;;
        *) runtime_id=$stamp ;;
    esac
}

resolve_runtime() {
    binary=$1/bin/fstack
    if runtime_file "$binary"; then
        return 0
    fi
    case "$(command -p uname -sm)" in
        'Linux x86_64') target=x86_64-unknown-linux-gnu ;;
        'Darwin arm64') target=aarch64-apple-darwin ;;
        'Darwin x86_64')
            target=x86_64-apple-darwin
            if [ "$(/usr/sbin/sysctl -in sysctl.proc_translated 2>/dev/null || :)" = 1 ]; then
                target=aarch64-apple-darwin
            fi
            ;;
        *) printf '%s\n' 'fstack: неподдерживаемая ОС или архитектура' >&2; return 1 ;;
    esac
    if ! read_version "$1/launchers/package-version"; then
        printf '%s\n' 'fstack: некорректная версия пакета' >&2
        return 1
    fi
    if ! read_runtime_id "$1/launchers/runtime-id"; then
        printf '%s\n' 'fstack: некорректный идентификатор runtime' >&2
        return 1
    fi
    runtime_home=${CODEX_HOME:-${HOME:?}/.codex}
    case "$runtime_home" in
        /*) ;;
        *) runtime_home=$PWD/$runtime_home ;;
    esac
    binary=$runtime_home/fstack/runtime/$version/$runtime_id/$target/fstack
}
