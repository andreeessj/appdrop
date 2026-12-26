"""Manejador para paquetes Debian (.deb) mediante dpkg-deb y helper Polkit."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from appdrop import SYSTEM_HELPER_PATH
from appdrop.core.detector import detect_package
from appdrop.core.registry import AppRegistry, InstalledApp
from appdrop.handlers.base import (
    BaseHandler,
    InstallResult,
    LogCallback,
    PackageInfo,
    ProgressCallback,
)


def resolve_helper_path() -> Path:
    """Devuelve la ruta al helper privilegiado instalado o al del repositorio local."""
    if SYSTEM_HELPER_PATH.is_file():
        return SYSTEM_HELPER_PATH
    repo_helper = Path(__file__).resolve().parents[3] / "scripts" / "appdrop-helper.sh"
    if repo_helper.is_file():
        return repo_helper
    return SYSTEM_HELPER_PATH


def _discover_deb_entry_points(package_name: str) -> tuple[str, str]:
    """Intenta localizar el `.desktop` y ejecutable principal de un paquete instalado."""
    if not package_name:
        return "", ""
    env = os.environ.copy()
    env["LC_ALL"] = "C"
    try:
        result = subprocess.run(
            ["dpkg", "-L", package_name],
            capture_output=True,
            text=True,
            env=env,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return "", ""
    if result.returncode != 0:
        return "", ""

    desktop_file = ""
    exec_path = ""
    for line in result.stdout.splitlines():
        path_str = line.strip()
        if not desktop_file and path_str.startswith("/usr/share/applications/") and path_str.endswith(".desktop"):
            desktop_file = path_str
        if not exec_path and path_str.startswith(("/usr/bin/", "/usr/local/bin/")):
            p = Path(path_str)
            if p.is_file():
                exec_path = path_str
    return exec_path, desktop_file


class DebHandler(BaseHandler):
    """Valida con `dpkg-deb` e instala/desinstala paquetes `.deb` vía `pkexec`."""

    def __init__(self, registry: AppRegistry, helper_path: Path | None = None) -> None:
        self.registry = registry
        self.helper_path = Path(helper_path) if helper_path else resolve_helper_path()

    def analyze(self, file_path: Path) -> PackageInfo:
        info = detect_package(file_path)
        info.requires_pkexec = True
        return info

    def _run_helper(
        self,
        args: list[str],
        on_log: LogCallback | None = None,
    ) -> tuple[int, str]:
        if not self.helper_path.is_file():
            return 127, f"No se encontró el script auxiliar privilegiado: {self.helper_path}"

        cmd = ["pkexec", str(self.helper_path), *args]
        self._log(on_log, f"Ejecutando: {' '.join(cmd)}")
        env = os.environ.copy()
        env["LC_ALL"] = "C"
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                env=env,
            )
            lines: list[str] = []
            if proc.stdout is not None:
                for line in proc.stdout:
                    clean = line.rstrip("\r\n")
                    lines.append(clean)
                    self._log(on_log, clean)
            returncode = proc.wait()
            return returncode, "\n".join(lines)
        except OSError as exc:
            return 1, str(exc)

    def install(
        self,
        info: PackageInfo,
        on_log: LogCallback | None = None,
        on_progress: ProgressCallback | None = None,
    ) -> InstallResult:
        deb_path = info.source_path.resolve()
        if deb_path.suffix.lower() != ".deb":
            return InstallResult(
                success=False,
                message="El archivo seleccionado no tiene extensión .deb.",
                error="invalid_deb_extension",
            )

        self._progress(on_progress, 0.2, "Solicitando autorización del sistema (Polkit)…")
        returncode, output = self._run_helper(["install-deb", str(deb_path)], on_log=on_log)
        if returncode in (126, 127):
            return InstallResult(
                success=False,
                message="Autorización cancelada o pkexec no disponible.",
                error=output or f"pkexec exit code {returncode}",
            )
        if returncode != 0:
            return InstallResult(
                success=False,
                message=f"APT devolvió un error al instalar {info.name} (código {returncode}).",
                error=output,
            )

        self._progress(on_progress, 0.85, "Registrando paquete instalado…")
        package_name = info.package_name or info.name
        exec_path, desktop_file = _discover_deb_entry_points(package_name)
        installed_files = [f"deb:{package_name}"]
        if desktop_file:
            installed_files.append(desktop_file)

        app_record = InstalledApp(
            id=None,
            name=info.name,
            format="deb",
            version=info.version,
            exec_path=exec_path,
            icon_path="",
            desktop_file=desktop_file,
            installed_files=installed_files,
            package_name=package_name,
        )
        app_id = self.registry.add_app(app_record)
        self._progress(on_progress, 1.0, f"{info.name} instalado correctamente.")
        return InstallResult(
            success=True,
            message=f"El paquete {package_name} se instaló correctamente.",
            app_id=app_id,
            exec_path=exec_path,
            desktop_file=desktop_file,
            installed_files=installed_files,
            package_name=package_name,
        )

    def uninstall(
        self,
        record: InstalledApp,
        on_log: LogCallback | None = None,
        on_progress: ProgressCallback | None = None,
    ) -> InstallResult:
        package_name = record.package_name or record.name
        if not package_name:
            return InstallResult(
                success=False,
                message="No se conoce el nombre del paquete Debian para desinstalar.",
                error="missing_package_name",
            )

        self._progress(on_progress, 0.0, f"Ejecutando apt-get remove {package_name} (Polkit)…")
        returncode, output = self._run_helper(["remove-deb", package_name], on_log=on_log)
        if returncode in (126, 127):
            return InstallResult(
                success=False,
                message="Autorización cancelada o pkexec no disponible.",
                error=output or f"pkexec exit code {returncode}",
            )
        if returncode != 0:
            return InstallResult(
                success=False,
                message=f"APT no pudo desinstalar {package_name} (código {returncode}).",
                error=output,
            )

        self._progress(on_progress, 0.9, "Actualizando registro…")
        if record.id is not None:
            self.registry.delete_app(record.id)

        self._progress(on_progress, 1.0, f"{package_name} desinstalado.")
        return InstallResult(
            success=True,
            message=f"El paquete {package_name} se desinstaló correctamente.",
            package_name=package_name,
        )
