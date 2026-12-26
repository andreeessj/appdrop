#!/usr/bin/env bash
set -euo pipefail

APP_ID="io.github.appdrop.AppDrop"
INSTALL_ROOT="/opt/appdrop"
BIN_LAUNCHER="/usr/local/bin/appdrop"
HELPER_DEST="/usr/local/libexec/appdrop-helper.sh"
DESKTOP_DEST="/usr/share/applications/${APP_ID}.desktop"
ICON_DEST="/usr/share/icons/hicolor/scalable/apps/${APP_ID}.svg"
POLICY_DEST="/usr/share/polkit-1/actions/${APP_ID}.policy"
PURGE_USER_DATA=false

for arg in "$@"; do
    case "$arg" in
        --purge-user-data)
            PURGE_USER_DATA=true
            ;;
        -h|--help)
            echo "Uso: uninstall.sh [--purge-user-data]"
            exit 0
            ;;
        *)
            echo "Argumento no reconocido: $arg" >&2
            exit 2
            ;;
    esac
done

if [[ $EUID -eq 0 ]]; then
    SUDO=()
else
    if ! command -v sudo >/dev/null 2>&1; then
        echo "Error: se requiere 'sudo' o ejecutar este script como root." >&2
        exit 1
    fi
    SUDO=(sudo)
fi

echo "Desinstalando AppDrop del sistema..."
"${SUDO[@]}" rm -rf "${INSTALL_ROOT}"
"${SUDO[@]}" rm -f "${BIN_LAUNCHER}" "${HELPER_DEST}" "${DESKTOP_DEST}" "${ICON_DEST}" "${POLICY_DEST}"

if command -v update-desktop-database >/dev/null 2>&1; then
    "${SUDO[@]}" update-desktop-database /usr/share/applications || true
fi
if command -v update-mime-database >/dev/null 2>&1; then
    "${SUDO[@]}" update-mime-database /usr/share/mime || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    "${SUDO[@]}" gtk-update-icon-cache -f -t /usr/share/icons/hicolor || true
fi

if [[ "$PURGE_USER_DATA" == true ]]; then
    TARGET_USER_DIR="${HOME}/.local/share/appdrop"
    echo "Eliminando registro de usuario en ${TARGET_USER_DIR}..."
    rm -rf "${TARGET_USER_DIR}"
fi

echo "AppDrop ha sido desinstalado limpiamente."
echo "Nota: las aplicaciones que instalaste con AppDrop permanecen intactas en tu carpeta de usuario."
