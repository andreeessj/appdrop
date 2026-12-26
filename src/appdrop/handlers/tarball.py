"""Manejador para paquetes comprimidos portables (.tar.gz, .tgz, .tar.xz, .zip)."""

from __future__ import annotations

import os
import re
import shlex
import shutil
import stat
import tarfile
import tempfile
import zipfile
from pathlib import Path

from appdrop.core.desktop_entry import (
    DEFAULT_DESKTOP_DIR,
    create_desktop_entry,
    parse_desktop_metadata,
    remove_desktop_entry,
    rewrite_desktop_entry,
    slugify,
)
from appdrop.core.detector import (
    _BUILD_HELPER_NAMES,
    _INSTALL_SCRIPT_NAMES,
    _NON_EXECUTABLE_EXTS,
    _SOURCE_EXTENSIONS,
    _SOURCE_MARKERS,
    detect_package,
)
from appdrop.core.registry import AppRegistry, InstalledApp
from appdrop.handlers.base import (
    ArchiveKind,
    BaseHandler,
    InstallResult,
    LogCallback,
    PackageFormat,
    PackageInfo,
    ProgressCallback,
)

DEFAULT_OPT_DIR = Path.home() / ".local" / "opt"
DEFAULT_BIN_DIR = Path.home() / ".local" / "bin"
DEFAULT_ICONS_DIR = Path.home() / ".local" / "share" / "icons" / "appdrop"


def _is_elf_file(path: Path) -> bool:
    try:
        with path.open("rb") as fh:
            return fh.read(4) == b"\x7fELF"
    except OSError:
        return False


def _is_shebang_script(path: Path) -> bool:
    try:
        with path.open("rb") as fh:
            return fh.read(2) == b"#!"
    except OSError:
        return False


def _validate_rel_path(raw_name: str) -> Path:
    cleaned = raw_name.replace("\\", "/")
    if cleaned.startswith("/") or re.match(r"^[a-zA-Z]:/", cleaned):
        raise ValueError(f"Ruta absoluta insegura en el archivo comprimido: {raw_name}")
    parts = [p for p in cleaned.split("/") if p not in ("", ".")]
    if ".." in parts:
        raise ValueError(f"Ruta con traversal ('..') rechazada: {raw_name}")
    return Path(*parts) if parts else Path()


_HELPER_BINARY_NAMES = {
    "chrome-sandbox",
    "chrome_crashpad_handler",
    "nacl_helper",
}


def _find_archive_top_dir(rel_paths: list[Path]) -> str | None:
    valid = [p for p in rel_paths if p.parts and p.parts[0] != "__MACOSX"]
    if not valid:
        return None
    roots = {p.parts[0] for p in valid}
    if len(roots) == 1 and any(len(p.parts) > 1 for p in valid):
        return next(iter(roots))
    return None


def _resolve_safe_symlink_target(
    dest_resolved: Path,
    link_path: Path,
    raw_target: str,
    archive_entries: set[Path],
    archive_top_dir: str | None,
) -> str:
    target_str = raw_target.strip().replace("\\", "/")
    if not target_str:
        raise ValueError(f"Enlace simbólico vacío rechazado: {link_path.name}")

    is_windows_abs = bool(re.match(r"^[a-zA-Z]:/", target_str))
    if not target_str.startswith("/") and not is_windows_abs:
        resolved = (link_path.parent / target_str).resolve()
        if not resolved.is_relative_to(dest_resolved):
            raise ValueError(
                f"Enlace fuera de destino rechazado: {link_path.name} -> {raw_target}"
            )
        return target_str

    # Caso real de CI (p.ej. Etcher): symlink absoluto que apunta a un archivo interno del mismo paquete
    if archive_top_dir and not is_windows_abs:
        marker = f"/{archive_top_dir}/"
        idx = target_str.find(marker)
        if idx != -1:
            subpath_str = target_str[idx + len(marker):]
            sub_rel = _validate_rel_path(subpath_str)
            candidate_rel = Path(archive_top_dir) / sub_rel
            if candidate_rel in archive_entries:
                candidate_abs = (dest_resolved / candidate_rel).resolve()
                if candidate_abs.is_relative_to(dest_resolved):
                    return os.path.relpath(candidate_abs, link_path.parent)

    raise ValueError(
        f"Enlace absoluto inseguro rechazado: {link_path.name} -> {raw_target}"
    )


def _safe_extract_tar(archive_path: Path, dest_dir: Path) -> None:
    dest_resolved = dest_dir.resolve()
    with tarfile.open(archive_path, mode="r:*") as tf:
        members = tf.getmembers()
        validated: list[tuple[tarfile.TarInfo, Path]] = []
        archive_entries: set[Path] = set()
        for member in members:
            rel = _validate_rel_path(member.name)
            if not rel.parts:
                continue
            target = (dest_resolved / rel).resolve()
            if not target.is_relative_to(dest_resolved):
                raise ValueError(f"Intento de escape fuera de destino: {member.name}")
            validated.append((member, rel))
            if member.isdir() or member.isreg():
                archive_entries.add(rel)

        archive_top_dir = _find_archive_top_dir([rel for _, rel in validated])

        # Validar todos los enlaces antes de extraer nada a disco
        resolved_symlinks: list[tuple[Path, str]] = []
        resolved_hardlinks: list[tuple[Path, Path]] = []
        for member, rel in validated:
            target = dest_resolved / rel
            if member.issym():
                safe_link = _resolve_safe_symlink_target(
                    dest_resolved=dest_resolved,
                    link_path=target,
                    raw_target=member.linkname,
                    archive_entries=archive_entries,
                    archive_top_dir=archive_top_dir,
                )
                resolved_symlinks.append((target, safe_link))
            elif member.islnk():
                link_rel = _validate_rel_path(member.linkname)
                link_src = (dest_resolved / link_rel).resolve()
                if not link_src.is_relative_to(dest_resolved):
                    raise ValueError(
                        f"Enlace duro fuera de destino rechazado: {member.name} -> {member.linkname}"
                    )
                resolved_hardlinks.append((target, link_src))

        # Pasada 1: directorios y archivos regulares
        for member, rel in validated:
            target = dest_resolved / rel
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif member.isreg():
                target.parent.mkdir(parents=True, exist_ok=True)
                extracted = tf.extractfile(member)
                if extracted is None:
                    continue
                with extracted, target.open("wb") as out_fh:
                    shutil.copyfileobj(extracted, out_fh)
                mode = member.mode & 0o777
                if mode:
                    target.chmod(mode)

        # Pasada 2: enlaces simbólicos y duros ya validados
        for target, safe_link in resolved_symlinks:
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists() or target.is_symlink():
                target.unlink()
            os.symlink(safe_link, target)

        for target, link_src in resolved_hardlinks:
            if link_src.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                if target.exists():
                    target.unlink()
                os.link(link_src, target)


def _safe_extract_zip(archive_path: Path, dest_dir: Path) -> None:
    dest_resolved = dest_dir.resolve()
    with zipfile.ZipFile(archive_path, mode="r") as zf:
        validated: list[tuple[zipfile.ZipInfo, Path, int, bool]] = []
        archive_entries: set[Path] = set()

        for info in zf.infolist():
            rel = _validate_rel_path(info.filename)
            if not rel.parts:
                continue
            target = (dest_resolved / rel).resolve()
            if not target.is_relative_to(dest_resolved):
                raise ValueError(f"Intento de escape fuera de destino: {info.filename}")

            is_unix = info.create_system == 3
            unix_mode = (info.external_attr >> 16) if is_unix else 0
            is_symlink = bool(unix_mode and stat.S_ISLNK(unix_mode))
            validated.append((info, rel, unix_mode, is_symlink))
            if not is_symlink:
                archive_entries.add(rel)

        archive_top_dir = _find_archive_top_dir([rel for _, rel, _, _ in validated])

        # Validar todos los symlinks antes de escribir archivos
        resolved_symlinks: list[tuple[Path, str]] = []
        for info, rel, _unix_mode, is_symlink in validated:
            if not is_symlink:
                continue
            target = dest_resolved / rel
            raw_link = zf.read(info).decode("utf-8", errors="replace")
            safe_link = _resolve_safe_symlink_target(
                dest_resolved=dest_resolved,
                link_path=target,
                raw_target=raw_link,
                archive_entries=archive_entries,
                archive_top_dir=archive_top_dir,
            )
            resolved_symlinks.append((target, safe_link))

        # Pasada 1: directorios y archivos regulares
        for info, rel, unix_mode, is_symlink in validated:
            if is_symlink:
                continue
            target = dest_resolved / rel
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src_fh, target.open("wb") as dst_fh:
                shutil.copyfileobj(src_fh, dst_fh)
            if unix_mode:
                perm = stat.S_IMODE(unix_mode)
                if perm:
                    target.chmod(perm)

        # Pasada 2: symlinks validados
        for target, safe_link in resolved_symlinks:
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists() or target.is_symlink():
                target.unlink()
            os.symlink(safe_link, target)


def _collapse_root(extract_dir: Path) -> Path:
    entries = [p for p in extract_dir.iterdir() if p.name != "__MACOSX"]
    if len(entries) == 1 and entries[0].is_dir():
        return entries[0]
    return extract_dir


def _find_main_executable(app_dir: Path, slug: str) -> Path | None:
    candidates: list[tuple[tuple[int, int, int, int], Path]] = []

    for item in app_dir.rglob("*"):
        if not item.is_file() or item.is_symlink():
            continue
        rel = item.relative_to(app_dir)
        depth = len(rel.parts)
        if depth > 3:
            continue

        base = item.name
        base_lower = base.lower()
        if base.startswith(".") or ".so." in base_lower:
            continue
        if base_lower in _BUILD_HELPER_NAMES or base_lower in _INSTALL_SCRIPT_NAMES:
            continue
        if base_lower in _HELPER_BINARY_NAMES:
            continue
        if base_lower in _SOURCE_MARKERS:
            continue
        ext = item.suffix.lower()
        if ext in _NON_EXECUTABLE_EXTS or ext in _SOURCE_EXTENSIONS:
            continue

        is_exec = bool(item.stat().st_mode & 0o111)
        is_elf = _is_elf_file(item)
        is_script = _is_shebang_script(item)
        if not (is_elf or is_script):
            continue
        if not is_exec and ext not in {".sh", ".run", ".appimage"}:
            continue

        in_bin = len(rel.parts) >= 2 and rel.parts[-2].lower() in {"bin", "sbin"}
        exact_name = 0 if slugify(item.stem) == slug else 1
        bin_rank = 0 if in_bin else (1 if depth == 1 else 2)
        type_rank = 0 if is_elf else 1
        score = (bin_rank, exact_name, type_rank, depth)
        candidates.append((score, item))

    if not candidates:
        return None
    candidates.sort(key=lambda pair: pair[0])
    return candidates[0][1]


def _find_package_desktop(app_dir: Path) -> Path | None:
    share_apps = app_dir / "share" / "applications"
    if share_apps.is_dir():
        desktops = sorted(p for p in share_apps.glob("*.desktop") if p.is_file())
        if desktops:
            return desktops[0]
    root_desktops = sorted(p for p in app_dir.glob("*.desktop") if p.is_file())
    if root_desktops:
        return root_desktops[0]
    nested: list[Path] = []
    for item in app_dir.rglob("*.desktop"):
        if not item.is_file():
            continue
        rel = item.relative_to(app_dir)
        if len(rel.parts) <= 4:
            nested.append(item)
    if nested:
        nested.sort(key=lambda p: (len(p.relative_to(app_dir).parts), p.name))
        return nested[0]
    return None


def _is_electron_app(app_dir: Path) -> bool:
    """Detecta aplicaciones basadas en Electron/Chromium empaquetadas en espacio de usuario."""
    markers = (
        app_dir / "chrome-sandbox",
        app_dir / "resources" / "app.asar",
        app_dir / "libffmpeg.so",
        app_dir / "v8_context_snapshot.bin",
    )
    return any(marker.exists() for marker in markers)


def _create_electron_wrapper(launcher_path: Path, target_dir: Path, main_exec: Path) -> Path:
    """Crea un wrapper en `~/.local/bin/` que fija el cwd y pasa `--no-sandbox` sin duplicarlo."""
    script = (
        "#!/usr/bin/env bash\n"
        f"cd {shlex.quote(str(target_dir))} || exit 1\n"
        "for arg in \"$@\"; do\n"
        "    if [[ \"$arg\" == \"--no-sandbox\" ]]; then\n"
        f"        exec {shlex.quote(str(main_exec))} \"$@\"\n"
        "    fi\n"
        "done\n"
        f"exec {shlex.quote(str(main_exec))} --no-sandbox \"$@\"\n"
    )
    launcher_path.write_text(script, encoding="utf-8")
    launcher_path.chmod(0o755)
    return launcher_path


def _find_package_icon(app_dir: Path, icon_hint: str = "") -> Path | None:
    hint_stem = Path(icon_hint).stem.lower() if icon_hint else ""
    ext_order = {".svg": 0, ".png": 1, ".ico": 2}
    candidates: list[tuple[tuple[int, int, int, int], Path]] = []
    for item in app_dir.rglob("*"):
        if not item.is_file():
            continue
        rel = item.relative_to(app_dir)
        if len(rel.parts) > 7:
            continue
        ext = item.suffix.lower()
        if ext not in ext_order:
            continue
        rel_parts_lower = [part.lower() for part in rel.parts[:-1]]
        in_common_dir = any(p in {"icons", "pixmaps", "resources"} for p in rel_parts_lower)
        stem_lower = item.stem.lower()
        hint_rank = 0 if (hint_stem and stem_lower == hint_stem) else 1
        dir_rank = 0 if in_common_dir else (1 if "icon" in item.name.lower() else 2)
        ext_rank = ext_order[ext]
        try:
            size_rank = -item.stat().st_size if ext in {".png", ".ico"} else 0
        except OSError:
            size_rank = 0
        candidates.append(((hint_rank, dir_rank, ext_rank, size_rank), item))

    if not candidates:
        return None
    candidates.sort(key=lambda pair: pair[0])
    return candidates[0][1]


class TarballHandler(BaseHandler):
    """Instala archivos `.tar.gz`, `.tgz`, `.tar.xz` y `.zip` en `~/.local/opt/`."""

    def __init__(
        self,
        registry: AppRegistry,
        opt_dir: Path | None = None,
        bin_dir: Path | None = None,
        desktop_dir: Path | None = None,
        icons_dir: Path | None = None,
    ) -> None:
        self.registry = registry
        self.opt_dir = Path(opt_dir) if opt_dir else DEFAULT_OPT_DIR
        self.bin_dir = Path(bin_dir) if bin_dir else DEFAULT_BIN_DIR
        self.desktop_dir = Path(desktop_dir) if desktop_dir else DEFAULT_DESKTOP_DIR
        self.icons_dir = Path(icons_dir) if icons_dir else DEFAULT_ICONS_DIR

    def analyze(self, file_path: Path) -> PackageInfo:
        info = detect_package(file_path)
        slug = slugify(info.name)
        info.install_destination = str(self.opt_dir / slug)
        return info

    def install(
        self,
        info: PackageInfo,
        on_log: LogCallback | None = None,
        on_progress: ProgressCallback | None = None,
    ) -> InstallResult:
        if info.archive_kind == ArchiveKind.SOURCE_CODE:
            msg = (
                "Este archivo contiene código fuente sin binarios precompilados. "
                "AppDrop no compila código automáticamente; busca una versión Linux precompilada (.AppImage, .deb o binario portable)."
            )
            self._log(on_log, msg)
            return InstallResult(success=False, message=msg, error="source_code_archive")

        slug = slugify(info.name)
        target_dir = self.opt_dir / slug
        created_paths: list[str] = []

        try:
            self._progress(on_progress, 0.15, "Extrayendo archivo comprimido de forma segura…")
            self.opt_dir.mkdir(parents=True, exist_ok=True)
            self.bin_dir.mkdir(parents=True, exist_ok=True)
            self.desktop_dir.mkdir(parents=True, exist_ok=True)

            with tempfile.TemporaryDirectory(prefix="appdrop-extract-") as tmp_dir:
                extract_tmp = Path(tmp_dir)
                self._log(on_log, f"Extrayendo {info.source_path.name}…")
                if info.format in (PackageFormat.TAR_GZ, PackageFormat.TAR_XZ):
                    _safe_extract_tar(info.source_path, extract_tmp)
                elif info.format == PackageFormat.ZIP:
                    _safe_extract_zip(info.source_path, extract_tmp)
                else:
                    return InstallResult(
                        success=False,
                        message=f"Formato comprimido no soportado: {info.format.value}",
                        error="unsupported_archive",
                    )

                source_root = _collapse_root(extract_tmp)
                if target_dir.exists():
                    shutil.rmtree(target_dir)
                shutil.move(str(source_root), str(target_dir))
                created_paths.append(str(target_dir))
                self._log(on_log, f"Archivos instalados en: {target_dir}")

            self._progress(on_progress, 0.6, "Buscando binario ejecutable principal…")
            main_exec = _find_main_executable(target_dir, slug)
            if main_exec is None:
                shutil.rmtree(target_dir, ignore_errors=True)
                msg = (
                    "No se encontró un binario o lanzador ejecutable precompilado dentro del paquete. "
                    "Si contiene código fuente, requiere compilación manual."
                )
                self._log(on_log, msg)
                return InstallResult(success=False, message=msg, error="no_executable_found")

            current_mode = main_exec.stat().st_mode
            main_exec.chmod(current_mode | 0o755)
            self._log(on_log, f"Ejecutable detectado: {main_exec}")

            symlink_path = self.bin_dir / slug
            if symlink_path.exists() or symlink_path.is_symlink():
                symlink_path.unlink()

            is_electron = _is_electron_app(target_dir)
            working_dir = ""
            if is_electron:
                _create_electron_wrapper(symlink_path, target_dir, main_exec)
                exec_cmd = f'"{symlink_path}" --no-sandbox'
                working_dir = str(target_dir)
                self._log(
                    on_log,
                    "App Electron/Chromium detectada: se creó wrapper con --no-sandbox y Path= en el lanzador.",
                )
            else:
                os.symlink(main_exec, symlink_path)
                exec_cmd = f'"{symlink_path}"'
                self._log(on_log, f"Enlace simbólico creado: {symlink_path} → {main_exec}")
            created_paths.append(str(symlink_path))

            self._progress(on_progress, 0.8, "Configurando ícono y lanzador .desktop…")
            display_name = info.name
            icon_hint = ""
            embedded_desktop = _find_package_desktop(target_dir)
            if embedded_desktop is not None:
                meta = parse_desktop_metadata(embedded_desktop)
                if meta.get("Name"):
                    display_name = meta["Name"]
                icon_hint = meta.get("Icon", "")
                self._log(on_log, f"Archivo .desktop incluido detectado: {embedded_desktop}")

            icon_path_str = ""
            found_icon = _find_package_icon(target_dir, icon_hint=icon_hint)
            if found_icon is not None:
                self.icons_dir.mkdir(parents=True, exist_ok=True)
                target_icon = self.icons_dir / f"{slug}{found_icon.suffix.lower()}"
                shutil.copy2(found_icon, target_icon)
                icon_path_str = str(target_icon)
                created_paths.append(icon_path_str)
                self._log(on_log, f"Ícono copiado a: {icon_path_str}")
            else:
                self._log(
                    on_log,
                    "No se encontró archivo de ícono en el paquete; se usará el ícono genérico del sistema.",
                )

            target_desktop = self.desktop_dir / f"appdrop-{slug}.desktop"
            if embedded_desktop is not None:
                desktop_path = rewrite_desktop_entry(
                    source_desktop=embedded_desktop,
                    target_desktop=target_desktop,
                    exec_cmd=exec_cmd,
                    icon_path=icon_path_str or None,
                    fallback_name=display_name,
                    refresh_cache=True,
                    working_dir=working_dir,
                )
            else:
                desktop_path = create_desktop_entry(
                    name=display_name,
                    exec_cmd=exec_cmd,
                    icon_path=icon_path_str,
                    comment=info.description or f"{display_name} (paquete portable)",
                    desktop_dir=self.desktop_dir,
                    filename_slug=slug,
                    refresh_cache=True,
                    working_dir=working_dir,
                )
            created_paths.append(str(desktop_path))
            self._log(on_log, f"Lanzador creado: {desktop_path}")

            app_record = InstalledApp(
                id=None,
                name=display_name,
                format=info.format.value,
                version=info.version,
                exec_path=exec_cmd,
                icon_path=icon_path_str,
                desktop_file=str(desktop_path),
                installed_files=created_paths,
            )
            app_id = self.registry.add_app(app_record)
            self._progress(on_progress, 1.0, f"{display_name} instalado correctamente.")
            return InstallResult(
                success=True,
                message=f"{display_name} se instaló en ~/.local/opt/{slug}.",
                app_id=app_id,
                exec_path=exec_cmd,
                icon_path=icon_path_str,
                desktop_file=str(desktop_path),
                installed_files=created_paths,
            )
        except Exception as exc:
            if target_dir.exists():
                shutil.rmtree(target_dir, ignore_errors=True)
            self._log(on_log, f"Error instalando archivo comprimido: {exc}")
            return InstallResult(
                success=False,
                message="No se pudo instalar el archivo comprimido.",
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
            opt_resolved = self.opt_dir.resolve()

            if record.desktop_file:
                if remove_desktop_entry(record.desktop_file, refresh_cache=True):
                    removed.append(record.desktop_file)
                    self._log(on_log, f"Lanzador eliminado: {record.desktop_file}")

            self._progress(on_progress, 0.4, f"Eliminando ícono y accesos de {record.name}…")
            if record.icon_path:
                icon = Path(record.icon_path)
                if icon.exists() or icon.is_symlink():
                    icon.unlink()
                    removed.append(record.icon_path)
                    self._log(on_log, f"Ícono eliminado: {record.icon_path}")

            # Eliminar symlinks y archivos individuales antes de las carpetas
            for raw_path in record.installed_files:
                if raw_path in removed:
                    continue
                path = Path(raw_path)
                if not path.exists() and not path.is_symlink():
                    continue
                if path.is_symlink() or path.is_file():
                    path.unlink()
                    removed.append(raw_path)
                    self._log(on_log, f"Eliminado: {raw_path}")

            self._progress(on_progress, 0.65, f"Eliminando carpeta de {record.name}…")
            for raw_path in record.installed_files:
                if raw_path in removed:
                    continue
                path = Path(raw_path)
                if not path.exists() or not path.is_dir():
                    continue
                resolved = path.resolve()
                if opt_resolved in resolved.parents:
                    shutil.rmtree(resolved)
                    removed.append(raw_path)
                    self._log(on_log, f"Carpeta eliminada: {raw_path}")
                else:
                    self._log(on_log, f"Carpeta fuera de {self.opt_dir} omitida por seguridad: {raw_path}")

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
            self._log(on_log, f"Error desinstalando paquete comprimido: {exc}")
            return InstallResult(
                success=False,
                message=f"Error al desinstalar {record.name}.",
                error=str(exc),
            )
