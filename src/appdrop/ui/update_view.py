"""Vista Actualizar Sistema: tarjeta hero de estado, píldoras de versión y consola oscura."""

from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import datetime

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk

from appdrop.core.system_update import SystemUpdater, UpgradablePackage, UpdateCommandResult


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


class UpdateView(Gtk.Box):
    """Pestaña de mantenimiento y actualizaciones del sistema mediante APT."""

    def __init__(
        self,
        updater: SystemUpdater | None = None,
        toast_callback: Callable[[str], None] | None = None,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.updater = updater if updater is not None else SystemUpdater()
        self._toast = toast_callback or (lambda _msg: None)
        self._busy = False
        self._packages: list[UpgradablePackage] = []
        self._last_checked: str = ""

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_vexpand(True)
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.append(scrolled)

        clamp = Adw.Clamp()
        clamp.set_maximum_size(780)
        clamp.set_valign(Gtk.Align.START)
        clamp.set_margin_top(24)
        clamp.set_margin_bottom(32)
        clamp.set_margin_start(24)
        clamp.set_margin_end(24)
        scrolled.set_child(clamp)

        root_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        root_box.set_valign(Gtk.Align.START)
        root_box.set_vexpand(False)
        clamp.set_child(root_box)

        # Tarjeta Hero de estado
        hero_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        hero_card.add_css_class("appdrop-card")
        hero_card.add_css_class("update-hero-card")
        hero_card.set_vexpand(False)
        hero_card.set_valign(Gtk.Align.START)

        hero_top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        hero_top.set_vexpand(False)
        hero_top.set_valign(Gtk.Align.CENTER)

        self._hero_icon_box = Gtk.CenterBox()
        self._hero_icon_box.add_css_class("hero-icon-badge")
        self._hero_icon_box.add_css_class("hero-icon-ok")
        self._hero_icon_box.set_size_request(68, 68)
        self._hero_icon_box.set_vexpand(False)
        self._hero_icon_box.set_hexpand(False)
        self._hero_icon_box.set_valign(Gtk.Align.CENTER)
        self._hero_icon_box.set_halign(Gtk.Align.CENTER)
        self._status_icon = Gtk.Image.new_from_icon_name("emblem-ok-symbolic")
        self._status_icon.set_pixel_size(32)
        self._status_icon.set_halign(Gtk.Align.CENTER)
        self._status_icon.set_valign(Gtk.Align.CENTER)
        self._hero_icon_box.set_center_widget(self._status_icon)
        hero_top.append(self._hero_icon_box)

        text_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        text_col.set_hexpand(True)
        text_col.set_valign(Gtk.Align.CENTER)
        self._status_title = Gtk.Label(label="Comprobando estado del sistema…")
        self._status_title.set_xalign(0.0)
        self._status_title.add_css_class("title-2")
        self._status_title.set_wrap(True)
        text_col.append(self._status_title)

        self._status_subtitle = Gtk.Label(
            label="Pulsa «Buscar actualizaciones» para refrescar APT."
        )
        self._status_subtitle.set_xalign(0.0)
        self._status_subtitle.add_css_class("dim-label")
        self._status_subtitle.set_wrap(True)
        text_col.append(self._status_subtitle)
        hero_top.append(text_col)
        hero_card.append(hero_top)

        actions_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        actions_row.set_halign(Gtk.Align.START)

        self._check_button = _make_icon_button(
            "Buscar actualizaciones",
            "view-refresh-symbolic",
            ("pill",),
        )
        self._check_button.connect("clicked", self._on_check_clicked)
        actions_row.append(self._check_button)

        self._upgrade_button = _make_icon_button(
            "Actualizar todo",
            "software-update-available-symbolic",
            ("appdrop-primary-btn",),
        )
        self._upgrade_button.set_sensitive(False)
        self._upgrade_button.connect("clicked", self._on_upgrade_clicked)
        actions_row.append(self._upgrade_button)
        hero_card.append(actions_row)

        root_box.append(hero_card)

        # Lista de paquetes actualizables con píldoras de versión
        self._packages_group = Adw.PreferencesGroup()
        self._packages_group.set_title("Paquetes disponibles")
        self._packages_group.set_visible(False)
        self._package_rows: list[Adw.ActionRow] = []
        root_box.append(self._packages_group)

        # Tarjeta de mantenimiento
        maint_group = Adw.PreferencesGroup()
        maint_group.set_title("Mantenimiento del sistema")

        autoremove_row = Adw.ActionRow()
        autoremove_row.set_title("Limpiar paquetes huérfanos")
        autoremove_row.set_subtitle(
            "Elimina dependencias instaladas automáticamente que ya no son necesarias (apt autoremove)."
        )
        autoremove_row.add_prefix(Gtk.Image.new_from_icon_name("user-trash-symbolic"))

        self._autoremove_button = _make_icon_button(
            "Limpiar",
            "edit-clear-all-symbolic",
            ("pill",),
        )
        self._autoremove_button.set_valign(Gtk.Align.CENTER)
        self._autoremove_button.connect("clicked", self._on_autoremove_clicked)
        autoremove_row.add_suffix(self._autoremove_button)
        maint_group.add(autoremove_row)
        root_box.append(maint_group)

        # Progreso y consola técnica
        self._progress_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self._progress_box.add_css_class("appdrop-card")
        self._progress_box.set_vexpand(False)
        self._progress_box.set_valign(Gtk.Align.START)
        self._progress_box.set_visible(False)

        self._progress_label = Gtk.Label(label="")
        self._progress_label.set_xalign(0.0)
        self._progress_label.add_css_class("heading")
        self._progress_box.append(self._progress_label)

        self._progress_bar = Gtk.ProgressBar()
        self._progress_bar.set_visible(False)
        self._progress_box.append(self._progress_bar)

        self._log_expander = Gtk.Expander(label="Ver consola técnica")
        log_scroll = Gtk.ScrolledWindow()
        log_scroll.set_min_content_height(190)
        log_scroll.set_max_content_height(320)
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

        root_box.append(self._progress_box)

        # Lectura rápida sin contraseña al abrir la pestaña
        self._load_cached_upgradable()

    def _load_cached_upgradable(self) -> None:
        def worker() -> None:
            pkgs = self.updater.list_upgradable()
            GLib.idle_add(self._apply_packages, pkgs, False)

        threading.Thread(target=worker, daemon=True).start()

    def _apply_packages(self, packages: list[UpgradablePackage], verified: bool) -> bool:
        self._packages = packages
        for old_row in self._package_rows:
            self._packages_group.remove(old_row)
        self._package_rows.clear()

        if verified:
            self._last_checked = datetime.now().strftime("%H:%M")

        count = len(packages)
        self._hero_icon_box.remove_css_class("hero-icon-ok")
        self._hero_icon_box.remove_css_class("hero-icon-update")

        if count == 0:
            self._hero_icon_box.add_css_class("hero-icon-ok")
            self._status_icon.set_from_icon_name("emblem-ok-symbolic")
            self._status_title.set_text("Tu sistema está al día")
            if verified:
                self._status_subtitle.set_text(
                    f"Última comprobación: {self._last_checked} · No hay paquetes pendientes."
                )
            else:
                self._status_subtitle.set_text(
                    "Sin actualizaciones en caché · Pulsa «Buscar actualizaciones» para verificar."
                )
            self._packages_group.set_visible(False)
            self._upgrade_button.set_sensitive(False)
            return False

        self._hero_icon_box.add_css_class("hero-icon-update")
        self._status_icon.set_from_icon_name("software-update-available-symbolic")
        title = "1 actualización disponible" if count == 1 else f"{count} actualizaciones disponibles"
        self._status_title.set_text(title)
        suffix = f"Última comprobación: {self._last_checked}" if self._last_checked else "Detectadas desde caché de APT"
        self._status_subtitle.set_text(f"{suffix} · Listo para actualizar con Polkit.")
        self._packages_group.set_visible(True)

        for pkg in packages:
            row = Adw.ActionRow()
            row.set_title(GLib.markup_escape_text(pkg.name))
            row.set_subtitle(GLib.markup_escape_text(f"{pkg.suite} · {pkg.arch}"))

            ver_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            ver_box.set_valign(Gtk.Align.CENTER)

            old_lbl = Gtk.Label(label=pkg.current_version)
            old_lbl.add_css_class("version-old")
            ver_box.append(old_lbl)

            arrow = Gtk.Label(label="→")
            arrow.add_css_class("dim-label")
            ver_box.append(arrow)

            new_lbl = Gtk.Label(label=pkg.new_version)
            new_lbl.add_css_class("version-new")
            ver_box.append(new_lbl)

            row.add_suffix(ver_box)
            self._packages_group.add(row)
            self._package_rows.append(row)

        self._upgrade_button.set_sensitive(not self._busy)
        return False

    def _on_check_clicked(self, _button: Gtk.Button) -> None:
        if self._busy:
            return
        self._begin_operation("Buscando actualizaciones…")

        def on_log(line: str) -> None:
            GLib.idle_add(self._append_log, line)

        def on_progress(fraction: float, status: str) -> None:
            GLib.idle_add(self._update_progress, fraction, status)

        def worker() -> None:
            result = self.updater.check_updates(on_log=on_log, on_progress=on_progress)
            GLib.idle_add(self._on_check_done, result)

        threading.Thread(target=worker, daemon=True).start()

    def _on_check_done(self, result: UpdateCommandResult) -> bool:
        self._end_operation(result.success, result.message)
        if result.success:
            self._apply_packages(result.packages, verified=True)
        else:
            self._log_expander.set_expanded(True)
        return False

    def _on_upgrade_clicked(self, _button: Gtk.Button) -> None:
        if self._busy or not self._packages:
            return
        self._begin_operation("Actualizando paquetes del sistema…")

        def on_log(line: str) -> None:
            GLib.idle_add(self._append_log, line)

        def on_progress(fraction: float, status: str) -> None:
            GLib.idle_add(self._update_progress, fraction, status)

        def worker() -> None:
            result = self.updater.upgrade_all(on_log=on_log, on_progress=on_progress)
            GLib.idle_add(self._on_upgrade_done, result)

        threading.Thread(target=worker, daemon=True).start()

    def _on_upgrade_done(self, result: UpdateCommandResult) -> bool:
        self._end_operation(result.success, result.message)
        if result.success:
            self._apply_packages(result.packages, verified=True)
        else:
            self._log_expander.set_expanded(True)
        return False

    def _on_autoremove_clicked(self, _button: Gtk.Button) -> None:
        if self._busy:
            return
        self._set_busy(True)

        def worker() -> None:
            removable = self.updater.list_autoremovable()
            GLib.idle_add(self._confirm_autoremove, removable)

        threading.Thread(target=worker, daemon=True).start()

    def _confirm_autoremove(self, removable: list[str]) -> bool:
        self._set_busy(False)
        if not removable:
            self._toast("No hay paquetes huérfanos para eliminar.")
            return False

        preview = "\n".join(f"• {pkg}" for pkg in removable[:30])
        if len(removable) > 30:
            preview += f"\n… y {len(removable) - 30} más."

        root = self.get_root()
        parent = root if isinstance(root, Gtk.Window) else None
        dialog = Adw.MessageDialog(
            transient_for=parent,
            heading=f"¿Eliminar {len(removable)} paquetes huérfanos?",
            body=(
                "Se ejecutará apt-get autoremove mediante Polkit para eliminar "
                f"dependencias que ya no son necesarias:\n\n{preview}"
            ),
        )
        dialog.add_response("cancel", "Cancelar")
        dialog.add_response("clean", "Limpiar")
        dialog.set_response_appearance("clean", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.connect("response", self._on_autoremove_confirmed)
        dialog.present()
        return False

    def _on_autoremove_confirmed(self, dialog: Adw.MessageDialog, response: str) -> None:
        dialog.destroy()
        if response != "clean":
            return

        self._begin_operation("Eliminando paquetes huérfanos…")

        def on_log(line: str) -> None:
            GLib.idle_add(self._append_log, line)

        def on_progress(fraction: float, status: str) -> None:
            GLib.idle_add(self._update_progress, fraction, status)

        def worker() -> None:
            result = self.updater.autoremove(on_log=on_log, on_progress=on_progress)
            GLib.idle_add(self._end_operation, result.success, result.message)

        threading.Thread(target=worker, daemon=True).start()

    def _begin_operation(self, status_text: str) -> None:
        self._clear_log()
        self._progress_box.set_visible(True)
        self._progress_label.set_text(status_text)
        self._progress_label.set_visible(True)
        self._progress_bar.set_visible(True)
        self._progress_bar.set_fraction(0.05)
        self._set_busy(True)

    def _end_operation(self, success: bool, message: str) -> bool:
        self._set_busy(False)
        self._progress_bar.set_visible(False)
        buf = self._log_view.get_buffer()
        has_logs = buf.get_char_count() > 0

        if success:
            self._progress_bar.set_fraction(1.0)
            self._progress_label.set_visible(False)
            self._progress_box.set_visible(has_logs)
        else:
            self._progress_label.set_text(f"Error: {message}")
            self._progress_label.set_visible(True)
            self._progress_box.set_visible(True)
            self._log_expander.set_expanded(True)

        self._toast(message)
        return False

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._check_button.set_sensitive(not busy)
        self._autoremove_button.set_sensitive(not busy)
        self._upgrade_button.set_sensitive((not busy) and bool(self._packages))

    def _update_progress(self, fraction: float, status: str) -> bool:
        self._progress_bar.set_fraction(fraction)
        self._progress_label.set_text(status)
        return False

    def _append_log(self, line: str) -> bool:
        buf = self._log_view.get_buffer()
        buf.insert(buf.get_end_iter(), line + "\n")
        mark = buf.create_mark(None, buf.get_end_iter(), False)
        self._log_view.scroll_to_mark(mark, 0.0, False, 0.0, 1.0)
        buf.delete_mark(mark)
        return False

    def _clear_log(self) -> None:
        self._log_view.get_buffer().set_text("")
