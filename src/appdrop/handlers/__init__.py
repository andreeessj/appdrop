"""Manejadores de instalación y desinstalación por formato."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from appdrop.handlers.base import (
    ArchiveKind,
    BaseHandler,
    InstallResult,
    PackageFormat,
    PackageInfo,
)

if TYPE_CHECKING:
    from appdrop.core.registry import AppRegistry, InstalledApp


def get_handler_for_format(fmt: PackageFormat, registry: AppRegistry) -> BaseHandler | None:
    """Devuelve la instancia de manejador adecuada para un `PackageFormat`."""
    if fmt == PackageFormat.APPIMAGE:
        from appdrop.handlers.appimage import AppImageHandler

        return AppImageHandler(registry)
    if fmt in (PackageFormat.TAR_GZ, PackageFormat.TAR_XZ, PackageFormat.ZIP):
        from appdrop.handlers.tarball import TarballHandler

        return TarballHandler(registry)
    if fmt == PackageFormat.DEB:
        from appdrop.handlers.deb import DebHandler

        return DebHandler(registry)
    if fmt == PackageFormat.SCRIPT:
        from appdrop.handlers.script import ScriptHandler

        return ScriptHandler(registry)
    return None


def get_handler_for_app(record: InstalledApp, registry: AppRegistry) -> BaseHandler | None:
    """Devuelve el manejador correspondiente a una aplicación registrada."""
    fmt_str = (record.format or "").lower()
    if fmt_str == PackageFormat.APPIMAGE.value:
        from appdrop.handlers.appimage import AppImageHandler

        return AppImageHandler(registry)
    if fmt_str in (
        PackageFormat.TAR_GZ.value,
        PackageFormat.TAR_XZ.value,
        PackageFormat.ZIP.value,
    ):
        from appdrop.handlers.tarball import TarballHandler

        return TarballHandler(registry)
    if fmt_str == PackageFormat.DEB.value:
        from appdrop.handlers.deb import DebHandler

        return DebHandler(registry)
    if fmt_str == PackageFormat.SCRIPT.value:
        from appdrop.handlers.script import ScriptHandler

        return ScriptHandler(registry)
    return None


def __getattr__(name: str) -> Any:
    """Carga diferida de manejadores para evitar importaciones circulares."""
    if name == "AppImageHandler":
        from appdrop.handlers.appimage import AppImageHandler

        return AppImageHandler
    if name == "TarballHandler":
        from appdrop.handlers.tarball import TarballHandler

        return TarballHandler
    if name == "DebHandler":
        from appdrop.handlers.deb import DebHandler

        return DebHandler
    if name == "ScriptHandler":
        from appdrop.handlers.script import ScriptHandler

        return ScriptHandler
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "AppImageHandler",
    "ArchiveKind",
    "BaseHandler",
    "DebHandler",
    "InstallResult",
    "PackageFormat",
    "PackageInfo",
    "ScriptHandler",
    "TarballHandler",
    "get_handler_for_app",
    "get_handler_for_format",
]
