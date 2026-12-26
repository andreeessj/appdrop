"""Manejador de integración y desinstalación para archivos .AppImage."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from appdrop.core.desktop_entry import (
    DEFAULT_DESKTOP_DIR,
    create_desktop_entry,
    parse_desktop_metadata,
    remove_desktop_entry,
    rewrite_desktop_entry,
    slugify,
)
from appdrop.core.detector import detect_package
from appdrop.core.registry import AppRegistry, InstalledApp
from appdrop.handlers.base import (
    BaseHandler,
    InstallResult,
    LogCallback,
    PackageInfo,
    ProgressCallback,
)

DEFAULT_APPLICATIONS_DIR = Path.home() / "Applications"
DEFAULT_ICONS_DIR = Path.home() / ".local" / "share" / "icons" / "appdrop"

_FUSE_ERROR_MARKERS = (
    "libfuse",
    "fuse",
    "dlopen",
    "fusermount",
    "appimage require",
    "cannot mount appimage",
)


def _is_fuse_error(output: str) -> bool:
    low = output.lower()
    return any(marker in low for marker in _FUSE_ERROR_MARKERS)


def _find_extracted_desktop(squashfs_root: Path) -> Path | None:
    root_desktops = sorted(squashfs_root.glob("*.desktop"))
    if root_desktops:
        return root_desktops[0]
    nested = sorted(squashfs_root.rglob("*.desktop"))
    if nested:
        return nested[0]
    return None


def _find_extracted_icon(squashfs_root: Path, icon_hint: str = "") -> Path | None:
    allowed_exts = {".svg", ".png", ".xpm", ".ico"}

    if icon_hint:
        hint_path = Path(icon_hint)
        candidates = [
            squashfs_root / f"{icon_hint}.svg",
            squashfs_root / f"{icon_hint}.png",
            squashfs_root / hint_path.name,
            squashfs_root / f"{hint_path.stem}.svg",
            squashfs_root / f"{hint_path.stem}.png",
        ]
        for candidate in candidates:
            if candidate.is_file() or (candidate.is_symlink() and candidate.resolve().is_file()):
                resolved = candidate.resolve()
                if resolved.suffix.lower() in allowed_exts and squashfs_root.resolve() in resolved.parents:
                    return resolved

    dir_icon = squashfs_root / ".DirIcon"
    if dir_icon.exists() or dir_icon.is_symlink():
        try:
            resolved = dir_icon.resolve(strict=True)
            if resolved.is_file() and squashfs_root.resolve() in resolved.parents:
                return resolved
        except OSError:
            pass

    svg_icons: list[Path] = []
    png_icons: list[Path] = []
    for item in squashfs_root.rglob("*"):
        try:
            if not item.is_file():
                continue
            ext = item.suffix.lower()
            if ext == ".svg":
                svg_icons.append(item)
            elif ext == ".png":
                png_icons.append(item)
        except OSError:
            continue

    if svg_icons:
        svg_icons.sort(key=lambda p: (len(p.parts), len(p.name)))
        return svg_icons[0]
    if png_icons:
        png_icons.sort(key=lambda p: p.stat().st_size, reverse=True)
        return png_icons[0]
    return None


class AppImageHandler(BaseHandler):
    """Instala archivos `.AppImage` en espacio de usuario con integración de escritorio."""

    def __init__(
        self,
        registry: AppRegistry,
        applications_dir: Path | None = None,
        desktop_dir: Path | None = None,
        icons_dir: Path | None = None,
    ) -> None:
        self.registry = registry
        self.applications_dir = Path(applications_dir) if applications_dir else DEFAULT_APPLICATIONS_DIR
        self.desktop_dir = Path(desktop_dir) if desktop_dir else DEFAULT_DESKTOP_DIR
        self.icons_dir = Path(icons_dir) if icons_dir else DEFAULT_ICONS_DIR

    def analyze(self, file_path: Path) -> PackageInfo:
        info = detect_package(file_path)
        info.install_destination = str(self.applications_dir / info.source_path.name)
        return info

    def _safe_copy_icon(self, source_icon: Path, slug: str) -> Path | None:
        self.icons_dir.mkdir(parents=True, exist_ok=True)
        ext = source_icon.suffix.lower()
        if ext not in {".svg", ".png", ".xpm", ".ico"}:
            ext = ".png"
        target = self.icons_dir / f"{slug}{ext}"
        shutil.copy2(source_icon, target)
        return target

    def install(
        self,
        info: PackageInfo,
        on_log: LogCallback | None = None,
        on_progress: ProgressCallback | None = None,
    ) -> InstallResult:
        try:
            self._progress(on_progress, 0.1, "Preparando carpeta ~/Applications…")
            self.applications_dir.mkdir(parents=True, exist_ok=True)
            self.desktop_dir.mkdir(parents=True, exist_ok=True)
            self.icons_dir.mkdir(parents=True, exist_ok=True)

            dest_path = self.applications_dir / info.source_path.name
            self._log(on_log, f"Copiando {info.source_path} → {dest_path}")
            if info.source_path.resolve() != dest_path.resolve():
                shutil.copy2(info.source_path, dest_path)
            dest_path.chmod(0o755)

            installed_files = [str(dest_path)]
            needs_extract_and_run = False
            icon_path_str = ""
            desktop_path: Path | None = None
            display_name = info.name
            slug = slugify(info.name)

            self._progress(on_progress, 0.4, "Extrayendo metadatos e ícono…")
            with tempfile.TemporaryDirectory(prefix="appdrop-appimage-") as tmp_dir:
                tmp_path = Path(tmp_dir)
                env = os.environ.copy()
                env["LC_ALL"] = "C"

                self._log(on_log, f"Ejecutando: {dest_path} --appimage-extract")
                extract_proc = subprocess.run(
                    [str(dest_path), "--appimage-extract"],
                    cwd=tmp_path,
                    capture_output=True,
                    text=True,
                    env=env,
                    timeout=180,
                    check=False,
                )
                combined = (extract_proc.stdout + "\n" + extract_proc.stderr).strip()
                if combined:
                    for line in combined.splitlines()[-20:]:
                        self._log(on_log, line)

                if extract_proc.returncode != 0 and _is_fuse_error(combined):
                    self._log(
                        on_log,
                        "FUSE/libfuse2 no disponible; reintentando con APPIMAGE_EXTRACT_AND_RUN=1…",
                    )
                    needs_extract_and_run = True
                    fallback_env = env.copy()
                    fallback_env["APPIMAGE_EXTRACT_AND_RUN"] = "1"
                    extract_proc = subprocess.run(
                        [str(dest_path), "--appimage-extract"],
                        cwd=tmp_path,
                        capture_output=True,
                        text=True,
                        env=fallback_env,
                        timeout=180,
                        check=False,
                    )
                    combined2 = (extract_proc.stdout + "\n" + extract_proc.stderr).strip()
                    if combined2:
                        for line in combined2.splitlines()[-20:]:
                            self._log(on_log, line)
                elif extract_proc.returncode != 0:
                    self._log(
                        on_log,
                        f"Aviso: --appimage-extract terminó con código {extract_proc.returncode}. "
                        "Se generará un lanzador .desktop estándar.",
                    )

                squashfs_root = tmp_path / "squashfs-root"
                extracted_desktop: Path | None = None
                icon_hint = ""
                if squashfs_root.is_dir():
                    extracted_desktop = _find_extracted_desktop(squashfs_root)
                    if extracted_desktop is not None:
                        meta = parse_desktop_metadata(extracted_desktop)
                        if meta.get("Name"):
                            display_name = meta["Name"]
                            slug = slugify(display_name)
                        icon_hint = meta.get("Icon", "")
                        self._log(on_log, f"Archivo .desktop detectado: {extracted_desktop.name}")

                    extracted_icon = _find_extracted_icon(squashfs_root, icon_hint)
                    if extracted_icon is not None:
                        copied_icon = self._safe_copy_icon(extracted_icon, slug)
                        if copied_icon is not None:
                            icon_path_str = str(copied_icon)
                            installed_files.append(icon_path_str)
                            self._log(on_log, f"Ícono instalado en: {icon_path_str}")

                self._progress(on_progress, 0.8, "Creando lanzador en el menú de aplicaciones…")
                exec_cmd = (
                    f'env APPIMAGE_EXTRACT_AND_RUN=1 "{dest_path}"'
                    if needs_extract_and_run
                    else f'"{dest_path}"'
                )
                target_desktop = self.desktop_dir / f"appdrop-{slug}.desktop"
                if extracted_desktop is not None:
                    desktop_path = rewrite_desktop_entry(
                        source_desktop=extracted_desktop,
                        target_desktop=target_desktop,
                        exec_cmd=exec_cmd,
                        icon_path=icon_path_str or None,
                        fallback_name=display_name,
                        refresh_cache=True,
                    )
                else:
                    desktop_path = create_desktop_entry(
                        name=display_name,
                        exec_cmd=exec_cmd,
                        icon_path=icon_path_str,
                        comment=info.description or f"{display_name} (AppImage)",
                        desktop_dir=self.desktop_dir,
                        filename_slug=slug,
                        refresh_cache=True,
                    )
                installed_files.append(str(desktop_path))
                self._log(on_log, f"Lanzador creado: {desktop_path}")

            app_record = InstalledApp(
                id=None,
                name=display_name,
                format="appimage",
                version=info.version,
                exec_path=exec_cmd,
                icon_path=icon_path_str,
                desktop_file=str(desktop_path) if desktop_path else "",
                installed_files=installed_files,
            )
            app_id = self.registry.add_app(app_record)
            self._progress(on_progress, 1.0, f"{display_name} instalado correctamente.")
            return InstallResult(
                success=True,
                message=f"{display_name} se instaló correctamente en ~/Applications.",
                app_id=app_id,
                exec_path=exec_cmd,
                icon_path=icon_path_str,
                desktop_file=str(desktop_path) if desktop_path else "",
                installed_files=installed_files,
            )
        except Exception as exc:
            self._log(on_log, f"Error instalando AppImage: {exc}")
            return InstallResult(
                success=False,
                message="No se pudo instalar la AppImage.",
                error=str(exc),
            )

    def uninstall(
        self,
        record: InstalledApp,
        on_log: LogCallback | None = None,
        on_progress: ProgressCallback | None = None,
    ) -> InstallResult:
        try:
            self._progress(on_progress, 0.15, f"Eliminando lanzador de {record.name}…")
            removed: list[str] = []
            forbidden = {Path("/").resolve(), Path.home().resolve()}

            if record.desktop_file:
                if remove_desktop_entry(record.desktop_file, refresh_cache=True):
                    removed.append(record.desktop_file)
                    self._log(on_log, f"Lanzador eliminado: {record.desktop_file}")

            self._progress(on_progress, 0.5, f"Eliminando archivos e ícono de {record.name}…")
            if record.icon_path:
                icon = Path(record.icon_path)
                if icon.exists() or icon.is_symlink():
                    icon.unlink()
                    removed.append(record.icon_path)
                    self._log(on_log, f"Ícono eliminado: {record.icon_path}")

            for raw_path in record.installed_files:
                path = Path(raw_path)
                if str(path) in removed:
                    continue
                if not path.exists() and not path.is_symlink():
                    continue
                resolved = path.resolve() if not path.is_symlink() else path.parent.resolve()
                if resolved in forbidden:
                    self._log(on_log, f"Ruta protegida omitida: {raw_path}")
                    continue
                if path.is_dir() and not path.is_symlink():
                    shutil.rmtree(path)
                else:
                    path.unlink()
                removed.append(raw_path)
                self._log(on_log, f"Eliminado: {raw_path}")

            self._progress(on_progress, 0.85, "Actualizando registro…")
            if record.id is not None:
                self.registry.delete_app(record.id)

            self._progress(on_progress, 1.0, f"{record.name} desinstalado.")
            return InstallResult(
                success=True,
                message=f"{record.name} se desinstaló correctamente.",
                installed_files=removed,
            )
        except Exception as exc:
            self._log(on_log, f"Error desinstalando AppImage: {exc}")
            return InstallResult(
                success=False,
                message=f"Error al desinstalar {record.name}.",
                error=str(exc),
            )
