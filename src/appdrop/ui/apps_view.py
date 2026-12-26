"""Vista Mis Apps: búsqueda, filtros en píldora, ejecución, progreso y desinstalación limpia."""

from __future__ import annotations

import shlex
import shutil
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk

from appdrop.core.registry import AppRegistry, InstalledApp
from appdrop.handlers import get_handler_for_app

_FILTER_OPTIONS: list[tuple[str, list[str] | None]] = [
    ("Todas", None),
    ("AppImage", ["appimage"]),
    ("Comprimidos", ["tar.gz", "tar.xz", "zip"]),
    ("DEB", ["deb"]),
]


def _format_badge_meta(fmt: str) -> tuple[str, str]:
    low = (fmt or "").lower()
    if low == "appimage":
        return "AppImage", "badge-appimage"
    if low in ("tar.gz", "tar.xz", "zip"):
        return low.upper(), "badge-archive"
    if low == "deb":
        return "DEB", "badge-deb"
    if low == "script":
        return "Script", "badge-script"
    return (fmt.upper() or "APP"), "badge-unknown"


def resolve_launch_commands(app: InstalledApp, gio_bin: str | None = None) -> list[list[str]]:
    """Devuelve comandos de lanzamiento priorizando `gio launch` para respetar `Terminal=true`."""
    commands: list[list[str]] = []
    if gio_bin is None:
        gio_bin = shutil.which("gio")
    if app.desktop_file and gio_bin and Path(app.desktop_file).is_file():
        commands.append([gio_bin, "launch", app.desktop_file])
    if app.exec_path:
        try:
            parsed = shlex.split(app.exec_path)
            if parsed:
                commands.append(parsed)
        except ValueError:
            pass
    return commands


def _build_app_icon_frame(app: InstalledApp) -> Gtk.Box:
    frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
    frame.add_css_class("app-icon-frame")
    frame.set_valign(Gtk.Align.CENTER)

    if app.icon_path and Path(app.icon_path).is_file():
        img = Gtk.Image.new_from_file(app.icon_path)
        img.set_pixel_size(28)
    else:
        fallback = {
            "appimage": "application-x-executable-symbolic",
            "deb": "system-software-install-symbolic",
            "script": "utilities-terminal-symbolic",
        }.get(app.format.lower(), "package-x-generic-symbolic")
        img = Gtk.Image.new_from_icon_name(fallback)
        img.set_pixel_size(24)

    img.set_halign(Gtk.Align.CENTER)
    img.set_valign(Gtk.Align.CENTER)
    img.set_vexpand(True)
    frame.append(img)
    return frame


def _make_compact_button(label: str, icon_name: str, css_class: str = "") -> Gtk.Button:
    btn = Gtk.Button()
    box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
    box.append(Gtk.Image.new_from_icon_name(icon_name))
    box.append(Gtk.Label(label=label))
    btn.set_child(box)
    if css_class:
        btn.add_css_class(css_class)
    return btn


class AppsView(Gtk.Box):
    """Lista las aplicaciones gestionadas por AppDrop y permite abrirlas o desinstalarlas."""

    def __init__(
        self,
        registry: AppRegistry,
        toast_callback: Callable[[str], None] | None = None,
        on_go_install: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.registry = registry
        self._toast = toast_callback or (lambda _msg: None)
        self._on_go_install = on_go_install or (lambda: None)
        self._busy = False
        self._active_filter_index = 0
        self._uninstalling_app_id: int | None = None
        self._pulse_source_id: int | None = None
        self._pulse_active = False

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_vexpand(True)
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.append(scrolled)

        clamp = Adw.Clamp()
        clamp.set_maximum_size(780)
        clamp.set_margin_top(24)
        clamp.set_margin_bottom(32)
        clamp.set_margin_start(24)
        clamp.set_margin_end(24)
        scrolled.set_child(clamp)

        root_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        clamp.set_child(root_box)

        # Barra de búsqueda y recarga
        search_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self._search_entry = Gtk.SearchEntry()
        self._search_entry.set_placeholder_text("Buscar aplicación instalada…")
        self._search_entry.set_hexpand(True)
        self._search_entry.connect("search-changed", self._on_search_changed)
        search_row.append(self._search_entry)

        refresh_btn = Gtk.Button.new_from_icon_name("view-refresh-symbolic")
        refresh_btn.set_tooltip_text("Actualizar lista")
        refresh_btn.connect("clicked", lambda _b: self.refresh())
        search_row.append(refresh_btn)
        root_box.append(search_row)

        # Filtros en píldora + contador discreto
        filter_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        pills_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        pills_box.add_css_class("linked")
        self._filter_buttons: list[Gtk.ToggleButton] = []
        group_leader: Gtk.ToggleButton | None = None
        for idx, (label, _fmt) in enumerate(_FILTER_OPTIONS):
            toggle = Gtk.ToggleButton(label=label)
            toggle.add_css_class("filter-pill")
            if group_leader is None:
                group_leader = toggle
                toggle.set_active(True)
            else:
                toggle.set_group(group_leader)
            toggle.connect("toggled", self._on_filter_toggled, idx)
            pills_box.append(toggle)
            self._filter_buttons.append(toggle)
        filter_bar.append(pills_box)

        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        filter_bar.append(spacer)

        self._count_label = Gtk.Label(label="")
        self._count_label.add_css_class("dim-label")
        self._count_label.add_css_class("caption")
        filter_bar.append(self._count_label)
        root_box.append(filter_bar)

        # Panel de progreso al desinstalar (oculto cuando no hay actividad)
        self._uninstall_progress_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self._uninstall_progress_box.add_css_class("appdrop-card")
        self._uninstall_progress_box.set_visible(False)

        status_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self._uninstall_spinner = Gtk.Spinner()
        status_row.append(self._uninstall_spinner)

        self._uninstall_status_label = Gtk.Label(label="")
        self._uninstall_status_label.set_xalign(0.0)
        self._uninstall_status_label.add_css_class("heading")
        self._uninstall_status_label.set_hexpand(True)
        self._uninstall_status_label.set_ellipsize(3)
        status_row.append(self._uninstall_status_label)
        self._uninstall_progress_box.append(status_row)

        self._uninstall_progress_bar = Gtk.ProgressBar()
        self._uninstall_progress_box.append(self._uninstall_progress_bar)
        root_box.append(self._uninstall_progress_box)

        # Estado vacío
        self._empty_status = Adw.StatusPage()
        self._empty_status.set_icon_name("application-x-executable-symbolic")
        self._empty_status.set_title("Aún no has instalado aplicaciones")
        self._empty_status.set_description(
            "Arrastra un archivo .AppImage, .deb o paquete portable en la pestaña Instalar para gestionarlo desde aquí."
        )
        go_install_btn = _make_compact_button(
            "Ir a Instalar",
            "folder-download-symbolic",
            "appdrop-primary-btn",
        )
        go_install_btn.set_halign(Gtk.Align.CENTER)
        go_install_btn.connect("clicked", lambda _b: self._on_go_install())
        self._empty_status.set_child(go_install_btn)
        root_box.append(self._empty_status)

        # Lista de aplicaciones
        self._list_box = Gtk.ListBox()
        self._list_box.set_selection_mode(Gtk.SelectionMode.NONE)
        self._list_box.add_css_class("boxed-list")
        root_box.append(self._list_box)

        self.refresh()

    def _on_search_changed(self, _entry: Gtk.SearchEntry) -> None:
        self.refresh()

    def _on_filter_toggled(self, button: Gtk.ToggleButton, idx: int) -> None:
        if button.get_active():
            self._active_filter_index = idx
            self.refresh()

    def refresh(self) -> None:
        """Recarga la lista de aplicaciones desde SQLite aplicando los filtros activos."""
        while (child := self._list_box.get_first_child()) is not None:
            self._list_box.remove(child)

        total_count = len(self.registry.list_apps())
        if total_count == 1:
            self._count_label.set_text("1 aplicación instalada")
        else:
            self._count_label.set_text(f"{total_count} aplicaciones instaladas")

        search = self._search_entry.get_text().strip() or None
        format_filter = _FILTER_OPTIONS[self._active_filter_index][1]
        apps = self.registry.list_apps(format_filter=format_filter, search=search)

        if not apps:
            self._list_box.set_visible(False)
            if total_count > 0:
                self._empty_status.set_title("Sin resultados")
                self._empty_status.set_description("Ninguna aplicación coincide con la búsqueda o filtro actual.")
            else:
                self._empty_status.set_title("Aún no has instalado aplicaciones")
                self._empty_status.set_description(
                    "Arrastra un archivo .AppImage, .deb o paquete portable en la pestaña Instalar para gestionarlo desde aquí."
                )
            self._empty_status.set_visible(True)
            return

        self._empty_status.set_visible(False)
        self._list_box.set_visible(True)

        for app in apps:
            row = Gtk.ListBoxRow()
            row.set_activatable(False)

            outer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
            outer.set_margin_top(12)
            outer.set_margin_bottom(12)
            outer.set_margin_start(14)
            outer.set_margin_end(14)

            outer.append(_build_app_icon_frame(app))

            info_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            info_col.set_hexpand(True)
            info_col.set_valign(Gtk.Align.CENTER)

            title_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            title_lbl = Gtk.Label(label=app.name)
            title_lbl.set_xalign(0.0)
            title_lbl.add_css_class("heading")
            title_lbl.set_ellipsize(3)
            title_row.append(title_lbl)

            badge_text, badge_cls = _format_badge_meta(app.format)
            badge = Gtk.Label(label=badge_text)
            badge.add_css_class("format-badge")
            badge.add_css_class(badge_cls)
            badge.set_valign(Gtk.Align.CENTER)
            title_row.append(badge)
            info_col.append(title_row)

            sub_parts: list[str] = []
            if app.version:
                sub_parts.append(f"v{app.version}")
            if app.installed_at:
                sub_parts.append(f"Instalada el {app.installed_at.split('T', 1)[0]}")
            if not sub_parts:
                sub_parts.append("Gestionada por AppDrop")
            sub_lbl = Gtk.Label(label=" · ".join(sub_parts))
            sub_lbl.set_xalign(0.0)
            sub_lbl.add_css_class("dim-label")
            sub_lbl.add_css_class("caption")
            info_col.append(sub_lbl)
            outer.append(info_col)

            buttons_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            buttons_box.set_valign(Gtk.Align.CENTER)

            is_target_uninstalling = (
                self._busy
                and app.id is not None
                and app.id == self._uninstalling_app_id
            )
            if is_target_uninstalling:
                row_spinner = Gtk.Spinner()
                row_spinner.start()
                buttons_box.append(row_spinner)

            if app.desktop_file or app.exec_path:
                open_btn = _make_compact_button("Abrir", "media-playback-start-symbolic", "flat")
                open_btn.set_sensitive(not is_target_uninstalling)
                open_btn.connect("clicked", self._on_open_clicked, app)
                buttons_box.append(open_btn)

            uninstall_btn = _make_compact_button(
                "Desinstalar",
                "user-trash-symbolic",
                "destructive-action",
            )
            uninstall_btn.set_sensitive(not self._busy)
            uninstall_btn.connect("clicked", self._on_uninstall_clicked, app)
            buttons_box.append(uninstall_btn)

            outer.append(buttons_box)
            row.set_child(outer)
            self._list_box.append(row)

    def _on_open_clicked(self, _button: Gtk.Button, app: InstalledApp) -> None:
        commands = resolve_launch_commands(app)
        if not commands:
            self._toast("Esta aplicación no tiene un ejecutable registrado.")
            return
        last_error: Exception | None = None
        for cmd in commands:
            try:
                subprocess.Popen(
                    cmd,
                    start_new_session=True,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                self._toast(f"Abriendo {app.name}…")
                return
            except (OSError, ValueError) as exc:
                last_error = exc
        self._toast(f"No se pudo abrir {app.name}: {last_error}")

    def _on_uninstall_clicked(self, _button: Gtk.Button, app: InstalledApp) -> None:
        if self._busy:
            return

        if app.format.lower() == "deb":
            pkg = app.package_name or app.name
            details = f"Se ejecutará apt-get remove mediante Polkit para el paquete:\n\n• {pkg}"
        elif app.installed_files:
            bullet_lines = "\n".join(f"• {path}" for path in app.installed_files)
            details = f"Se eliminarán los siguientes archivos y carpetas:\n\n{bullet_lines}"
        else:
            details = "Se eliminará el registro de esta entrada en AppDrop."

        root = self.get_root()
        parent = root if isinstance(root, Gtk.Window) else None
        dialog = Adw.MessageDialog(
            transient_for=parent,
            heading=f"¿Desinstalar {app.name}?",
            body=details,
        )
        dialog.add_response("cancel", "Cancelar")
        dialog.add_response("uninstall", "Desinstalar")
        dialog.set_response_appearance("uninstall", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.connect("response", self._on_uninstall_confirmed, app)
        dialog.present()

    def _start_pulse(self) -> None:
        self._pulse_active = True
        if self._pulse_source_id is None:
            self._pulse_source_id = GLib.timeout_add(120, self._on_pulse_tick)

    def _stop_pulse(self) -> None:
        self._pulse_active = False
        if self._pulse_source_id is not None:
            GLib.source_remove(self._pulse_source_id)
            self._pulse_source_id = None

    def _on_pulse_tick(self) -> bool:
        if not self._pulse_active:
            self._pulse_source_id = None
            return False
        self._uninstall_progress_bar.pulse()
        return True

    def _on_uninstall_confirmed(
        self,
        dialog: Adw.MessageDialog,
        response: str,
        app: InstalledApp,
    ) -> None:
        dialog.destroy()
        if response != "uninstall":
            return

        handler = get_handler_for_app(app, self.registry)
        if handler is None:
            self._toast(f"No hay manejador para desinstalar {app.name}.")
            return

        self._busy = True
        self._uninstalling_app_id = app.id
        self._uninstall_status_label.set_text(f"Desinstalando {app.name}…")
        self._uninstall_progress_bar.set_fraction(0.0)
        self._uninstall_spinner.start()
        self._uninstall_progress_box.set_visible(True)
        self._start_pulse()
        self.refresh()

        def on_progress(fraction: float, status: str) -> None:
            GLib.idle_add(self._on_uninstall_progress, fraction, status)

        def worker() -> None:
            result = handler.uninstall(app, on_progress=on_progress)
            GLib.idle_add(self._on_uninstall_done, app.name, result.success, result.message)

        threading.Thread(target=worker, daemon=True).start()

    def _on_uninstall_progress(self, fraction: float, status: str) -> bool:
        if not self._busy:
            return False
        if status:
            self._uninstall_status_label.set_text(status)
        if 0.0 < fraction <= 1.0:
            self._stop_pulse()
            self._uninstall_progress_bar.set_fraction(fraction)
        else:
            self._start_pulse()
        return False

    def _on_uninstall_done(self, app_name: str, success: bool, message: str) -> bool:
        self._stop_pulse()
        self._uninstall_spinner.stop()
        self._uninstall_progress_box.set_visible(False)
        self._busy = False
        self._uninstalling_app_id = None
        self.refresh()
        toast_msg = (
            message
            if (success and message)
            else (f"{app_name} se desinstaló correctamente" if success else f"Error: {message}")
        )
        self._toast(toast_msg)
        return False
