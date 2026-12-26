"""Pruebas de ciclo completo para TarballHandler (.tar.gz y .zip)."""

from __future__ import annotations

import io
import os
import tarfile
import zipfile
from pathlib import Path

from appdrop.core.desktop_entry import parse_desktop_metadata
from appdrop.core.registry import AppRegistry, InstalledApp
from appdrop.handlers.base import ArchiveKind
from appdrop.handlers.tarball import TarballHandler


def _add_bytes_to_tar(tf: tarfile.TarFile, name: str, data: bytes, mode: int = 0o644) -> None:
    info = tarfile.TarInfo(name=name)
    info.size = len(data)
    info.mode = mode
    tf.addfile(info, io.BytesIO(data))


def test_tarball_full_install_and_uninstall_cycle(tmp_path: Path) -> None:
    archive = tmp_path / "DemoApp-2.1.0-linux-x86_64.tar.gz"
    with tarfile.open(archive, "w:gz") as tf:
        _add_bytes_to_tar(
            tf,
            "DemoApp-2.1.0/bin/demoapp",
            b"#!/bin/sh\necho DemoApp Running\n",
            mode=0o755,
        )
        _add_bytes_to_tar(
            tf,
            "DemoApp-2.1.0/share/icons/demoapp.svg",
            b'<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64"></svg>',
            mode=0o644,
        )

    reg = AppRegistry(":memory:")
    try:
        opt_dir = tmp_path / "opt"
        bin_dir = tmp_path / "bin"
        desktop_dir = tmp_path / "applications"
        icons_dir = tmp_path / "icons"

        handler = TarballHandler(
            registry=reg,
            opt_dir=opt_dir,
            bin_dir=bin_dir,
            desktop_dir=desktop_dir,
            icons_dir=icons_dir,
        )

        info = handler.analyze(archive)
        assert info.archive_kind == ArchiveKind.BINARY
        assert info.name == "DemoApp"

        logs: list[str] = []
        progress_steps: list[float] = []
        result = handler.install(
            info,
            on_log=logs.append,
            on_progress=lambda frac, _msg: progress_steps.append(frac),
        )
        assert result.success is True, result.error
        assert result.app_id is not None
        assert logs
        assert progress_steps and progress_steps[-1] == 1.0

        install_folder = opt_dir / "demoapp"
        symlink = bin_dir / "demoapp"
        icon = icons_dir / "demoapp.svg"
        desktop = desktop_dir / "appdrop-demoapp.desktop"

        assert install_folder.is_dir()
        assert (install_folder / "bin" / "demoapp").is_file()
        assert os.access(install_folder / "bin" / "demoapp", os.X_OK)
        assert symlink.is_symlink()
        assert symlink.resolve() == (install_folder / "bin" / "demoapp").resolve()
        assert icon.is_file()
        assert desktop.is_file()

        stored = reg.get_app(result.app_id)
        assert stored is not None
        assert stored.name == "DemoApp"
        assert str(install_folder) in stored.installed_files
        assert str(symlink) in stored.installed_files
        assert str(desktop) in stored.installed_files

        uninstall_res = handler.uninstall(stored, on_log=logs.append)
        assert uninstall_res.success is True, uninstall_res.error
        assert not install_folder.exists()
        assert not symlink.exists() and not symlink.is_symlink()
        assert not icon.exists()
        assert not desktop.exists()
        assert reg.get_app(result.app_id) is None
    finally:
        reg.close()


def test_zip_preserves_executable_bit(tmp_path: Path) -> None:
    archive = tmp_path / "ZipTool-1.0.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zi = zipfile.ZipInfo("ziptool/ziptool")
        zi.external_attr = (0o100755) << 16
        zf.writestr(zi, b"#!/bin/sh\necho zip ok\n")

    reg = AppRegistry(":memory:")
    try:
        handler = TarballHandler(
            registry=reg,
            opt_dir=tmp_path / "opt",
            bin_dir=tmp_path / "bin",
            desktop_dir=tmp_path / "applications",
            icons_dir=tmp_path / "icons",
        )
        info = handler.analyze(archive)
        result = handler.install(info)
        assert result.success is True, result.error
        extracted_bin = tmp_path / "opt" / "ziptool" / "ziptool"
        assert os.access(extracted_bin, os.X_OK)
    finally:
        reg.close()


def test_tarball_rejects_source_code_archive(tmp_path: Path) -> None:
    archive = tmp_path / "my-lib-1.0.tar.gz"
    with tarfile.open(archive, "w:gz") as tf:
        _add_bytes_to_tar(tf, "my-lib/Makefile", b"all:\n\techo build\n", mode=0o644)
        _add_bytes_to_tar(tf, "my-lib/main.c", b"int main(){return 0;}\n", mode=0o644)

    reg = AppRegistry(":memory:")
    try:
        opt_dir = tmp_path / "opt"
        handler = TarballHandler(
            registry=reg,
            opt_dir=opt_dir,
            bin_dir=tmp_path / "bin",
            desktop_dir=tmp_path / "applications",
            icons_dir=tmp_path / "icons",
        )
        info = handler.analyze(archive)
        assert info.archive_kind == ArchiveKind.SOURCE_CODE

        result = handler.install(info)
        assert result.success is False
        assert "código fuente" in result.message.lower()
        assert not (opt_dir / "my-lib").exists()
        assert reg.list_apps() == []
    finally:
        reg.close()


def _add_zip_file(zf: zipfile.ZipFile, name: str, data: bytes, mode: int = 0o100644) -> None:
    zi = zipfile.ZipInfo(name)
    zi.create_system = 3
    zi.external_attr = mode << 16
    zf.writestr(zi, data)


def _add_zip_symlink(zf: zipfile.ZipFile, name: str, target: str) -> None:
    zi = zipfile.ZipInfo(name)
    zi.create_system = 3
    zi.external_attr = 0o120777 << 16
    zf.writestr(zi, target.encode("utf-8"))


def test_zip_valid_relative_symlink(tmp_path: Path) -> None:
    archive = tmp_path / "RelApp-1.0.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        _add_zip_file(zf, "app/bin/real-app", b"#!/bin/sh\necho ok\n", mode=0o100755)
        _add_zip_symlink(zf, "app/my-app", "bin/real-app")
        _add_zip_symlink(zf, "app/my-app-dot", "./bin/real-app")

    reg = AppRegistry(":memory:")
    try:
        opt_dir = tmp_path / "opt"
        handler = TarballHandler(
            registry=reg,
            opt_dir=opt_dir,
            bin_dir=tmp_path / "bin",
            desktop_dir=tmp_path / "applications",
            icons_dir=tmp_path / "icons",
        )
        info = handler.analyze(archive)
        result = handler.install(info)
        assert result.success is True, result.error

        link1 = opt_dir / "relapp" / "my-app"
        link2 = opt_dir / "relapp" / "my-app-dot"
        assert link1.is_symlink()
        assert os.readlink(link1) == "bin/real-app"
        assert link1.resolve() == (opt_dir / "relapp" / "bin" / "real-app").resolve()
        assert link2.is_symlink()
        assert os.readlink(link2) == "./bin/real-app"
    finally:
        reg.close()


def test_zip_ci_absolute_symlink_rewritten_safely(tmp_path: Path) -> None:
    archive = tmp_path / "Etcher-linux-x64-2.1.12.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        # El symlink aparece ANTES del binario real, como ocurre en el zip real de Etcher
        _add_zip_symlink(
            zf,
            "Etcher-linux-x64/balenaEtcher",
            "/home/runner/work/etcher/etcher/out/Etcher-linux-x64/etcher",
        )
        _add_zip_file(zf, "Etcher-linux-x64/chrome-sandbox", b"\x7fELF\x02\x01\x01\x00", mode=0o100755)
        _add_zip_file(zf, "Etcher-linux-x64/etcher", b"\x7fELF\x02\x01\x01\x00", mode=0o100755)

    reg = AppRegistry(":memory:")
    try:
        opt_dir = tmp_path / "opt"
        bin_dir = tmp_path / "bin"
        handler = TarballHandler(
            registry=reg,
            opt_dir=opt_dir,
            bin_dir=bin_dir,
            desktop_dir=tmp_path / "applications",
            icons_dir=tmp_path / "icons",
        )
        info = handler.analyze(archive)
        result = handler.install(info)
        assert result.success is True, result.error

        symlink = opt_dir / "etcher" / "balenaEtcher"
        assert symlink.is_symlink()
        assert os.readlink(symlink) == "etcher"
        wrapper = bin_dir / "etcher"
        assert wrapper.is_file() and not wrapper.is_symlink()
        wrapper_text = wrapper.read_text(encoding="utf-8")
        assert str(opt_dir / "etcher" / "etcher") in wrapper_text
        assert "chrome-sandbox" not in wrapper_text
        assert "--no-sandbox" in wrapper_text
    finally:
        reg.close()


def test_zip_rejects_malicious_symlinks(tmp_path: Path) -> None:
    cases = [
        ("evil-rel.zip", "../../etc/passwd"),
        ("evil-abs.zip", "/etc/passwd"),
    ]
    for filename, bad_target in cases:
        archive = tmp_path / filename
        with zipfile.ZipFile(archive, "w") as zf:
            _add_zip_file(zf, "app/bin/app", b"#!/bin/sh\necho ok\n", mode=0o100755)
            _add_zip_symlink(zf, "app/leak", bad_target)

        reg = AppRegistry(":memory:")
        try:
            opt_dir = tmp_path / f"opt-{archive.stem}"
            handler = TarballHandler(
                registry=reg,
                opt_dir=opt_dir,
                bin_dir=tmp_path / f"bin-{archive.stem}",
                desktop_dir=tmp_path / f"apps-{archive.stem}",
                icons_dir=tmp_path / f"icons-{archive.stem}",
            )
            info = handler.analyze(archive)
            result = handler.install(info)
            assert result.success is False, f"Debió rechazar symlink malicioso: {bad_target}"
            assert not opt_dir.exists() or not any(opt_dir.iterdir())
        finally:
            reg.close()


def test_tarball_preserves_embedded_desktop_and_deep_icon(tmp_path: Path) -> None:
    archive = tmp_path / "miapp-linux-x86_64.tar.gz"
    desktop_content = (
        "[Desktop Entry]\n"
        "Name=MiApp Terminal\n"
        "Comment=Editor en terminal\n"
        "TryExec=miapp\n"
        "Exec=miapp %F\n"
        "Terminal=true\n"
        "Type=Application\n"
        "Icon=miapp\n"
        "Categories=Utility;TextEditor;ConsoleOnly;\n"
        "MimeType=text/plain;\n"
    ).encode("utf-8")
    with tarfile.open(archive, "w:gz") as tf:
        _add_bytes_to_tar(tf, "miapp-linux-x86_64/bin/miapp", b"#!/bin/sh\necho hi\n", mode=0o755)
        _add_bytes_to_tar(
            tf,
            "miapp-linux-x86_64/share/applications/miapp.desktop",
            desktop_content,
            mode=0o644,
        )
        _add_bytes_to_tar(
            tf,
            "miapp-linux-x86_64/share/icons/hicolor/128x128/apps/miapp.png",
            b"\x89PNG\r\n\x1a\n" + b"\x00" * 32,
            mode=0o644,
        )

    reg = AppRegistry(":memory:")
    try:
        opt_dir = tmp_path / "opt"
        bin_dir = tmp_path / "bin"
        desktop_dir = tmp_path / "applications"
        icons_dir = tmp_path / "icons"
        handler = TarballHandler(
            registry=reg,
            opt_dir=opt_dir,
            bin_dir=bin_dir,
            desktop_dir=desktop_dir,
            icons_dir=icons_dir,
        )
        info = handler.analyze(archive)
        result = handler.install(info)
        assert result.success is True, result.error

        desktop = Path(result.desktop_file)
        assert desktop.is_file()
        meta = parse_desktop_metadata(desktop)
        assert meta["Name"] == "MiApp Terminal"
        assert meta["Terminal"] == "true"
        assert meta["Categories"] == "Utility;TextEditor;ConsoleOnly;"
        assert meta["Comment"] == "Editor en terminal"
        assert meta["MimeType"] == "text/plain;"
        assert "TryExec" not in meta
        assert meta["Exec"] == f'"{bin_dir / "miapp"}"'
        assert meta["Icon"] == str(icons_dir / "miapp.png")
        assert (icons_dir / "miapp.png").is_file()
    finally:
        reg.close()


def test_apps_view_launch_prefers_gio_for_desktop_file(tmp_path: Path) -> None:
    from appdrop.ui.apps_view import resolve_launch_commands

    desktop = tmp_path / "appdrop-miapp.desktop"
    desktop.write_text("[Desktop Entry]\nName=MiApp\n", encoding="utf-8")

    app = InstalledApp(
        id=1,
        name="MiApp",
        format="tar.gz",
        exec_path='"/home/u/.local/bin/miapp"',
        desktop_file=str(desktop),
    )
    assert resolve_launch_commands(app, gio_bin="/usr/bin/gio") == [
        ["/usr/bin/gio", "launch", str(desktop)],
        ["/home/u/.local/bin/miapp"],
    ]
    assert resolve_launch_commands(app, gio_bin="") == [
        ["/home/u/.local/bin/miapp"],
    ]

    app_no_desktop = InstalledApp(
        id=2,
        name="SoloBin",
        format="appimage",
        exec_path='"/home/u/Applications/Solo.AppImage"',
        desktop_file="",
    )
    assert resolve_launch_commands(app_no_desktop, gio_bin="/usr/bin/gio") == [
        ["/home/u/Applications/Solo.AppImage"],
    ]


def test_electron_package_adds_no_sandbox_and_path(tmp_path: Path) -> None:
    archive = tmp_path / "MyElectron-1.0.0-linux-x64.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        _add_zip_file(zf, "MyElectron-linux-x64/myapp", b"\x7fELF\x02\x01\x01\x00", mode=0o100755)
        _add_zip_file(zf, "MyElectron-linux-x64/chrome-sandbox", b"\x7fELF\x02\x01\x01\x00", mode=0o100755)
        _add_zip_file(zf, "MyElectron-linux-x64/resources/app.asar", b"asar-data", mode=0o100644)
        _add_zip_file(
            zf,
            "MyElectron-linux-x64/resources/icon.png",
            b"\x89PNG\r\n\x1a\n" + b"\x00" * 32,
            mode=0o100644,
        )

    reg = AppRegistry(":memory:")
    try:
        opt_dir = tmp_path / "opt"
        bin_dir = tmp_path / "bin"
        desktop_dir = tmp_path / "applications"
        icons_dir = tmp_path / "icons"
        handler = TarballHandler(
            registry=reg,
            opt_dir=opt_dir,
            bin_dir=bin_dir,
            desktop_dir=desktop_dir,
            icons_dir=icons_dir,
        )
        info = handler.analyze(archive)
        result = handler.install(info)
        assert result.success is True, result.error

        wrapper = bin_dir / "myelectron"
        assert wrapper.is_file() and not wrapper.is_symlink()
        assert os.access(wrapper, os.X_OK)
        wrapper_text = wrapper.read_text(encoding="utf-8")
        assert "--no-sandbox" in wrapper_text

        desktop = Path(result.desktop_file)
        meta = parse_desktop_metadata(desktop)
        assert meta["Path"] == str(opt_dir / "myelectron")
        assert "--no-sandbox" in meta["Exec"]
        assert meta["Icon"] == str(icons_dir / "myelectron.png")
        assert (icons_dir / "myelectron.png").is_file()

        stored = reg.get_app(result.app_id)
        assert stored is not None
        progress_events: list[tuple[float, str]] = []
        ures = handler.uninstall(
            stored,
            on_progress=lambda frac, status: progress_events.append((frac, status)),
        )
        assert ures.success is True, ures.error
        assert len(progress_events) >= 3
        assert progress_events[-1][0] == 1.0
        assert not wrapper.exists()
        assert not (opt_dir / "myelectron").exists()
        assert not desktop.exists()
        assert not (icons_dir / "myelectron.png").exists()
    finally:
        reg.close()


def test_uninstall_reports_progress_callbacks(tmp_path: Path) -> None:
    from appdrop.handlers.appimage import AppImageHandler

    reg = AppRegistry(":memory:")
    try:
        app_file = tmp_path / "Sample.AppImage"
        app_file.write_bytes(b"\x7fELF")
        icon_file = tmp_path / "sample.png"
        icon_file.write_bytes(b"png")
        desktop_file = tmp_path / "appdrop-sample.desktop"
        desktop_file.write_text("[Desktop Entry]\nName=Sample\n", encoding="utf-8")

        app_id = reg.add_app(
            InstalledApp(
                id=None,
                name="Sample",
                format="appimage",
                exec_path=f'"{app_file}"',
                icon_path=str(icon_file),
                desktop_file=str(desktop_file),
                installed_files=[str(app_file), str(icon_file), str(desktop_file)],
            )
        )
        stored = reg.get_app(app_id)
        assert stored is not None

        events: list[tuple[float, str]] = []
        handler = AppImageHandler(
            registry=reg,
            applications_dir=tmp_path,
            desktop_dir=tmp_path,
            icons_dir=tmp_path,
        )
        res = handler.uninstall(
            stored,
            on_progress=lambda frac, status: events.append((frac, status)),
        )
        assert res.success is True, res.error
        assert len(events) >= 3
        assert events[-1][0] == 1.0
        assert not app_file.exists()
        assert not icon_file.exists()
        assert not desktop_file.exists()
    finally:
        reg.close()


def test_tarball_rejects_path_traversal(tmp_path: Path) -> None:
    archive = tmp_path / "evil-1.0.tar.gz"
    with tarfile.open(archive, "w:gz") as tf:
        _add_bytes_to_tar(tf, "../../escape.sh", b"#!/bin/sh\necho bad\n", mode=0o755)

    reg = AppRegistry(":memory:")
    try:
        opt_dir = tmp_path / "opt"
        handler = TarballHandler(
            registry=reg,
            opt_dir=opt_dir,
            bin_dir=tmp_path / "bin",
            desktop_dir=tmp_path / "applications",
            icons_dir=tmp_path / "icons",
        )
        info = handler.analyze(archive)
        result = handler.install(info)
        assert result.success is False
        assert not (tmp_path / "escape.sh").exists()
    finally:
        reg.close()
