"""Manejador para scripts ejecutables (.sh / .run) con advertencia de seguridad obligatoria."""

from __future__ import annotations

import subprocess
from pathlib import Path

from appdrop.core.detector import detect_package, read_script_preview
from appdrop.core.registry import AppRegistry, InstalledApp
from appdrop.handlers.base import (
    BaseHandler,
    InstallResult,
    LogCallback,
    PackageInfo,
    ProgressCallback,
)


def _is_binary_file(path: Path) -> bool:
    try:
        with path.open("rb") as fh:
            return b"\x00" in fh.read(512)
    except OSError:
        return False


class ScriptHandler(BaseHandler):
    """Gestiona la revisión previa y ejecución controlada de scripts `.sh` y `.run`."""

    def __init__(self, registry: AppRegistry) -> None:
        self.registry = registry

    def analyze(self, file_path: Path) -> PackageInfo:
        info = detect_package(file_path)
        info.requires_security_warning = True
        if not info.script_preview:
            info.script_preview = read_script_preview(info.source_path)
        return info

    def install(
        self,
        info: PackageInfo,
        on_log: LogCallback | None = None,
        on_progress: ProgressCallback | None = None,
    ) -> InstallResult:
        script_path = info.source_path.resolve()
        if not script_path.is_file():
            return InstallResult(
                success=False,
                message="El script ya no existe en disco.",
                error="script_not_found",
            )

        try:
            self._progress(on_progress, 0.15, "Preparando ejecución del script…")
            if _is_binary_file(script_path):
                script_path.chmod(script_path.stat().st_mode | 0o755)
                cmd = [str(script_path)]
            else:
                cmd = ["bash", str(script_path)]

            self._log(on_log, f"Ejecutando: {' '.join(cmd)} (cwd={script_path.parent})")
            self._progress(on_progress, 0.4, "Ejecutando script…")

            proc = subprocess.Popen(
                cmd,
                cwd=script_path.parent,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
            )
            if proc.stdout is not None:
                for line in proc.stdout:
                    self._log(on_log, line.rstrip("\r\n"))
            returncode = proc.wait()

            if returncode != 0:
                return InstallResult(
                    success=False,
                    message=f"El script terminó con código de error {returncode}.",
                    error=f"exit code {returncode}",
                )

            app_record = InstalledApp(
                id=None,
                name=info.name,
                format="script",
                version=info.version,
                exec_path=str(script_path),
                icon_path="",
                desktop_file="",
                installed_files=[],
            )
            app_id = self.registry.add_app(app_record)
            self._progress(on_progress, 1.0, "Script ejecutado correctamente.")
            return InstallResult(
                success=True,
                message=f"El script {script_path.name} finalizó sin errores.",
                app_id=app_id,
                exec_path=str(script_path),
            )
        except OSError as exc:
            self._log(on_log, f"Error ejecutando el script: {exc}")
            return InstallResult(
                success=False,
                message="No se pudo ejecutar el script.",
                error=str(exc),
            )

    def uninstall(
        self,
        record: InstalledApp,
        on_log: LogCallback | None = None,
        on_progress: ProgressCallback | None = None,
    ) -> InstallResult:
        self._progress(on_progress, 0.3, "Limpiando registro del script…")
        removed: list[str] = []
        for raw_path in record.installed_files:
            path = Path(raw_path)
            if path.is_file() or path.is_symlink():
                path.unlink()
                removed.append(raw_path)
                self._log(on_log, f"Eliminado: {raw_path}")

        if record.id is not None:
            self.registry.delete_app(record.id)

        self._log(
            on_log,
            "Nota: los scripts externos no reportan todos los cambios que realizaron en el sistema.",
        )
        self._progress(on_progress, 1.0, "Registro eliminado.")
        return InstallResult(
            success=True,
            message=f"Se eliminó {record.name} del registro de AppDrop.",
            installed_files=removed,
        )
