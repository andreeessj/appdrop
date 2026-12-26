#!/usr/bin/env bash
set -euo pipefail

APP_ID="io.github.appdrop.AppDrop"
REPO_URL="https://github.com/andreeessj/appdrop.git"
TARBALL_URL="https://github.com/andreeessj/appdrop/archive/refs/heads/main.tar.gz"
INSTALL_ROOT="/opt/appdrop"
BIN_LAUNCHER="/usr/local/bin/appdrop"
HELPER_DEST="/usr/local/libexec/appdrop-helper.sh"
DESKTOP_DEST="/usr/share/applications/${APP_ID}.desktop"
ICON_DEST="/usr/share/icons/hicolor/scalable/apps/${APP_ID}.svg"
POLICY_DEST="/usr/share/polkit-1/actions/${APP_ID}.policy"
TMP_CLONE_DIR=""

cleanup() {
    if [[ -n "${TMP_CLONE_DIR}" && -d "${TMP_CLONE_DIR}" ]]; then
        rm -rf "${TMP_CLONE_DIR}"
    fi
}
trap cleanup EXIT

echo "========================================"
echo "  Instalador de AppDrop v0.5.0"
echo "========================================"

if ! command -v apt-get >/dev/null 2>&1; then
    echo "Error: AppDrop requiere un sistema basado en Debian/Ubuntu con APT." >&2
    exit 1
fi

if [[ $EUID -eq 0 ]]; then
    SUDO=()
else
    if ! command -v sudo >/dev/null 2>&1; then
        echo "Error: se requiere 'sudo' o ejecutar este instalador como root." >&2
        exit 1
    fi
    SUDO=(sudo)
fi

# Determinar si se ejecuta desde un repositorio local o vía curl | bash
PROJECT_DIR=""
SCRIPT_SOURCE="${BASH_SOURCE[0]:-}"
if [[ -n "${SCRIPT_SOURCE}" && -f "${SCRIPT_SOURCE}" ]]; then
    SCRIPT_DIR="$(cd -- "$(dirname -- "${SCRIPT_SOURCE}")" && pwd)"
    CANDIDATE_DIR="$(cd -- "${SCRIPT_DIR}/.." && pwd)"
    if [[ -d "${CANDIDATE_DIR}/src/appdrop" ]]; then
        PROJECT_DIR="${CANDIDATE_DIR}"
    fi
fi

if [[ -z "${PROJECT_DIR}" ]]; then
    echo "[0/5] Descargando AppDrop desde GitHub..."
    TMP_CLONE_DIR="$(mktemp -d -t appdrop-install-XXXXXX)"
    if command -v git >/dev/null 2>&1; then
        git clone --depth 1 "${REPO_URL}" "${TMP_CLONE_DIR}/appdrop"
        PROJECT_DIR="${TMP_CLONE_DIR}/appdrop"
    elif command -v curl >/dev/null 2>&1; then
        curl -fsSL "${TARBALL_URL}" | tar -xz -C "${TMP_CLONE_DIR}"
        PROJECT_DIR="${TMP_CLONE_DIR}/appdrop-main"
    elif command -v wget >/dev/null 2>&1; then
        wget -qO- "${TARBALL_URL}" | tar -xz -C "${TMP_CLONE_DIR}"
        PROJECT_DIR="${TMP_CLONE_DIR}/appdrop-main"
    else
        echo "Error: se requiere 'git', 'curl' o 'wget' para descargar AppDrop." >&2
        exit 1
    fi
fi

if [[ ! -d "${PROJECT_DIR}/src/appdrop" ]]; then
    echo "Error: no se encontró el código fuente en ${PROJECT_DIR}/src/appdrop." >&2
    exit 1
fi

echo "[1/5] Actualizando lista de paquetes..."
"${SUDO[@]}" apt-get update

echo "[2/5] Instalando dependencias mínimas..."
DEPS=(
    python3
    python3-gi
    gir1.2-gtk-4.0
    gir1.2-adw-1
    desktop-file-utils
    file
)
if ! command -v pkexec >/dev/null 2>&1; then
    if apt-cache show pkexec >/dev/null 2>&1; then
        DEPS+=(pkexec)
    else
        DEPS+=(policykit-1)
    fi
fi

"${SUDO[@]}" apt-get install -y "${DEPS[@]}"

if apt-cache show libfuse2t64 >/dev/null 2>&1; then
    echo "[2/5] Instalando libfuse2t64 para compatibilidad completa con AppImage..."
    "${SUDO[@]}" apt-get install -y libfuse2t64 || echo "Aviso: no se pudo instalar libfuse2t64; AppDrop usará el fallback APPIMAGE_EXTRACT_AND_RUN=1."
elif apt-cache show libfuse2 >/dev/null 2>&1; then
    echo "[2/5] Instalando libfuse2 para compatibilidad completa con AppImage..."
    "${SUDO[@]}" apt-get install -y libfuse2 || echo "Aviso: no se pudo instalar libfuse2; AppDrop usará el fallback APPIMAGE_EXTRACT_AND_RUN=1."
else
    echo "Aviso: no se encontró libfuse2t64 ni libfuse2; AppDrop usará el fallback APPIMAGE_EXTRACT_AND_RUN=1."
fi

echo "[3/5] Copiando archivos de AppDrop a ${INSTALL_ROOT}..."
"${SUDO[@]}" rm -rf "${INSTALL_ROOT}"
"${SUDO[@]}" mkdir -p "${INSTALL_ROOT}"
"${SUDO[@]}" cp -a "${PROJECT_DIR}/src" "${INSTALL_ROOT}/"
"${SUDO[@]}" cp -a "${PROJECT_DIR}/data" "${INSTALL_ROOT}/"
"${SUDO[@]}" cp -a "${PROJECT_DIR}/scripts" "${INSTALL_ROOT}/"
"${SUDO[@]}" cp -a "${PROJECT_DIR}/pyproject.toml" "${PROJECT_DIR}/README.md" "${PROJECT_DIR}/LICENSE" "${INSTALL_ROOT}/"
"${SUDO[@]}" chown -R root:root "${INSTALL_ROOT}"

echo "[4/5] Configurando lanzador, helper Polkit e integración de escritorio..."
"${SUDO[@]}" mkdir -p /usr/local/libexec /usr/local/bin /usr/share/applications /usr/share/icons/hicolor/scalable/apps /usr/share/polkit-1/actions

"${SUDO[@]}" install -o root -g root -m 755 "${PROJECT_DIR}/scripts/appdrop-helper.sh" "${HELPER_DEST}"
"${SUDO[@]}" install -o root -g root -m 644 "${PROJECT_DIR}/data/${APP_ID}.desktop" "${DESKTOP_DEST}"
"${SUDO[@]}" install -o root -g root -m 644 "${PROJECT_DIR}/data/icons/appdrop.svg" "${ICON_DEST}"
"${SUDO[@]}" install -o root -g root -m 644 "${PROJECT_DIR}/data/${APP_ID}.policy" "${POLICY_DEST}"

"${SUDO[@]}" tee "${BIN_LAUNCHER}" >/dev/null <<'EOF'
#!/usr/bin/env bash
export PYTHONPATH="/opt/appdrop/src${PYTHONPATH:+:$PYTHONPATH}"
exec /usr/bin/python3 -m appdrop.main "$@"
EOF
"${SUDO[@]}" chmod 755 "${BIN_LAUNCHER}"

echo "[5/5] Refrescando cachés de escritorio, MIME e íconos..."
if command -v update-desktop-database >/dev/null 2>&1; then
    "${SUDO[@]}" update-desktop-database /usr/share/applications || true
fi
if command -v update-mime-database >/dev/null 2>&1; then
    "${SUDO[@]}" update-mime-database /usr/share/mime || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    "${SUDO[@]}" gtk-update-icon-cache -f -t /usr/share/icons/hicolor || true
fi

if command -v xdg-mime >/dev/null 2>&1; then
    echo "[5/5] Asociando doble clic predeterminado solo para archivos .AppImage..."
    if [[ $EUID -eq 0 && -n "${SUDO_USER:-}" && "${SUDO_USER}" != "root" ]]; then
        sudo -H -u "${SUDO_USER}" xdg-mime default "${APP_ID}.desktop" application/vnd.appimage application/x-iso9660-appimage || true
    elif [[ $EUID -ne 0 ]]; then
        xdg-mime default "${APP_ID}.desktop" application/vnd.appimage application/x-iso9660-appimage || true
    fi
fi

echo ""
echo "========================================"
echo "  ¡AppDrop se instaló correctamente!"
echo "========================================"
echo "Ya puedes cerrar la terminal y abrir AppDrop desde tu menú de aplicaciones,"
echo "o hacer doble clic / clic derecho → Abrir con AppDrop en cualquier archivo descargado."
