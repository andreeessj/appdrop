"""Interfaz base y modelos tipados para los manejadores de paquetes."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from appdrop.core.registry import InstalledApp

LogCallback = Callable[[str], None]
ProgressCallback = Callable[[float, str], None]


class PackageFormat(str, Enum):
    """Formatos de paquete reconocidos por AppDrop."""

    APPIMAGE = "appimage"
    TAR_GZ = "tar.gz"
    TAR_XZ = "tar.xz"
    ZIP = "zip"
    DEB = "deb"
    SCRIPT = "script"
    UNKNOWN = "unknown"

    @property
    def label(self) -> str:
        """Etiqueta legible para la interfaz."""
        labels = {
            PackageFormat.APPIMAGE: "AppImage",
            PackageFormat.TAR_GZ: "TAR.GZ",
            PackageFormat.TAR_XZ: "TAR.XZ",
            PackageFormat.ZIP: "ZIP",
            PackageFormat.DEB: "DEB",
            PackageFormat.SCRIPT: "Script",
            PackageFormat.UNKNOWN: "Desconocido",
        }
        return labels[self]


class ArchiveKind(str, Enum):
    """Clasificación del contenido interno de un archivo comprimido."""

    NONE = "none"
    BINARY = "binary"
    INSTALL_SCRIPT = "install_script"
    SOURCE_CODE = "source_code"
    UNKNOWN = "unknown"


@dataclass
class PackageInfo:
    """Resultado del análisis de un archivo instalable."""

    source_path: Path
    name: str
    format: PackageFormat
    version: str = ""
    description: str = ""
    size_bytes: int = 0
    mime_type: str = ""
    requires_pkexec: bool = False
    requires_security_warning: bool = False
    install_destination: str = ""
    package_name: str = ""
    archive_kind: ArchiveKind = ArchiveKind.NONE
    detected_entries: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    script_preview: str = ""


@dataclass
class InstallResult:
    """Resultado de una operación de instalación o desinstalación."""

    success: bool
    message: str
    app_id: int | None = None
    exec_path: str = ""
    icon_path: str = ""
    desktop_file: str = ""
    installed_files: list[str] = field(default_factory=list)
    package_name: str = ""
    error: str = ""


class BaseHandler(ABC):
    """Contrato común para todos los manejadores de instalación."""

    @staticmethod
    def _log(on_log: LogCallback | None, message: str) -> None:
        if on_log is not None:
            on_log(message)

    @staticmethod
    def _progress(on_progress: ProgressCallback | None, fraction: float, status: str) -> None:
        if on_progress is not None:
            clamped = max(0.0, min(1.0, fraction))
            on_progress(clamped, status)

    @abstractmethod
    def analyze(self, file_path: Path) -> PackageInfo:
        """Analiza un archivo sin modificar el sistema."""

    @abstractmethod
    def install(
        self,
        info: PackageInfo,
        on_log: LogCallback | None = None,
        on_progress: ProgressCallback | None = None,
    ) -> InstallResult:
        """Instala el paquete analizado y lo registra en SQLite."""

    @abstractmethod
    def uninstall(
        self,
        record: InstalledApp,
        on_log: LogCallback | None = None,
        on_progress: ProgressCallback | None = None,
    ) -> InstallResult:
        """Desinstala una aplicación previamente registrada por AppDrop."""
