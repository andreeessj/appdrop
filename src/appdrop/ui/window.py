"""Ventana principal de AppDrop con cabecera GNOME, ViewSwitcher y toggle claro/oscuro."""

from __future__ import annotations

from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gtk

from appdrop import APP_ID, APP_NAME, __version__
from appdrop.core.registry import AppRegistry
from appdrop.ui.apps_view import AppsView
from appdrop.ui.install_view import InstallView
from appdrop.ui.update_view import UpdateView


def _register_app_icon_search_path() -> Gtk.IconTheme | None:
    """Registra `data/icons` en el tema de íconos para resolver `application_icon='appdrop'`."""
    display = Gdk.Display.get_default()
    if display is None:
        return None
    theme = Gtk.IconTheme.get_for_display(display)
    icons_dir = Path(__file__).resolve().parents[3] / "data" / "icons"
    if icons_dir.is_dir():
        search_paths = theme.get_search_path() or []
        icons_dir_str = str(icons_dir)
        if icons_dir_str not in search_paths:
            theme.add_search_path(icons_dir_str)
    return theme


def _resolve_brand_icon() -> Gtk.Image:
    candidates = [
        Path(f"/usr/share/icons/hicolor/scalable/apps/{APP_ID}.svg"),
        Path(__file__).resolve().parents[3] / "data" / "icons" / "appdrop.svg",
    ]
    for path in candidates:
        if path.is_file():
            img = Gtk.Image.new_from_file(str(path))
            img.set_pixel_size(24)
            return img
    img = Gtk.Image.new_from_icon_name(APP_ID)
    img.set_pixel_size(24)
    return img


class AppDropWindow(Adw.ApplicationWindow):
    """Ventana principal Libadwaita de AppDrop."""

    def __init__(self, application: Adw.Application, registry: AppRegistry | None = None) -> None:
        super().__init__(application=application, title=APP_NAME)
        self.set_default_size(860, 680)
        self.set_size_request(600, 500)

        self.registry = registry if registry is not None else AppRegistry()
        self._style_manager = Adw.StyleManager.get_default()
        icon_theme = _register_app_icon_search_path()

        self._toast_overlay = Adw.ToastOverlay()
        self.set_content(self._toast_overlay)

        toolbar_view = Adw.ToolbarView()
        self._toast_overlay.set_child(toolbar_view)

        header = Adw.HeaderBar()

        # Marca a la izquierda
        brand_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        brand_box.set_valign(Gtk.Align.CENTER)
        brand_box.set_margin_start(4)
        brand_box.append(_resolve_brand_icon())

        brand_title = Gtk.Label(label=APP_NAME)
        brand_title.add_css_class("heading")
        brand_box.append(brand_title)

        short_ver = ".".join(__version__.split(".")[:2])
        ver_label = Gtk.Label(label=f"v{short_ver}")
        ver_label.add_css_class("brand-version")
        ver_label.set_valign(Gtk.Align.CENTER)
        brand_box.append(ver_label)
        header.pack_start(brand_box)

        # Conmutador central de vistas
        self._view_stack = Adw.ViewStack()
        self._view_switcher = Adw.ViewSwitcher()
        self._view_switcher.set_stack(self._view_stack)
        self._view_switcher.set_policy(Adw.ViewSwitcherPolicy.WIDE)
        header.set_title_widget(self._view_switcher)

        # Botón toggle tema Claro/Oscuro y Acerca de a la derecha
        about_icon = "help-about-symbolic"
        if icon_theme is not None and not icon_theme.has_icon(about_icon):
            about_icon = "dialog-information-symbolic"
        self._about_button = Gtk.Button.new_from_icon_name(about_icon)
        self._about_button.add_css_class("flat")
        self._about_button.set_tooltip_text("Acerca de AppDrop")
        self._about_button.connect("clicked", self._on_about_clicked)
        header.pack_end(self._about_button)

        self._theme_button = Gtk.Button()
        self._theme_button.add_css_class("flat")
        self._theme_button.set_tooltip_text("Cambiar tema claro/oscuro")
        self._theme_button.connect("clicked", self._on_toggle_theme)
        header.pack_end(self._theme_button)

        toolbar_view.add_top_bar(header)

        self._install_view = InstallView(
            registry=self.registry,
            toast_callback=self.show_toast,
            on_installed=self._on_app_installed,
        )
        self._apps_view = AppsView(
            registry=self.registry,
            toast_callback=self.show_toast,
            on_go_install=lambda: self._view_stack.set_visible_child_name("install"),
        )
        self._update_view = UpdateView(toast_callback=self.show_toast)

        self._view_stack.add_titled_with_icon(
            self._install_view,
            "install",
            "Instalar",
            "folder-download-symbolic",
        )
        self._view_stack.add_titled_with_icon(
            self._apps_view,
            "apps",
            "Mis Apps",
            "view-app-grid-symbolic",
        )
        self._view_stack.add_titled_with_icon(
            self._update_view,
            "updates",
            "Actualizar Sistema",
            "software-update-available-symbolic",
        )

        toolbar_view.set_content(self._view_stack)

        self._style_manager.connect("notify::dark", self._on_theme_changed)
        self._sync_theme_state()

    def _build_about_dialog(self) -> Adw.AboutDialog:
        dialog = Adw.AboutDialog(
            application_name=APP_NAME,
            application_icon="appdrop",
            version=__version__,
            developer_name="Andrés Pantigoso",
            developers=["Andrés Pantigoso <andresdavidps6@gmail.com>"],
            comments="Instalador universal de aplicaciones y gestor de actualizaciones para Linux.",
            website="https://github.com/andreeessj/appdrop",
            issue_url="https://github.com/andreeessj/appdrop/issues",
            copyright="© 2026 Andrés Pantigoso",
            license_type=Gtk.License.MIT_X11,
        )
        dialog.add_link("Perfil de GitHub", "https://github.com/andreeessj")
        dialog.add_link("Contacto", "mailto:andresdavidps6@gmail.com")
        return dialog

    def _on_about_clicked(self, _button: Gtk.Button) -> None:
        self._build_about_dialog().present(self)

    def _on_toggle_theme(self, _button: Gtk.Button) -> None:
        if self._style_manager.get_dark():
            self._style_manager.set_color_scheme(Adw.ColorScheme.FORCE_LIGHT)
        else:
            self._style_manager.set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        self._sync_theme_state()

    def _on_theme_changed(self, *_args: object) -> None:
        self._sync_theme_state()

    def _sync_theme_state(self) -> None:
        is_dark = self._style_manager.get_dark()
        if is_dark:
            self.remove_css_class("appdrop-light")
            self.add_css_class("appdrop-dark")
            self._theme_button.set_icon_name("weather-clear-symbolic")
        else:
            self.remove_css_class("appdrop-dark")
            self.add_css_class("appdrop-light")
            self._theme_button.set_icon_name("weather-clear-night-symbolic")

    def show_toast(self, message: str) -> None:
        """Muestra una notificación temporal no intrusiva."""
        toast = Adw.Toast.new(message)
        toast.set_timeout(4)
        self._toast_overlay.add_toast(toast)

    def open_package_file(self, path: Path) -> None:
        """Cambia a la pestaña Instalar y analiza el archivo indicado."""
        self._view_stack.set_visible_child_name("install")
        self._install_view.load_file(path)

    def _on_app_installed(self) -> None:
        self._apps_view.refresh()
