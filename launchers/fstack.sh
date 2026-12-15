#!/bin/sh
set -eu

package_root() {
    case "$0" in
        */*) dir=${0%/*} ;;
        *) dir=. ;;
    esac
    CDPATH= cd -P -- "$dir/.." && pwd -P
}

install_runtime() {
    [ "$binary" != "$root/bin/fstack" ] || return 1
    target_dir=${binary%/*}
    asset=fstack-$version-$runtime_id-$target
    url=https://github.com/WhyFaust/fstack/releases/download/v$version/$asset

    PATH=${PATH:+"$PATH:"}$(command -p getconf PATH)
    export PATH
    umask 077
    mkdir -p -- "$target_dir"
    staging=$(mktemp -d "$target_dir/.download.XXXXXXXX")
    trap 'rm -rf -- "$staging"' EXIT
    trap 'exit 1' HUP INT TERM
    checksum_timeout=10
    binary_timeout=45
    if [ "$1" = --prepare-session ]; then
        checksum_timeout=3
        binary_timeout=10
    fi
    set -- --proto '=https' --proto-redir '=https' --fail --silent --show-error --location --connect-timeout 10
    if curl -q --parallel --version >/dev/null 2>&1; then
        curl -q --parallel --fail-early "$@" --max-time "$checksum_timeout" "$url.sha256" --output "$staging/fstack.sha256" \
            --next "$@" --max-time "$binary_timeout" "$url" --output "$staging/fstack"
    else
        curl -q "$@" --max-time "$checksum_timeout" "$url.sha256" --output "$staging/fstack.sha256"
        curl -q "$@" --max-time "$binary_timeout" "$url" --output "$staging/fstack"
    fi
    if command -v sha256sum >/dev/null 2>&1; then
        digest=$(sha256sum < "$staging/fstack")
    else
        digest=$(shasum -a 256 < "$staging/fstack")
    fi
    expected=$(cat "$staging/fstack.sha256")
    if [ "$expected" != "${digest%% *}  $asset" ] || [ ! -s "$staging/fstack" ]; then
        printf '%s\n' 'fstack: контрольная сумма runtime не совпала' >&2
        return 1
    fi
    chmod 700 "$staging/fstack"
    mv -f -- "$staging/fstack" "$target_dir/"
}

main() {
    root=$(package_root)
    . "$root/launchers/runtime.sh"
    resolve_runtime "$root"
    case "${1:-}" in
        --install-runtime|--prepare-session)
            [ "$#" -eq 1 ] || exit 2
            if ! runtime_file "$binary"; then
                install_runtime "$1"
            fi
            printf '%s\n' "$binary"
            ;;
        --runtime-path)
            [ "$#" -eq 1 ] || exit 2
            runtime_file "$binary" || exit 1
            printf '%s\n' "$binary"
            ;;
        *)
            if ! runtime_file "$binary"; then
                printf '%s\n' 'fstack: откройте чат с одобренным хуком или запустите этот файл с --install-runtime' >&2
                exit 1
            fi
            exec "$binary" --package "$root" "$@"
            ;;
    esac
}

main "$@"
