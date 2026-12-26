"""Wrapper seguro para actualizaciones del sistema APT vía appdrop-helper.sh."""

from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from appdrop.handlers.deb import resolve_helper_path

LogCallback = Callable[[str], None]
ProgressCallback = Callable[[float, str], None]

# Ejemplo LC_ALL=C:
# curl/resolute-updates,resolute-security 8.5.0-2ubuntu10.6 amd64 [upgradable from: 8.5.0-2ubuntu10.5]
_UPGRADABLE_RE = re.compile(
    r"^(?P<name>[^/\s]+)/(?P<suite>\S+)\s+(?P<new_ver>\S+)\s+(?P<arch>\S+)\s+"
    r"\[(?:upgradable from|actualizable desde):\s*(?P<cur_ver>[^\]]+)\]",
    re.IGNORECASE,
)

_AUTOREMOVE_RE = re.compile(r"^Remv\s+(\S+)")


@dataclass
class UpgradablePackage:
    """Representa un paquete pendiente de actualización según APT."""

    name: str
    suite: str
    new_version: str
    arch: str
    current_version: str


@dataclass
class UpdateCommandResult:
    """Resultado de una consulta o ejecución de mantenimiento APT."""

    success: bool
    message: str
    packages: list[UpgradablePackage] = field(default_factory=list)
    exit_code: int = 0


def parse_upgradable_output(output: str) -> list[UpgradablePackage]:
    """Convierte la salida de `apt list --upgradable` en una lista estructurada."""
    packages: list[UpgradablePackage] = []
    for raw_line in output.splitlines():
        line = raw_line.strip()
        if not line or line.startswith(("Listing...", "Listando...", "WARNING:", "AVISO:")):
            continue
        match = _UPGRADABLE_RE.match(line)
        if not match:
            continue
        packages.append(
            UpgradablePackage(
                name=match.group("name"),
                suite=match.group("suite"),
                new_version=match.group("new_ver"),
                arch=match.group("arch"),
                current_version=match.group("cur_ver").strip(),
            )
        )
    return packages


def parse_autoremove_dry_run(output: str) -> list[str]:
    """Extrae nombres de paquetes huérfanos desde `apt-get --dry-run autoremove`."""
    removable: list[str] = []
    for line in output.splitlines():
        match = _AUTOREMOVE_RE.match(line.strip())
        if match:
            removable.append(match.group(1))
    return removable


class SystemUpdater:
    """Ejecuta operaciones APT delegando privilegios a `pkexec appdrop-helper.sh`."""

    def __init__(self, helper_path: Path | None = None) -> None:
        self.helper_path = Path(helper_path) if helper_path else resolve_helper_path()

    @staticmethod
    def _c_env() -> dict[str, str]:
        env = os.environ.copy()
        env["LC_ALL"] = "C"
        return env

    @staticmethod
    def _log(on_log: LogCallback | None, message: str) -> None:
        if on_log is not None:
            on_log(message)

    @staticmethod
    def _progress(on_progress: ProgressCallback | None, fraction: float, status: str) -> None:
        if on_progress is not None:
            on_progress(max(0.0, min(1.0, fraction)), status)

    def _run_helper(
        self,
        action: str,
        on_log: LogCallback | None = None,
    ) -> tuple[int, str]:
        if not self.helper_path.is_file():
            msg = f"No se encontró el script auxiliar privilegiado: {self.helper_path}"
            self._log(on_log, msg)
            return 127, msg

        cmd = ["pkexec", str(self.helper_path), action]
        self._log(on_log, f"Ejecutando: {' '.join(cmd)}")
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                env=self._c_env(),
            )
            lines: list[str] = []
            if proc.stdout is not None:
                for line in proc.stdout:
                    clean = line.rstrip("\r\n")
                    lines.append(clean)
                    self._log(on_log, clean)
            code = proc.wait()
            return code, "\n".join(lines)
        except OSError as exc:
            self._log(on_log, str(exc))
            return 1, str(exc)

    def list_upgradable(self) -> list[UpgradablePackage]:
        """Consulta `apt list --upgradable` sin requerir contraseña."""
        try:
            result = subprocess.run(
                ["apt", "list", "--upgradable"],
                capture_output=True,
                text=True,
                env=self._c_env(),
                timeout=30,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return []
        return parse_upgradable_output(result.stdout)

    def list_autoremovable(self) -> list[str]:
        """Devuelve la lista de paquetes huérfanos detectados con `--dry-run autoremove`."""
        try:
            result = subprocess.run(
                ["apt-get", "--dry-run", "autoremove"],
                capture_output=True,
                text=True,
                env=self._c_env(),
                timeout=30,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return []
        return parse_autoremove_dry_run(result.stdout)

    def check_updates(
        self,
        on_log: LogCallback | None = None,
        on_progress: ProgressCallback | None = None,
        run_apt_update: bool = True,
    ) -> UpdateCommandResult:
        """Refresca índices con APT (opcional) y lista paquetes actualizables."""
        if run_apt_update:
            self._progress(on_progress, 0.2, "Solicitando autorización para refrescar repositorios…")
            code, _output = self._run_helper("apt-update", on_log=on_log)
            if code in (126, 127):
                return UpdateCommandResult(
                    success=False,
                    message="Autorización cancelada o pkexec no disponible.",
                    exit_code=code,
                )
            if code != 0:
                return UpdateCommandResult(
                    success=False,
                    message=f"Error al ejecutar apt update (código {code}).",
                    exit_code=code,
                )

        self._progress(on_progress, 0.75, "Analizando paquetes actualizables…")
        packages = self.list_upgradable()
        count = len(packages)
        if count == 0:
            msg = "Tu sistema está completamente al día."
        elif count == 1:
            msg = "Hay 1 actualización disponible."
        else:
            msg = f"Hay {count} actualizaciones disponibles."

        self._progress(on_progress, 1.0, msg)
        return UpdateCommandResult(success=True, message=msg, packages=packages, exit_code=0)

    def upgrade_all(
        self,
        on_log: LogCallback | None = None,
        on_progress: ProgressCallback | None = None,
    ) -> UpdateCommandResult:
        """Ejecuta `apt-get upgrade -y` mediante Polkit transmitiendo logs en vivo."""
        self._progress(on_progress, 0.15, "Solicitando autorización para actualizar el sistema…")
        code, _output = self._run_helper("apt-upgrade", on_log=on_log)
        if code in (126, 127):
            return UpdateCommandResult(
                success=False,
                message="Autorización cancelada o pkexec no disponible.",
                exit_code=code,
            )
        if code != 0:
            return UpdateCommandResult(
                success=False,
                message=f"Error durante apt upgrade (código {code}).",
                exit_code=code,
            )

        remaining = self.list_upgradable()
        self._progress(on_progress, 1.0, "Actualización completada.")
        return UpdateCommandResult(
            success=True,
            message="Sistema actualizado correctamente.",
            packages=remaining,
            exit_code=0,
        )

    def autoremove(
        self,
        on_log: LogCallback | None = None,
        on_progress: ProgressCallback | None = None,
    ) -> UpdateCommandResult:
        """Elimina paquetes huérfanos mediante `apt-get autoremove -y`."""
        self._progress(on_progress, 0.2, "Solicitando autorización para limpiar paquetes huérfanos…")
        code, _output = self._run_helper("apt-autoremove", on_log=on_log)
        if code in (126, 127):
            return UpdateCommandResult(
                success=False,
                message="Autorización cancelada o pkexec no disponible.",
                exit_code=code,
            )
        if code != 0:
            return UpdateCommandResult(
                success=False,
                message=f"Error durante apt autoremove (código {code}).",
                exit_code=code,
            )

        self._progress(on_progress, 1.0, "Limpieza completada.")
        return UpdateCommandResult(
            success=True,
            message="Paquetes huérfanos eliminados correctamente.",
            exit_code=0,
        )
