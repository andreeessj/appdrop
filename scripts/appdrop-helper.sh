#!/usr/bin/env bash
set -euo pipefail

export PATH="/usr/sbin:/usr/bin:/sbin:/bin"
export DEBIAN_FRONTEND=noninteractive
export LC_ALL=C

usage() {
    echo "Uso: appdrop-helper.sh {apt-update|apt-upgrade|apt-autoremove|install-deb <ruta.deb>|remove-deb <paquete>}" >&2
    exit 2
}

if [[ $# -lt 1 ]]; then
    usage
fi

ACTION="$1"

case "$ACTION" in
    apt-update)
        if [[ $# -ne 1 ]]; then
            usage
        fi
        exec /usr/bin/apt-get update
        ;;
    apt-upgrade)
        if [[ $# -ne 1 ]]; then
            usage
        fi
        exec /usr/bin/apt-get upgrade -y
        ;;
    apt-autoremove)
        if [[ $# -ne 1 ]]; then
            usage
        fi
        exec /usr/bin/apt-get autoremove -y
        ;;
    install-deb)
        if [[ $# -ne 2 ]]; then
            usage
        fi
        DEB_INPUT="$2"
        if [[ "$DEB_INPUT" != /* ]]; then
            echo "Error: la ruta del archivo .deb debe ser absoluta." >&2
            exit 2
        fi
        if [[ "${DEB_INPUT,,}" != *.deb ]]; then
            echo "Error: el archivo debe tener extensión .deb." >&2
            exit 2
        fi
        RESOLVED_DEB="$(realpath -e -- "$DEB_INPUT")"
        if [[ ! -f "$RESOLVED_DEB" ]]; then
            echo "Error: el archivo .deb no existe o no es un archivo regular: $RESOLVED_DEB" >&2
            exit 2
        fi
        if [[ "${RESOLVED_DEB,,}" != *.deb ]]; then
            echo "Error: el archivo resuelto no termina en .deb: $RESOLVED_DEB" >&2
            exit 2
        fi
        exec /usr/bin/apt-get install -y -- "$RESOLVED_DEB"
        ;;
    remove-deb)
        if [[ $# -ne 2 ]]; then
            usage
        fi
        PKG_NAME="$2"
        if [[ ! "$PKG_NAME" =~ ^[a-z0-9][a-z0-9+.-]+$ ]]; then
            echo "Error: nombre de paquete Debian inválido: $PKG_NAME" >&2
            exit 2
        fi
        exec /usr/bin/apt-get remove -y -- "$PKG_NAME"
        ;;
    *)
        echo "Error: acción no permitida: $ACTION" >&2
        exit 2
        ;;
esac
