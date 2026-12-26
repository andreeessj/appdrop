"""Pruebas unitarias para AppRegistry (SQLite) y desktop_entry."""

from __future__ import annotations

from pathlib import Path

from appdrop.core.desktop_entry import (
    create_desktop_entry,
    parse_desktop_metadata,
    remove_desktop_entry,
    rewrite_desktop_entry,
    slugify,
)
from appdrop.core.registry import AppRegistry, InstalledApp


def test_registry_crud_in_memory() -> None:
    reg = AppRegistry(":memory:")
    try:
        app = InstalledApp(
            id=None,
            name="Obsidian",
            format="appimage",
            version="1.7.4",
            exec_path="/home/user/Applications/Obsidian.AppImage",
            icon_path="/home/user/.local/share/icons/appdrop/obsidian.png",
            desktop_file="/home/user/.local/share/applications/appdrop-obsidian.desktop",
            installed_files=[
                "/home/user/Applications/Obsidian.AppImage",
                "/home/user/.local/share/icons/appdrop/obsidian.png",
            ],
        )
        app_id = reg.add_app(app)
        assert app_id == 1

        loaded = reg.get_app(app_id)
        assert loaded is not None
        assert loaded.name == "Obsidian"
        assert loaded.installed_files == app.installed_files
        assert loaded.installed_at != ""

        loaded.version = "1.7.5"
        assert reg.update_app(loaded) is True
        assert reg.get_app(app_id).version == "1.7.5"

        assert reg.find_by_name("obsidian") is not None
        assert reg.delete_app(app_id) is True
        assert reg.get_app(app_id) is None
    finally:
        reg.close()


def test_registry_filters_and_file_persistence(tmp_path: Path) -> None:
    db_file = tmp_path / "appdrop" / "registry.db"
    reg = AppRegistry(db_file)
    try:
        reg.add_app(InstalledApp(id=None, name="ToolA", format="tar.gz", version="1.0"))
        reg.add_app(
            InstalledApp(
                id=None,
                name="my-deb",
                format="deb",
                version="2.3",
                package_name="my-deb",
            )
        )
        reg.add_app(InstalledApp(id=None, name="AppImg", format="appimage", version="0.5"))

        assert len(reg.list_apps()) == 3
        assert [a.name for a in reg.list_apps(format_filter="deb")] == ["my-deb"]
        assert [a.name for a in reg.list_apps(format_filter=["tar.gz", "zip"])] == ["ToolA"]
        assert [a.name for a in reg.list_apps(search="Tool")] == ["ToolA"]
        assert reg.find_by_package_name("MY-DEB") is not None
    finally:
        reg.close()

    # Reabrir desde disco para comprobar persistencia real
    reg2 = AppRegistry(db_file)
    try:
        assert len(reg2.list_apps()) == 3
    finally:
        reg2.close()


def test_desktop_entry_create_rewrite_remove(tmp_path: Path) -> None:
    assert slugify("My Cool App!") == "my-cool-app"

    created = create_desktop_entry(
        name="My Tool",
        exec_cmd='"/opt/my-tool/run"',
        icon_path="/opt/my-tool/icon.svg",
        desktop_dir=tmp_path,
        refresh_cache=False,
    )
    assert created.exists()
    meta = parse_desktop_metadata(created)
    assert meta["Name"] == "My Tool"
    assert meta["Exec"] == '"/opt/my-tool/run"'
    assert meta["Icon"] == "/opt/my-tool/icon.svg"
    assert meta["X-AppDrop-Managed"] == "true"

    src = tmp_path / "orig.desktop"
    src.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=OrigApp\n"
        "Name[es]=AppOriginal\n"
        "TryExec=origapp\n"
        "Exec=origapp %U\n"
        "Icon=origapp\n"
        "Categories=Development;\n",
        encoding="utf-8",
    )
    rewritten_target = tmp_path / "appdrop-origapp.desktop"
    rewrite_desktop_entry(
        source_desktop=src,
        target_desktop=rewritten_target,
        exec_cmd='env APPIMAGE_EXTRACT_AND_RUN=1 "/home/u/Applications/Orig.AppImage"',
        icon_path="/home/u/.local/share/icons/appdrop/orig.svg",
        refresh_cache=False,
    )
    meta2 = parse_desktop_metadata(rewritten_target)
    assert meta2["Name[es]"] == "AppOriginal"
    assert "TryExec" not in meta2
    assert meta2["Exec"].startswith("env APPIMAGE_EXTRACT_AND_RUN=1")
    assert meta2["Icon"] == "/home/u/.local/share/icons/appdrop/orig.svg"
    assert meta2["Categories"] == "Development;"
    assert meta2["X-AppDrop-Managed"] == "true"

    assert remove_desktop_entry(rewritten_target, refresh_cache=False) is True
    assert not rewritten_target.exists()
    assert remove_desktop_entry(rewritten_target, refresh_cache=False) is False
