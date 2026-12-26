"""Vista de instalación: Dropzone hero, tarjeta de análisis, progreso y consola oscura."""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk

from appdrop.core.detector import detect_package
from appdrop.core.registry import AppRegistry
from appdrop.handlers import (
    ArchiveKind,
    PackageFormat,
    PackageInfo,
    get_handler_for_format,
)

_SUPPORTED_CHIPS = (".AppImage", ".tar.gz", ".tar.xz", ".zip", ".deb", ".sh")


def _format_size(num_bytes: int) -> str:
    value = float(max(0, num_bytes))
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024.0 or unit == "GB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024.0
    return f"{num_bytes} B"


def _format_icon_name(fmt: PackageFormat) -> str:
    mapping = {
        PackageFormat.APPIMAGE: "application-x-executable-symbolic",
        PackageFormat.TAR_GZ: "package-x-generic-symbolic",
        PackageFormat.TAR_XZ: "package-x-generic-symbolic",
        PackageFormat.ZIP: "package-x-generic-symbolic",
        PackageFormat.DEB: "system-software-install-symbolic",
        PackageFormat.SCRIPT: "utilities-terminal-symbolic",
    }
    return mapping.get(fmt, "dialog-question-symbolic")


def _format_badge_css(fmt: PackageFormat) -> str:
    if fmt == PackageFormat.APPIMAGE:
        return "badge-appimage"
    if fmt in (PackageFormat.TAR_GZ, PackageFormat.TAR_XZ, PackageFormat.ZIP):
        return "badge-archive"
    if fmt == PackageFormat.DEB:
        return "badge-deb"
    if fmt == PackageFormat.SCRIPT:
        return "badge-script"
    return "badge-unknown"


def _make_icon_button(label: str, icon_name: str, css_classes: tuple[str, ...] = ()) -> Gtk.Button:
    btn = Gtk.Button()
    box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    box.set_halign(Gtk.Align.CENTER)
    box.append(Gtk.Image.new_from_icon_name(icon_name))
    box.append(Gtk.Label(label=label))
    btn.set_child(box)
    for cls in css_classes:
        btn.add_css_class(cls)
    return btn


class InstallView(Gtk.Box):
    """Pestaña principal para arrastrar, analizar e instalar paquetes."""

    def __init__(
        self,
        registry: AppRegistry,
        toast_callback: Callable[[str], None] | None = None,
        on_installed: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.registry = registry
        self._toast = toast_callback or (lambda _msg: None)
        self._on_installed = on_installed or (lambda: None)
        self._current_info: PackageInfo | None = None
        self._busy = False

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_vexpand(True)
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.append(scrolled)

        clamp = Adw.Clamp()
        clamp.set_maximum_size(780)
        clamp.set_margin_top(28)
        clamp.set_margin_bottom(32)
        clamp.set_margin_start(24)
        clamp.set_margin_end(24)
        scrolled.set_child(clamp)

        self._content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20)
        clamp.set_child(self._content)

        self._build_drop_zone()
        self._build_analysis_card()
        self._build_progress_section()

    def _build_drop_zone(self) -> None:
        self._drop_frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        self._drop_frame.add_css_class("dropzone")
        self._drop_frame.set_halign(Gtk.Align.FILL)
        self._drop_frame.set_valign(Gtk.Align.CENTER)

        hero_badge = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        hero_badge.add_css_class("hero-icon-badge")
        hero_badge.set_halign(Gtk.Align.CENTER)
        hero_badge.set_valign(Gtk.Align.CENTER)
        icon = Gtk.Image.new_from_icon_name("folder-download-symbolic")
        icon.set_pixel_size(32)
        icon.set_halign(Gtk.Align.CENTER)
        icon.set_valign(Gtk.Align.CENTER)
        icon.set_vexpand(True)
        hero_badge.append(icon)
        self._drop_frame.append(hero_badge)

        title = Gtk.Label(label="Arrastra cualquier instalador aquí")
        title.add_css_class("title-1")
        title.set_wrap(True)
        title.set_justify(Gtk.Justification.CENTER)
        self._drop_frame.append(title)

        subtitle = Gtk.Label(
            label="AppDrop analiza el archivo, lo integra en tu menú de aplicaciones y lo registra para desinstalarlo limpiamente."
        )
        subtitle.add_css_class("dim-label")
        subtitle.set_wrap(True)
        subtitle.set_max_width_chars(58)
        subtitle.set_justify(Gtk.Justification.CENTER)
        self._drop_frame.append(subtitle)

        chips_flow = Gtk.FlowBox()
        chips_flow.set_selection_mode(Gtk.SelectionMode.NONE)
        chips_flow.set_halign(Gtk.Align.CENTER)
        chips_flow.set_column_spacing(8)
        chips_flow.set_row_spacing(8)
        chips_flow.set_max_children_per_line(6)
        chips_flow.set_margin_top(4)
        chips_flow.set_margin_bottom(6)
        for ext in _SUPPORTED_CHIPS:
            chip = Gtk.Label(label=ext)
            chip.add_css_class("format-chip")
            chips_flow.insert(chip, -1)
        self._drop_frame.append(chips_flow)

        self._pick_button = _make_icon_button(
            "Seleccionar archivo...",
            "document-open-symbolic",
            ("appdrop-primary-btn",),
        )
        self._pick_button.set_halign(Gtk.Align.CENTER)
        self._pick_button.set_margin_top(4)
        self._pick_button.connect("clicked", self._on_pick_clicked)
        self._drop_frame.append(self._pick_button)

        drop_target = Gtk.DropTarget.new(GObject.TYPE_NONE, Gdk.DragAction.COPY)
        drop_target.set_gtypes([Gdk.FileList.__gtype__, Gio.File.__gtype__])
        drop_target.connect("enter", self._on_drag_enter)
        drop_target.connect("leave", self._on_drag_leave)
        drop_target.connect("drop", self._on_drop)
        self._drop_frame.add_controller(drop_target)

        self._content.append(self._drop_frame)

    def _build_analysis_card(self) -> None:
        self._analysis_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        self._analysis_box.set_visible(False)

        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        card.add_css_class("appdrop-card")
        self._analysis_box.append(card)

        # Cabecera rica del paquete
        header_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
        header_row.set_valign(Gtk.Align.CENTER)

        icon_frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        icon_frame.add_css_class("app-icon-frame")
        icon_frame.set_valign(Gtk.Align.CENTER)
        self._summary_icon = Gtk.Image.new_from_icon_name("package-x-generic-symbolic")
        self._summary_icon.set_pixel_size(24)
        self._summary_icon.set_halign(Gtk.Align.CENTER)
        self._summary_icon.set_valign(Gtk.Align.CENTER)
        self._summary_icon.set_vexpand(True)
        icon_frame.append(self._summary_icon)
        header_row.append(icon_frame)

        title_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        title_col.set_hexpand(True)
        title_col.set_valign(Gtk.Align.CENTER)
        self._summary_title = Gtk.Label(label="")
        self._summary_title.set_xalign(0.0)
        self._summary_title.add_css_class("title-3")
        self._summary_title.set_ellipsize(3)
        title_col.append(self._summary_title)

        self._summary_subtitle = Gtk.Label(label="")
        self._summary_subtitle.set_xalign(0.0)
        self._summary_subtitle.add_css_class("dim-label")
        self._summary_subtitle.set_wrap(True)
        title_col.append(self._summary_subtitle)
        header_row.append(title_col)

        self._format_badge = Gtk.Label(label="")
        self._format_badge.add_css_class("format-badge")
        self._format_badge.set_valign(Gtk.Align.CENTER)
        header_row.append(self._format_badge)
        card.append(header_row)

        # Filas de metadatos
        details_group = Adw.PreferencesGroup()
        self._dest_row = Adw.ActionRow()
        self._dest_row.set_title("Destino de instalación")
        self._dest_row.add_prefix(Gtk.Image.new_from_icon_name("folder-symbolic"))
        details_group.add(self._dest_row)

        self._auth_row = Adw.ActionRow()
        self._auth_row.set_title("Autorización")
        self._auth_row.add_prefix(Gtk.Image.new_from_icon_name("security-high-symbolic"))
        self._auth_pill = Gtk.Label(label="")
        self._auth_pill.set_valign(Gtk.Align.CENTER)
        self._auth_row.add_suffix(self._auth_pill)
        details_group.add(self._auth_row)

        self._warnings_row = Adw.ActionRow()
        self._warnings_row.set_title("Avisos")
        self._warnings_row.add_prefix(Gtk.Image.new_from_icon_name("dialog-warning-symbolic"))
        self._warnings_row.set_visible(False)
        details_group.add(self._warnings_row)
        card.append(details_group)

        # Banner de advertencia de seguridad para scripts
        self._security_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self._security_box.set_visible(False)

        banner_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        banner_box.add_css_class("security-banner")
        warn_icon = Gtk.Image.new_from_icon_name("dialog-warning-symbolic")
        warn_icon.set_pixel_size(24)
        warn_icon.add_css_class("security-banner-icon")
        banner_box.append(warn_icon)

        warn_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        warn_title = Gtk.Label(label="Advertencia de seguridad")
        warn_title.set_xalign(0.0)
        warn_title.add_css_class("heading")
        warn_col.append(warn_title)
        warn_desc = Gtk.Label(
            label="Este archivo ejecutará código externo en tu equipo. Revisa su contenido antes de continuar."
        )
        warn_desc.set_xalign(0.0)
        warn_desc.set_wrap(True)
        warn_desc.add_css_class("dim-label")
        warn_col.append(warn_desc)
        banner_box.append(warn_col)
        self._security_box.append(banner_box)

        self._preview_expander = Gtk.Expander(label="Ver primeras líneas del script")
        preview_scroll = Gtk.ScrolledWindow()
        preview_scroll.set_min_content_height(130)
        preview_scroll.set_max_content_height(220)
        preview_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        preview_scroll.add_css_class("terminal-box")

        self._preview_view = Gtk.TextView()
        self._preview_view.set_editable(False)
        self._preview_view.set_cursor_visible(False)
        self._preview_view.set_monospace(True)
        preview_scroll.set_child(self._preview_view)
        self._preview_expander.set_child(preview_scroll)
        self._security_box.append(self._preview_expander)

        self._security_check = Gtk.CheckButton(
            label="Entiendo el riesgo y deseo continuar con la ejecución."
        )
        self._security_check.connect("toggled", self._on_security_toggled)
        self._security_box.append(self._security_check)
        card.append(self._security_box)

        # Botones de acción
        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        actions.set_halign(Gtk.Align.END)

        self._cancel_button = Gtk.Button(label="Cancelar")
        self._cancel_button.add_css_class("pill")
        self._cancel_button.connect("clicked", self._on_cancel_clicked)
        actions.append(self._cancel_button)

        self._install_button = _make_icon_button(
            "Instalar ahora",
            "system-software-install-symbolic",
            ("appdrop-primary-btn",),
        )
        self._install_button.connect("clicked", self._on_install_clicked)
        actions.append(self._install_button)

        self._analysis_box.append(actions)
        self._content.append(self._analysis_box)

    def _build_progress_section(self) -> None:
        self._progress_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self._progress_box.add_css_class("appdrop-card")
        self._progress_box.set_visible(False)

        top_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self._status_label = Gtk.Label(label="")
        self._status_label.set_xalign(0.0)
        self._status_label.set_hexpand(True)
        self._status_label.add_css_class("heading")
        self._status_label.set_ellipsize(3)
        top_row.append(self._status_label)

        self._percent_label = Gtk.Label(label="0%")
        self._percent_label.add_css_class("dim-label")
        self._percent_label.add_css_class("numeric")
        top_row.append(self._percent_label)
        self._progress_box.append(top_row)

        self._progress_bar = Gtk.ProgressBar()
        self._progress_box.append(self._progress_bar)

        self._log_expander = Gtk.Expander(label="Ver consola técnica")
        log_scroll = Gtk.ScrolledWindow()
        log_scroll.set_min_content_height(180)
        log_scroll.set_max_content_height(300)
        log_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        log_scroll.add_css_class("terminal-box")

        self._log_view = Gtk.TextView()
        self._log_view.set_editable(False)
        self._log_view.set_cursor_visible(False)
        self._log_view.set_monospace(True)
        self._log_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        log_scroll.set_child(self._log_view)
        self._log_expander.set_child(log_scroll)
        self._progress_box.append(self._log_expander)

        self._content.append(self._progress_box)

    def _on_drag_enter(self, _target: Gtk.DropTarget, _x: float, _y: float) -> Gdk.DragAction:
        self._drop_frame.add_css_class("dropzone-active")
        return Gdk.DragAction.COPY

    def _on_drag_leave(self, _target: Gtk.DropTarget) -> None:
        self._drop_frame.remove_css_class("dropzone-active")

    def _on_drop(self, _target: Gtk.DropTarget, value: object, _x: float, _y: float) -> bool:
        self._drop_frame.remove_css_class("dropzone-active")
        if self._busy:
            self._toast("Espera a que finalice la operación actual.")
            return False

        gfile: Gio.File | None = None
        if isinstance(value, Gdk.FileList):
            files = value.get_files()
            if files:
                gfile = files[0]
        elif isinstance(value, Gio.File):
            gfile = value

        if gfile is None:
            return False
        local_path = gfile.get_path()
        if not local_path:
            self._toast("Solo se admiten archivos locales.")
            return False
        self.load_file(Path(local_path))
        return True

    def _on_pick_clicked(self, _button: Gtk.Button) -> None:
        if self._busy:
            return
        dialog = Gtk.FileDialog()
        dialog.set_title("Seleccionar paquete para instalar")

        pkg_filter = Gtk.FileFilter()
        pkg_filter.set_name("Paquetes soportados")
        for pattern in ("*.AppImage", "*.appimage", "*.deb", "*.tar.gz", "*.tgz", "*.tar.xz", "*.zip", "*.sh", "*.run"):
            pkg_filter.add_pattern(pattern)

        all_filter = Gtk.FileFilter()
        all_filter.set_name("Todos los archivos")
        all_filter.add_pattern("*")

        filters = Gio.ListStore.new(Gtk.FileFilter.__gtype__)
        filters.append(pkg_filter)
        filters.append(all_filter)
        dialog.set_filters(filters)
        dialog.set_default_filter(pkg_filter)

        root = self.get_root()
        parent = root if isinstance(root, Gtk.Window) else None
        dialog.open(parent, None, self._on_file_dialog_ready)

    def _on_file_dialog_ready(self, dialog: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
        try:
            gfile = dialog.open_finish(result)
        except GLib.Error:
            return
        if gfile is not None:
            local_path = gfile.get_path()
            if local_path:
                self.load_file(Path(local_path))

    def load_file(self, path: Path) -> None:
        """Analiza un archivo en segundo plano y muestra su tarjeta de resumen."""
        if self._busy:
            self._toast("Hay una instalación en progreso.")
            return

        self._clear_log()
        self._current_info = None
        self._security_check.set_active(False)
        self._analysis_box.set_visible(False)
        self._progress_box.set_visible(True)
        self._status_label.set_text(f"Analizando {path.name}…")
        self._percent_label.set_text("…")
        self._progress_bar.set_fraction(0.0)
        self._progress_bar.pulse()
        self._set_busy(True)

        def worker() -> None:
            try:
                info = detect_package(path)
                handler = get_handler_for_format(info.format, self.registry)
                if handler is not None:
                    info = handler.analyze(path)
                GLib.idle_add(self._on_analysis_done, info, None)
            except Exception as exc:
                GLib.idle_add(self._on_analysis_done, None, str(exc))

        threading.Thread(target=worker, daemon=True).start()

    def _on_analysis_done(self, info: PackageInfo | None, error: str | None) -> bool:
        self._set_busy(False)
        if error or info is None:
            self._progress_box.set_visible(False)
            self._toast(f"No se pudo analizar el archivo: {error or 'error desconocido'}")
            return False

        self._current_info = info
        self._progress_box.set_visible(False)
        self._drop_frame.set_visible(False)
        self._analysis_box.set_visible(True)

        self._summary_icon.set_from_icon_name(_format_icon_name(info.format))
        version_part = f" v{info.version}" if info.version else ""
        self._summary_title.set_text(f"{info.name}{version_part}")
        subtitle_bits = [info.source_path.name, _format_size(info.size_bytes)]
        if info.description:
            subtitle_bits.append(info.description.splitlines()[0])
        self._summary_subtitle.set_text(" · ".join(subtitle_bits))

        for cls in ("badge-appimage", "badge-archive", "badge-deb", "badge-script", "badge-unknown"):
            self._format_badge.remove_css_class(cls)
        self._format_badge.add_css_class(_format_badge_css(info.format))
        self._format_badge.set_text(info.format.label)

        self._dest_row.set_subtitle(
            GLib.markup_escape_text(info.install_destination or "No determinado")
        )

        for cls in ("pill-safe", "pill-admin", "pill-danger"):
            self._auth_pill.remove_css_class(cls)
        if info.requires_pkexec:
            self._auth_row.set_subtitle("Requiere autorización de administrador (Polkit)")
            self._auth_pill.set_text("Contraseña")
            self._auth_pill.add_css_class("pill-admin")
        elif info.requires_security_warning:
            self._auth_row.set_subtitle("Ejecución directa en tu sesión de usuario")
            self._auth_pill.set_text("Revisar script")
            self._auth_pill.add_css_class("pill-danger")
        else:
            self._auth_row.set_subtitle("Instalación en espacio de usuario")
            self._auth_pill.set_text("Sin contraseña")
            self._auth_pill.add_css_class("pill-safe")

        if info.warnings:
            self._warnings_row.set_subtitle(
                GLib.markup_escape_text("\n".join(info.warnings))
            )
            self._warnings_row.set_visible(True)
        else:
            self._warnings_row.set_visible(False)

        if info.requires_security_warning:
            buf = self._preview_view.get_buffer()
            preview = info.script_preview or "No hay vista previa disponible para este paquete."
            buf.set_text(preview)
            self._preview_expander.set_visible(bool(info.script_preview))
            self._security_box.set_visible(True)
            self._security_check.set_active(False)
        else:
            self._security_box.set_visible(False)

        self._update_install_button_state()
        return False

    def _on_security_toggled(self, _check: Gtk.CheckButton) -> None:
        self._update_install_button_state()

    def _update_install_button_state(self) -> None:
        info = self._current_info
        if info is None or self._busy:
            self._install_button.set_sensitive(False)
            return
        if info.format == PackageFormat.UNKNOWN or info.archive_kind == ArchiveKind.SOURCE_CODE:
            self._install_button.set_sensitive(False)
            return
        if info.requires_security_warning and not self._security_check.get_active():
            self._install_button.set_sensitive(False)
            return
        self._install_button.set_sensitive(True)

    def _on_cancel_clicked(self, _button: Gtk.Button) -> None:
        if self._busy:
            return
        self._current_info = None
        self._analysis_box.set_visible(False)
        self._progress_box.set_visible(False)
        self._drop_frame.set_visible(True)
        self._clear_log()

    def _on_install_clicked(self, _button: Gtk.Button) -> None:
        info = self._current_info
        if info is None or self._busy:
            return
        handler = get_handler_for_format(info.format, self.registry)
        if handler is None:
            self._toast("No hay un manejador disponible para este formato.")
            return

        self._clear_log()
        self._progress_box.set_visible(True)
        self._progress_bar.set_fraction(0.05)
        self._percent_label.set_text("5%")
        self._status_label.set_text(f"Instalando {info.name}…")
        self._set_busy(True)

        def on_log(line: str) -> None:
            GLib.idle_add(self._append_log, line)

        def on_progress(fraction: float, status: str) -> None:
            GLib.idle_add(self._update_progress, fraction, status)

        def worker() -> None:
            result = handler.install(info, on_log=on_log, on_progress=on_progress)
            GLib.idle_add(self._on_install_done, result.success, result.message, result.error)

        threading.Thread(target=worker, daemon=True).start()

    def _on_install_done(self, success: bool, message: str, error: str) -> bool:
        self._set_busy(False)
        if success:
            self._progress_bar.set_fraction(1.0)
            self._percent_label.set_text("100%")
            self._status_label.set_text(message)
            self._toast(message)
            self._on_installed()
            self._current_info = None
            self._analysis_box.set_visible(False)
            self._drop_frame.set_visible(True)
        else:
            self._status_label.set_text(f"Error: {message}")
            if error:
                self._append_log(f"DETALLE: {error}")
            self._log_expander.set_expanded(True)
            self._toast(message)
        return False

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._pick_button.set_sensitive(not busy)
        self._cancel_button.set_sensitive(not busy)
        self._security_check.set_sensitive(not busy)
        self._update_install_button_state()

    def _update_progress(self, fraction: float, status: str) -> bool:
        self._progress_bar.set_fraction(fraction)
        self._percent_label.set_text(f"{int(round(fraction * 100))}%")
        self._status_label.set_text(status)
        return False

    def _append_log(self, line: str) -> bool:
        buf = self._log_view.get_buffer()
        end_iter = buf.get_end_iter()
        buf.insert(end_iter, line + "\n")
        mark = buf.create_mark(None, buf.get_end_iter(), False)
        self._log_view.scroll_to_mark(mark, 0.0, False, 0.0, 1.0)
        buf.delete_mark(mark)
        return False

    def _clear_log(self) -> None:
        self._log_view.get_buffer().set_text("")
