"""Pruebas unitarias para el detector de paquetes y archivos."""

from __future__ import annotations

import io
import tarfile
import zipfile
from pathlib import Path

from appdrop.core.detector import detect_package, infer_name_and_version
from appdrop.handlers.base import ArchiveKind, PackageFormat


def _add_bytes_to_tar(tf: tarfile.TarFile, name: str, data: bytes, mode: int = 0o644) -> None:
    info = tarfile.TarInfo(name=name)
    info.size = len(data)
    info.mode = mode
    tf.addfile(info, io.BytesIO(data))


def test_infer_name_and_version() -> None:
    assert infer_name_and_version("Obsidian-1.7.4-x86_64.AppImage") == ("Obsidian", "1.7.4")
    assert infer_name_and_version("my-cool-app_v2.1.0_linux_amd64.tar.gz") == ("My Cool App", "2.1.0")
    assert infer_name_and_version("firefox-130.0.tar.xz") == ("Firefox", "130.0")
    assert infer_name_and_version("nvim-linux-x86_64.tar.gz") == ("Nvim", "")
    assert infer_name_and_version("helper-script.sh") == ("Helper Script", "")


def test_detect_appimage_by_extension_and_magic(tmp_path: Path) -> None:
    app = tmp_path / "SampleApp-1.2.3-x86_64.AppImage"
    app.write_bytes(b"\x7fELF\x02\x01\x01\x00AI\x02" + b"\x00" * 64)

    info = detect_package(app)
    assert info.format == PackageFormat.APPIMAGE
    assert info.name == "SampleApp"
    assert info.version == "1.2.3"
    assert info.requires_pkexec is False
    assert info.requires_security_warning is False


def test_detect_appimage_magic_without_extension(tmp_path: Path) -> None:
    app = tmp_path / "mystery-binary"
    app.write_bytes(b"\x7fELF\x02\x01\x01\x00AI\x02" + b"\x00" * 64)

    info = detect_package(app)
    assert info.format == PackageFormat.APPIMAGE


def test_detect_tar_gz_binary(tmp_path: Path) -> None:
    archive = tmp_path / "cooltool-0.9.0-linux.tar.gz"
    with tarfile.open(archive, "w:gz") as tf:
        _add_bytes_to_tar(tf, "cooltool/bin/cooltool", b"#!/bin/sh\necho ok\n", mode=0o755)
        _add_bytes_to_tar(tf, "cooltool/README.md", b"hello\n", mode=0o644)

    info = detect_package(archive)
    assert info.format == PackageFormat.TAR_GZ
    assert info.archive_kind == ArchiveKind.BINARY
    assert "bin/cooltool" in info.detected_entries
    assert info.requires_pkexec is False


def test_detect_tar_gz_source_code(tmp_path: Path) -> None:
    archive = tmp_path / "srcpkg-1.0.tar.gz"
    with tarfile.open(archive, "w:gz") as tf:
        _add_bytes_to_tar(tf, "srcpkg-1.0/CMakeLists.txt", b"project(srcpkg)\n", mode=0o644)
        _add_bytes_to_tar(tf, "srcpkg-1.0/src/main.c", b"int main() { return 0; }\n", mode=0o644)
        _add_bytes_to_tar(tf, "srcpkg-1.0/configure", b"#!/bin/sh\n", mode=0o755)

    info = detect_package(archive)
    assert info.format == PackageFormat.TAR_GZ
    assert info.archive_kind == ArchiveKind.SOURCE_CODE
    assert info.warnings


def test_detect_tar_xz_install_script(tmp_path: Path) -> None:
    archive = tmp_path / "customapp-3.0.tar.xz"
    with tarfile.open(archive, "w:xz") as tf:
        _add_bytes_to_tar(tf, "customapp/install.sh", b"#!/bin/bash\necho installing\n", mode=0o755)
        _add_bytes_to_tar(tf, "customapp/data.txt", b"data\n", mode=0o644)

    info = detect_package(archive)
    assert info.format == PackageFormat.TAR_XZ
    assert info.archive_kind == ArchiveKind.INSTALL_SCRIPT
    assert info.requires_security_warning is True


def test_detect_zip_binary(tmp_path: Path) -> None:
    archive = tmp_path / "zipapp-4.2.1.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zi = zipfile.ZipInfo("zipapp/zipapp")
        zi.external_attr = (0o100755) << 16
        zf.writestr(zi, b"#!/bin/sh\necho zip\n")

    info = detect_package(archive)
    assert info.format == PackageFormat.ZIP
    assert info.archive_kind == ArchiveKind.BINARY
    assert "zipapp" in info.detected_entries


def test_detect_deb_package_flag(tmp_path: Path) -> None:
    deb = tmp_path / "dummy-app_1.0.0_amd64.deb"
    deb.write_bytes(b"!<arch>\ndebian-binary   0           0     0     644     4         `\n2.0\n")

    info = detect_package(deb)
    assert info.format == PackageFormat.DEB
    assert info.requires_pkexec is True


def test_detect_script_sets_warning_and_preview(tmp_path: Path) -> None:
    script = tmp_path / "setup-tool.sh"
    script.write_text("#!/usr/bin/env bash\necho 'hola mundo'\n", encoding="utf-8")

    info = detect_package(script)
    assert info.format == PackageFormat.SCRIPT
    assert info.requires_security_warning is True
    assert "hola mundo" in info.script_preview


def test_detect_unknown_and_missing(tmp_path: Path) -> None:
    note = tmp_path / "notas.txt"
    note.write_text("solo texto\n", encoding="utf-8")
    info = detect_package(note)
    assert info.format == PackageFormat.UNKNOWN
    assert info.warnings

    missing = tmp_path / "no-existe.AppImage"
    try:
        detect_package(missing)
    except FileNotFoundError:
        pass
    else:
        raise AssertionError("Debió lanzar FileNotFoundError")
