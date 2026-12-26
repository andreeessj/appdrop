"""Utilidades para crear, reescribir y eliminar lanzadores .desktop."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

DEFAULT_DESKTOP_DIR = Path.home() / ".local" / "share" / "applications"


def slugify(text: str) -> str:
    """Convierte un nombre de aplicación en un identificador seguro para archivos/carpetas."""
    normalized = re.sub(r"[^a-zA-Z0-9]+", "-", text.strip().lower()).strip("-")
    return normalized or "app"


def update_desktop_database(applications_dir: Path | str | None = None) -> bool:
    """Refresca la caché del menú de aplicaciones con `update-desktop-database`."""
    binary = shutil.which("update-desktop-database")
    if not binary:
        return False
    target = Path(applications_dir) if applications_dir is not None else DEFAULT_DESKTOP_DIR
    if not target.exists():
        return False
    try:
        result = subprocess.run(
            [binary, str(target)],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        return result.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def create_desktop_entry(
    name: str,
    exec_cmd: str,
    icon_path: str = "",
    comment: str = "",
    categories: str = "Utility;",
    terminal: bool = False,
    desktop_dir: Path | None = None,
    filename_slug: str | None = None,
    refresh_cache: bool = True,
    working_dir: str = "",
) -> Path:
    """Genera un archivo `.desktop` estándar en el espacio de usuario."""
    target_dir = Path(desktop_dir) if desktop_dir is not None else DEFAULT_DESKTOP_DIR
    target_dir.mkdir(parents=True, exist_ok=True)

    slug = slugify(filename_slug or name)
    desktop_path = target_dir / f"appdrop-{slug}.desktop"

    lines = [
        "[Desktop Entry]",
        "Type=Application",
        "Version=1.0",
        f"Name={name}",
        f"Comment={comment or f'{name} (instalado con AppDrop)'}",
        f"Exec={exec_cmd}",
    ]
    if working_dir:
        lines.append(f"Path={working_dir}")
    lines.extend([
        f"Icon={icon_path or 'application-x-executable'}",
        f"Terminal={'true' if terminal else 'false'}",
        f"Categories={categories if categories.endswith(';') else categories + ';'}",
        "X-AppDrop-Managed=true",
        "",
    ])
    desktop_path.write_text("\n".join(lines), encoding="utf-8")
    desktop_path.chmod(0o755)

    if refresh_cache:
        update_desktop_database(target_dir)
    return desktop_path


def rewrite_desktop_entry(
    source_desktop: Path,
    target_desktop: Path,
    exec_cmd: str,
    icon_path: str | None = None,
    fallback_name: str = "",
    refresh_cache: bool = True,
    working_dir: str = "",
) -> Path:
    """Reescribe un `.desktop` existente preservando metadatos y traducciones."""
    raw_lines = source_desktop.read_text(encoding="utf-8", errors="replace").splitlines()
    target_desktop.parent.mkdir(parents=True, exist_ok=True)

    out_lines: list[str] = []
    in_desktop_entry = False
    saw_desktop_entry = False
    replaced_exec = False
    replaced_icon = False
    replaced_path = False
    saw_name = False
    saw_managed = False

    for line in raw_lines:
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            if in_desktop_entry:
                if not replaced_exec:
                    out_lines.append(f"Exec={exec_cmd}")
                    replaced_exec = True
                if working_dir and not replaced_path:
                    out_lines.append(f"Path={working_dir}")
                    replaced_path = True
                if icon_path is not None and not replaced_icon:
                    out_lines.append(f"Icon={icon_path}")
                    replaced_icon = True
                if not saw_name and fallback_name:
                    out_lines.append(f"Name={fallback_name}")
                    saw_name = True
                if not saw_managed:
                    out_lines.append("X-AppDrop-Managed=true")
                    saw_managed = True
            in_desktop_entry = stripped == "[Desktop Entry]"
            if in_desktop_entry:
                saw_desktop_entry = True
            out_lines.append(line)
            continue

        if in_desktop_entry:
            if stripped.startswith("TryExec="):
                continue
            if stripped.startswith("Exec="):
                if not replaced_exec:
                    out_lines.append(f"Exec={exec_cmd}")
                    replaced_exec = True
                continue
            if stripped.startswith("Path=") and working_dir:
                if not replaced_path:
                    out_lines.append(f"Path={working_dir}")
                    replaced_path = True
                continue
            if stripped.startswith("Icon=") and icon_path is not None:
                if not replaced_icon:
                    out_lines.append(f"Icon={icon_path}")
                    replaced_icon = True
                continue
            if stripped.startswith("Name="):
                saw_name = True
            if stripped.startswith("X-AppDrop-Managed="):
                out_lines.append("X-AppDrop-Managed=true")
                saw_managed = True
                continue

        out_lines.append(line)

    if not saw_desktop_entry:
        return create_desktop_entry(
            name=fallback_name or target_desktop.stem,
            exec_cmd=exec_cmd,
            icon_path=icon_path or "",
            desktop_dir=target_desktop.parent,
            filename_slug=target_desktop.stem.removeprefix("appdrop-"),
            refresh_cache=refresh_cache,
            working_dir=working_dir,
        )

    if in_desktop_entry:
        if not replaced_exec:
            out_lines.append(f"Exec={exec_cmd}")
        if working_dir and not replaced_path:
            out_lines.append(f"Path={working_dir}")
        if icon_path is not None and not replaced_icon:
            out_lines.append(f"Icon={icon_path}")
        if not saw_name and fallback_name:
            out_lines.append(f"Name={fallback_name}")
        if not saw_managed:
            out_lines.append("X-AppDrop-Managed=true")

    target_desktop.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    target_desktop.chmod(0o755)

    if refresh_cache:
        update_desktop_database(target_desktop.parent)
    return target_desktop


def remove_desktop_entry(desktop_file: Path | str, refresh_cache: bool = True) -> bool:
    """Elimina un archivo `.desktop` y actualiza la caché de escritorio."""
    if not desktop_file:
        return False
    path = Path(desktop_file)
    existed = path.exists() or path.is_symlink()
    if existed:
        path.unlink()
    if refresh_cache:
        update_desktop_database(path.parent)
    return existed


def parse_desktop_metadata(desktop_file: Path) -> dict[str, str]:
    """Lee campos clave simples de la sección `[Desktop Entry]` de un `.desktop`."""
    data: dict[str, str] = {}
    in_entry = False
    try:
        content = desktop_file.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return data

    for line in content.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("[") and stripped.endswith("]"):
            in_entry = stripped == "[Desktop Entry]"
            continue
        if in_entry and "=" in stripped:
            key, val = stripped.split("=", 1)
            data[key.strip()] = val.strip()
    return data
