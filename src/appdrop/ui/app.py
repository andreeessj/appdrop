"""Aplicación GTK4 / Libadwaita principal (Adw.Application)."""

from __future__ import annotations

from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, Gtk

from appdrop import APP_ID
from appdrop.core.registry import AppRegistry
from appdrop.ui.window import AppDropWindow

STYLE_CSS_PATH = Path(__file__).with_name("style.css")


def load_app_css(display: Gdk.Display | None = None) -> Gtk.CssProvider | None:
    """Carga `style.css` en el display activo con prioridad de aplicación."""
    target_display = display if display is not None else Gdk.Display.get_default()
    if target_display is None or not STYLE_CSS_PATH.is_file():
        return None
    provider = Gtk.CssProvider()
    provider.load_from_path(str(STYLE_CSS_PATH))
    Gtk.StyleContext.add_provider_for_display(
        target_display,
        provider,
        Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
    )
    return provider


class AppDropApplication(Adw.Application):
    """Clase principal de la aplicación de escritorio AppDrop."""

    def __init__(self, initial_file: Path | None = None) -> None:
        super().__init__(
            application_id=APP_ID,
            flags=Gio.ApplicationFlags.HANDLES_OPEN,
        )
        self._initial_file = initial_file
        self._registry: AppRegistry | None = None
        self._window: AppDropWindow | None = None
        self._css_loaded = False

    def _ensure_css(self) -> None:
        if self._css_loaded:
            return
        if load_app_css() is not None:
            self._css_loaded = True

    def _ensure_window(self) -> AppDropWindow:
        self._ensure_css()
        if self._registry is None:
            self._registry = AppRegistry()
        if self._window is None:
            self._window = AppDropWindow(application=self, registry=self._registry)
        return self._window

    def do_activate(self) -> None:
        window = self._ensure_window()
        window.present()
        if self._initial_file is not None:
            path = self._initial_file
            self._initial_file = None
            window.open_package_file(path)

    def do_open(self, files: list[Gio.File], _n_files: int, _hint: str) -> None:
        window = self._ensure_window()
        window.present()
        if files:
            local_path = files[0].get_path()
            if local_path:
                window.open_package_file(Path(local_path))

    def do_shutdown(self) -> None:
        if self._registry is not None:
            self._registry.close()
            self._registry = None
        Adw.Application.do_shutdown(self)
