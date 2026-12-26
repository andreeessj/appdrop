"""Detector seguro de formatos, magic bytes y contenido de archivos."""

from __future__ import annotations

import os
import posixpath
import re
import stat
import subprocess
import tarfile
import zipfile
from pathlib import Path

from appdrop.handlers.base import ArchiveKind, PackageFormat, PackageInfo

_ARCHIVE_FORMATS = {
    PackageFormat.TAR_GZ,
    PackageFormat.TAR_XZ,
    PackageFormat.ZIP,
}

_SOURCE_MARKERS = {
    "makefile",
    "gnumakefile",
    "cmakelists.txt",
    "meson.build",
    "cargo.toml",
    "configure.ac",
    "configure.in",
    "setup.py",
    "pyproject.toml",
    "build.gradle",
    "pom.xml",
    "package.json",
}

_SOURCE_EXTENSIONS = {
    ".c",
    ".cc",
    ".cpp",
    ".cxx",
    ".h",
    ".hpp",
    ".rs",
    ".go",
    ".java",
}

_BUILD_HELPER_NAMES = {
    "configure",
    "autogen.sh",
    "config.sub",
    "config.guess",
    "install-sh",
    "depcomp",
    "missing",
    "compile",
    "ltmain.sh",
    "mkinstalldirs",
    "bootstrap",
    "bootstrap.sh",
}

_INSTALL_SCRIPT_NAMES = {
    "install.sh",
    "setup.sh",
    "installer.sh",
    "install",
}

_NON_EXECUTABLE_EXTS = {
    ".txt",
    ".md",
    ".rst",
    ".json",
    ".xml",
    ".yml",
    ".yaml",
    ".toml",
    ".ini",
    ".cfg",
    ".conf",
    ".png",
    ".svg",
    ".jpg",
    ".jpeg",
    ".ico",
    ".icns",
    ".webp",
    ".gif",
    ".desktop",
    ".so",
    ".a",
    ".o",
    ".la",
    ".pc",
    ".h",
    ".hpp",
    ".c",
    ".cc",
    ".cpp",
    ".py",
    ".pyc",
    ".po",
    ".mo",
    ".1",
    ".2",
    ".3",
    ".html",
    ".css",
    ".js",
    ".map",
    ".pdf",
    ".license",
    ".pak",
    ".dat",
    ".asar",
    ".bin",
}

_IGNORED_TOKENS = {
    "x86_64",
    "x86-64",
    "amd64",
    "arm64",
    "aarch64",
    "armhf",
    "armv7l",
    "i386",
    "i686",
    "x64",
    "x86",
    "linux",
    "gnu",
    "ubuntu",
    "debian",
    "linux64",
    "linux32",
    "portable",
    "release",
    "stable",
    "beta",
    "alpha",
    "appimage",
    "installer",
    "setup",
    "bin",
}

_VERSION_RE = re.compile(
    r"(?:^|[-_\s.])v?(\d+(?:\.\d+)+(?:[-.]?(?:alpha|beta|rc|pre|post)\d*)?)(?=$|[-_\s.])",
    re.IGNORECASE,
)

_KNOWN_SUFFIXES = (
    ".tar.gz",
    ".tgz",
    ".tar.xz",
    ".txz",
    ".zip",
    ".appimage",
    ".deb",
    ".sh",
    ".run",
)


def _c_env() -> dict[str, str]:
    env = os.environ.copy()
    env["LC_ALL"] = "C"
    return env


def _read_magic(path: Path, length: int = 32) -> bytes:
    try:
        with path.open("rb") as fh:
            return fh.read(length)
    except OSError:
        return b""


def _is_appimage_magic(magic: bytes) -> bool:
    return (
        len(magic) >= 11
        and magic[:4] == b"\x7fELF"
        and magic[8:11] in (b"AI\x01", b"AI\x02")
    )


def _is_gzip_magic(magic: bytes) -> bool:
    return magic.startswith(b"\x1f\x8b")


def _is_xz_magic(magic: bytes) -> bool:
    return magic.startswith(b"\xfd7zXZ\x00")


def _is_zip_magic(magic: bytes) -> bool:
    return magic.startswith((b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"))


def _is_ar_magic(magic: bytes) -> bool:
    return magic.startswith(b"!<arch>\n")


def detect_mime_type(path: Path) -> str:
    """Devuelve el MIME type del archivo usando `file -L --mime-type -b`."""
    try:
        result = subprocess.run(
            ["file", "-L", "--mime-type", "-b", str(path)],
            capture_output=True,
            text=True,
            env=_c_env(),
            timeout=10,
            check=False,
        )
        if result.returncode == 0:
            return result.stdout.strip().lower()
    except (OSError, subprocess.SubprocessError):
        return ""
    return ""


def detect_format(path: Path, mime_type: str = "") -> PackageFormat:
    """Combina extensión, magic bytes y salida de `file` para determinar el formato."""
    name_lower = path.name.lower()
    mime = mime_type.lower().strip()
    magic = _read_magic(path)

    if name_lower.endswith(".appimage") or mime in {
        "application/vnd.appimage",
        "application/x-iso9660-appimage",
    } or _is_appimage_magic(magic):
        return PackageFormat.APPIMAGE

    if name_lower.endswith(".deb") or mime in {
        "application/vnd.debian.binary-package",
        "application/x-deb",
        "application/x-debian-package",
    }:
        return PackageFormat.DEB

    if _is_ar_magic(magic) and (name_lower.endswith(".deb") or mime == "application/x-archive"):
        return PackageFormat.DEB

    if name_lower.endswith((".tar.gz", ".tgz")):
        return PackageFormat.TAR_GZ

    if name_lower.endswith((".tar.xz", ".txz")):
        return PackageFormat.TAR_XZ

    if name_lower.endswith(".zip"):
        return PackageFormat.ZIP

    if name_lower.endswith((".sh", ".run")):
        return PackageFormat.SCRIPT

    # Respaldo por MIME / magic bytes cuando el archivo no tiene extensión clara
    if mime in {"application/gzip", "application/x-gzip", "application/x-compressed-tar"} or _is_gzip_magic(magic):
        return PackageFormat.TAR_GZ

    if mime in {"application/x-xz", "application/x-xz-compressed-tar"} or _is_xz_magic(magic):
        return PackageFormat.TAR_XZ

    if mime in {"application/zip", "application/x-zip-compressed"} or _is_zip_magic(magic):
        return PackageFormat.ZIP

    if mime in {"text/x-shellscript", "application/x-shellscript"} or magic.startswith(b"#!"):
        return PackageFormat.SCRIPT

    return PackageFormat.UNKNOWN


def _normalize_member_path(raw_name: str) -> tuple[str, bool]:
    """Normaliza la ruta interna de un archivo comprimido y detecta path traversal."""
    cleaned = raw_name.replace("\\", "/")
    if cleaned.startswith("/") or re.match(r"^[a-zA-Z]:/", cleaned):
        return cleaned, True

    parts = [p for p in cleaned.split("/") if p not in ("", ".")]
    if ".." in parts:
        return cleaned, True

    normalized = posixpath.normpath("/".join(parts)) if parts else ""
    if normalized == ".." or normalized.startswith("../"):
        return cleaned, True
    return normalized, False


def _strip_single_root(entries: list[str]) -> list[str]:
    """Si todas las entradas comparten una única carpeta raíz, devuelve rutas relativas a ella."""
    valid = [e for e in entries if e and not e.startswith("__MACOSX")]
    if not valid:
        return []
    first_segments = {e.split("/", 1)[0] for e in valid}
    if len(first_segments) == 1 and any("/" in e for e in valid):
        root = next(iter(first_segments)) + "/"
        return [e[len(root):] for e in valid if e.startswith(root) and e != root.rstrip("/")]
    return valid


def _is_candidate_binary(rel_path: str, is_executable: bool, is_file: bool) -> bool:
    if not is_file or not rel_path:
        return False
    parts = rel_path.split("/")
    basename = parts[-1]
    base_lower = basename.lower()

    if base_lower in _BUILD_HELPER_NAMES or base_lower in _INSTALL_SCRIPT_NAMES:
        return False
    if base_lower in _SOURCE_MARKERS:
        return False
    if basename.startswith(".") or ".so." in base_lower:
        return False

    ext = Path(basename).suffix.lower()
    if ext in _NON_EXECUTABLE_EXTS or ext in _SOURCE_EXTENSIONS:
        return False

    depth = len(parts)
    in_bin_dir = len(parts) >= 2 and parts[-2].lower() in {"bin", "sbin"}
    if not (is_executable or ext in {".sh", ".appimage"}):
        return False
    return depth == 1 or in_bin_dir or depth == 2


def inspect_archive(
    path: Path,
    fmt: PackageFormat,
) -> tuple[ArchiveKind, list[str], list[str]]:
    """Inspecciona el índice de un comprimido sin extraerlo a disco."""
    warnings: list[str] = []
    raw_entries: list[tuple[str, bool, bool]] = []  # (norm_path, is_file, is_exec)
    unsafe_found = False

    try:
        if fmt in (PackageFormat.TAR_GZ, PackageFormat.TAR_XZ):
            with tarfile.open(path, mode="r:*") as tf:
                for member in tf.getmembers():
                    norm, unsafe = _normalize_member_path(member.name)
                    if unsafe:
                        unsafe_found = True
                        continue
                    if not norm:
                        continue
                    if member.issym() or member.islnk():
                        link_norm, link_unsafe = _normalize_member_path(member.linkname)
                        if link_unsafe and not member.issym():
                            unsafe_found = True
                        elif member.issym() and (
                            member.linkname.startswith("/") or ".." in Path(link_norm).parts
                        ):
                            warnings.append(
                                f"Enlace simbólico externo detectado en el archivo: {norm} -> {member.linkname}"
                            )
                    is_exec = bool(member.mode & 0o111)
                    raw_entries.append((norm, member.isfile(), is_exec))
        elif fmt == PackageFormat.ZIP:
            with zipfile.ZipFile(path, mode="r") as zf:
                for info in zf.infolist():
                    norm, unsafe = _normalize_member_path(info.filename)
                    if unsafe:
                        unsafe_found = True
                        continue
                    if not norm:
                        continue
                    is_dir = info.is_dir()
                    unix_mode = info.external_attr >> 16
                    if unix_mode:
                        is_exec = bool(unix_mode & 0o111) and not stat.S_ISDIR(unix_mode)
                    else:
                        ext = Path(norm).suffix.lower()
                        is_exec = ext in {".sh", ".run", ".appimage"}
                    raw_entries.append((norm, not is_dir, is_exec))
        else:
            return ArchiveKind.NONE, [], []
    except (tarfile.TarError, zipfile.BadZipFile, OSError, EOFError) as exc:
        return ArchiveKind.UNKNOWN, [], [f"No se pudo leer el índice del archivo: {exc}"]

    if unsafe_found:
        warnings.append(
            "El archivo contiene rutas inseguras ('..' o rutas absolutas) y será rechazado al extraer."
        )

    all_paths = [p for p, _, _ in raw_entries]
    stripped_paths = _strip_single_root(all_paths)
    if len(stripped_paths) == len([p for p in all_paths if p and not p.startswith("__MACOSX")]):
        # Construir mapa de raíz única para evaluar niveles relativos
        valid_raw = [(p, f, e) for p, f, e in raw_entries if p and not p.startswith("__MACOSX")]
        first_segments = {p.split("/", 1)[0] for p, _, _ in valid_raw}
        if len(first_segments) == 1 and any("/" in p for p, _, _ in valid_raw):
            prefix = next(iter(first_segments)) + "/"
            entries = [(p[len(prefix):], f, e) for p, f, e in valid_raw if p.startswith(prefix)]
        else:
            entries = valid_raw
    else:
        entries = raw_entries

    detected_binaries: list[str] = []
    detected_install_scripts: list[str] = []
    has_source_marker = False
    source_file_count = 0

    for rel, is_file, is_exec in entries:
        if not is_file:
            continue
        parts = rel.split("/")
        base_lower = parts[-1].lower()
        ext = Path(base_lower).suffix

        if len(parts) <= 2 and base_lower in _SOURCE_MARKERS:
            has_source_marker = True
        if ext in _SOURCE_EXTENSIONS:
            source_file_count += 1

        if len(parts) <= 2 and base_lower in _INSTALL_SCRIPT_NAMES:
            detected_install_scripts.append(rel)

        if _is_candidate_binary(rel, is_exec, is_file):
            detected_binaries.append(rel)

    detected_binaries.sort(key=lambda p: (0 if "bin/" in p else 1, p.count("/"), len(p)))
    detected_install_scripts.sort(key=lambda p: (p.count("/"), len(p)))

    if detected_binaries:
        return ArchiveKind.BINARY, detected_binaries[:10], warnings

    if detected_install_scripts:
        return ArchiveKind.INSTALL_SCRIPT, detected_install_scripts[:10], warnings

    if has_source_marker or source_file_count >= 2:
        warnings.append(
            "El archivo parece contener código fuente sin binarios precompilados (requiere compilación manual)."
        )
        return ArchiveKind.SOURCE_CODE, [], warnings

    sample = [p for p, is_file, _ in entries if is_file][:10]
    return ArchiveKind.UNKNOWN, sample, warnings


def infer_name_and_version(filename: str) -> tuple[str, str]:
    """Infiere un nombre legible y una versión opcional desde el nombre de archivo."""
    stem = filename
    lower = stem.lower()
    for suffix in _KNOWN_SUFFIXES:
        if lower.endswith(suffix):
            stem = stem[: -len(suffix)]
            break
    else:
        stem = Path(filename).stem

    version = ""
    match = _VERSION_RE.search(stem)
    if match:
        version = match.group(1)
        # Mantener solo la parte anterior a la versión cuando sea razonable
        prefix = stem[: match.start()].strip(" -_.")
        if prefix:
            stem = prefix

    # Eliminar tokens compuestos con guion bajo (p.ej. x86_64) antes de dividir
    stem = re.sub(r"(?:^|[-_\s.])x86[-_]64(?=$|[-_\s.])", " ", stem, flags=re.IGNORECASE)

    tokens = re.split(r"[-_\s.]+", stem)
    cleaned_tokens: list[str] = []
    for tok in tokens:
        if not tok:
            continue
        if tok.lower() in _IGNORED_TOKENS:
            continue
        if re.fullmatch(r"r\d+", tok.lower()) and cleaned_tokens:
            continue
        cleaned_tokens.append(tok)

    if not cleaned_tokens:
        cleaned_tokens = [tok for tok in tokens if tok]

    name_parts = []
    for tok in cleaned_tokens:
        if tok.isupper() or any(ch.isupper() for ch in tok[1:]):
            name_parts.append(tok)
        else:
            name_parts.append(tok.capitalize())

    display_name = " ".join(name_parts).strip() or filename
    return display_name, version


def read_script_preview(path: Path, max_lines: int = 40, max_bytes: int = 4096) -> str:
    """Lee de forma segura las primeras líneas de un script para vista previa."""
    try:
        with path.open("rb") as fh:
            chunk = fh.read(max_bytes)
    except OSError:
        return ""

    if b"\x00" in chunk[:512]:
        return "[Instalador binario ejecutable: no es texto plano]"

    text = chunk.decode("utf-8", errors="replace")
    lines = text.splitlines()
    preview = "\n".join(lines[:max_lines])
    if len(lines) > max_lines:
        preview += f"\n… ({len(lines) - max_lines} líneas adicionales omitidas)"
    return preview


def _read_deb_metadata(path: Path) -> tuple[str, str, str]:
    """Extrae Package, Version y Description de un .deb mediante dpkg-deb."""
    try:
        result = subprocess.run(
            ["dpkg-deb", "-f", str(path), "Package", "Version", "Description"],
            capture_output=True,
            text=True,
            env=_c_env(),
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return "", "", ""

    if result.returncode != 0:
        return "", "", ""

    fields: dict[str, str] = {}
    current_key = ""
    for line in result.stdout.splitlines():
        if line.startswith((" ", "\t")) and current_key:
            fields[current_key] += "\n" + line.strip()
        elif ":" in line:
            key, val = line.split(":", 1)
            current_key = key.strip().lower()
            fields[current_key] = val.strip()

    return (
        fields.get("package", ""),
        fields.get("version", ""),
        fields.get("description", ""),
    )


def detect_package(file_path: Path | str) -> PackageInfo:
    """Analiza un archivo descargado y devuelve un `PackageInfo` completo."""
    path = Path(file_path).expanduser().resolve()
    if not path.exists():
        raise FileNotFoundError(f"El archivo no existe: {path}")
    if not path.is_file():
        raise ValueError(f"La ruta no corresponde a un archivo regular: {path}")

    size_bytes = path.stat().st_size
    mime_type = detect_mime_type(path)
    fmt = detect_format(path, mime_type)
    inferred_name, inferred_version = infer_name_and_version(path.name)

    info = PackageInfo(
        source_path=path,
        name=inferred_name,
        format=fmt,
        version=inferred_version,
        size_bytes=size_bytes,
        mime_type=mime_type,
    )

    if fmt == PackageFormat.APPIMAGE:
        info.install_destination = str(Path.home() / "Applications" / path.name)
    elif fmt in _ARCHIVE_FORMATS:
        archive_kind, entries, warnings = inspect_archive(path, fmt)
        info.archive_kind = archive_kind
        info.detected_entries = entries
        info.warnings.extend(warnings)
        slug = re.sub(r"[^a-z0-9]+", "-", inferred_name.lower()).strip("-") or "app"
        info.install_destination = str(Path.home() / ".local" / "opt" / slug)
        if archive_kind == ArchiveKind.INSTALL_SCRIPT:
            info.requires_security_warning = True
            info.warnings.append(
                "El paquete incluye un script de instalación que se ejecutará en tu equipo."
            )
    elif fmt == PackageFormat.DEB:
        info.requires_pkexec = True
        info.install_destination = "Sistema (/usr via APT + Polkit)"
        pkg_name, version, description = _read_deb_metadata(path)
        if pkg_name:
            info.package_name = pkg_name
            info.name = pkg_name
        if version:
            info.version = version
        if description:
            info.description = description
    elif fmt == PackageFormat.SCRIPT:
        info.requires_security_warning = True
        info.install_destination = f"Ejecución directa desde {path.parent}"
        info.script_preview = read_script_preview(path)
        info.warnings.append(
            "Los scripts (.sh / .run) pueden modificar archivos del sistema. Revisa su contenido antes de ejecutarlos."
        )
    else:
        info.warnings.append(
            "Formato no reconocido o no compatible con instalación automática."
        )

    return info
