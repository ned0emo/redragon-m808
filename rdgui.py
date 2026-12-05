#!/usr/bin/env python3
"""rdgui — графический конфигуратор REDRAGON M808-RGB для Linux (GTK3).

Запуск: python3 rdgui.py
Зависимости: python3-gi (PyGObject), gir1.2-gtk-3.0 — стандартные для Ubuntu.
"""

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, Gdk, GLib

import redragon as rd

FUNC_CHOICES = [
    ("left", "ЛКМ"),
    ("right", "ПКМ"),
    ("middle", "СКМ (колесо)"),
    ("back", "Назад (браузер)"),
    ("forward", "Вперёд (браузер)"),
    ("dpi_cycle", "Цикл DPI"),
    ("dpi_up", "DPI +"),
    ("dpi_down", "DPI −"),
    ("scroll_up", "Прокрутка вверх"),
    ("scroll_down", "Прокрутка вниз"),
    ("profile_switch", "Переключение профиля"),
    ("profile_next", "Следующий профиль"),
    ("profile_prev", "Предыдущий профиль"),
    ("poll_up", "Частота опроса +"),
    ("poll_down", "Частота опроса −"),
    ("led_mode_switch", "Смена режима подсветки"),
    ("media_play", "Медиа: Play/Pause"),
    ("media_stop", "Медиа: Стоп"),
    ("media_prev", "Медиа: пред. трек"),
    ("media_next", "Медиа: след. трек"),
    ("media_vol_up", "Громкость +"),
    ("media_vol_down", "Громкость −"),
    ("media_mute", "Mute"),
    ("disabled", "Отключена"),
]
SPEC_BY_LABEL = {label: spec for spec, label in FUNC_CHOICES}
LABEL_BY_SPEC = {spec: label for spec, label in FUNC_CHOICES}


class Configurator(Gtk.Window):
    def __init__(self):
        super().__init__(title="REDRAGON M808-RGB — настройка")
        self.set_default_size(640, 560)
        self.set_border_width(10)
        self.mouse = None
        self.edit_profile = 0
        self.loading = False

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.add(root)

        # верхняя панель
        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        root.pack_start(top, False, False, 0)
        self.device_label = Gtk.Label(label="…")
        self.device_label.set_xalign(0)
        top.pack_start(self.device_label, True, True, 0)
        top.pack_start(Gtk.Label(label="Профиль:"), False, False, 0)
        self.profile_combo = Gtk.ComboBoxText()
        for p in range(rd.PROFILES):
            self.profile_combo.append_text(f"Профиль {p + 1}")
        self.profile_combo.set_active(0)
        self.profile_combo.connect("changed", self.on_profile_changed)
        top.pack_start(self.profile_combo, False, False, 0)
        refresh = Gtk.Button(label="Обновить")
        refresh.connect("clicked", lambda *_: self.load_all())
        top.pack_start(refresh, False, False, 0)

        self.notebook = Gtk.Notebook()
        root.pack_start(self.notebook, True, True, 0)
        self._build_dpi_tab()
        self._build_led_tab()
        self._build_buttons_tab()
        self._build_profile_tab()

        self.status = Gtk.Label(label="Готово")
        self.status.set_xalign(0)
        root.pack_start(self.status, False, False, 0)

        self.connect("destroy", Gtk.main_quit)
        self.open_device()

    # --- инфраструктура ---
    def open_device(self):
        try:
            self.mouse = rd.Mouse()
            self.device_label.set_text(
                f"Мышь: {self.mouse.path} (04d9:fc5f, M808-RGB)"
            )
            self.load_all()
        except rd.DeviceError as e:
            self.device_label.set_text("Мышь не найдена")
            self.set_status(str(e), error=True)

    def set_status(self, text, error=False):
        self.status.set_text(("⚠ " if error else "") + text)

    def run_op(self, fn, ok_msg):
        if not self.mouse:
            self.set_status("Нет подключения к мыши", error=True)
            return
        try:
            fn()
            self.set_status(ok_msg)
        except (rd.DeviceError, ValueError, OSError) as e:
            self.set_status(str(e), error=True)

    def on_profile_changed(self, combo):
        self.edit_profile = combo.get_active()
        self.load_all()

    def load_all(self):
        if not self.mouse or self.loading:
            return
        self.loading = True
        try:
            p = self.edit_profile
            # DPI
            stages = self.mouse.get_dpis(p)
            idx = self.mouse.get_dpi_index(p)
            for i, row in enumerate(self.dpi_rows):
                row["used"].set_active(stages[i]["used"])
                row["x"].set_value(stages[i]["x"])
                row["y"].set_value(stages[i]["y"])
                row["cur"].set_active(i == idx)
            # опрос
            rate = rd.POLL_RATES_INV.get(self.mouse.get_poll_rates()[p], 500)
            self.poll_combo.set_active_id(str(rate))
            # LED
            led = self.mouse.get_led(p)
            self.led_mode.set_active(led["mode"])
            rgba = Gdk.RGBA()
            rgba.parse(f"#{led['r']:02x}{led['g']:02x}{led['b']:02x}")
            self.led_color.set_rgba(rgba)
            self.led_bright.set_value(led["brightness"])
            self.led_speed.set_value(led["speed"])
            # кнопки
            km = self.mouse.get_keymap(p)
            for i, row in enumerate(self.btn_rows):
                spec = rd.describe_key(km[i])
                if spec in LABEL_BY_SPEC:
                    row["combo"].set_active_id(spec)
                    row["entry"].set_text("")
                else:
                    row["combo"].set_active(-1)
                    row["entry"].set_text(spec)
            # профиль
            active = self.mouse.get_active_profile()
            self.active_combo.set_active(active)
            self.scroll_spin.set_value(self.mouse.get_scroll_speeds()[p])
            self.set_status(f"Настройки профиля {p + 1} загружены (активен: {active + 1})")
        except (rd.DeviceError, OSError) as e:
            self.set_status(str(e), error=True)
        finally:
            self.loading = False

    # --- вкладка DPI ---
    def _build_dpi_tab(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_border_width(10)
        grid = Gtk.Grid()
        grid.set_row_spacing(6)
        grid.set_column_spacing(10)
        box.pack_start(grid, False, False, 0)
        for col, text in enumerate(["Ступень", "Вкл", "DPI X", "DPI Y", "Текущая"]):
            label = Gtk.Label(label=text)
            label.set_xalign(0)
            grid.attach(label, col, 0, 1, 1)
        self.dpi_rows = []
        group = None
        for i in range(5):
            used = Gtk.CheckButton()
            used.set_active(True)
            x = Gtk.SpinButton.new_with_range(200, 12400, 100)
            y = Gtk.SpinButton.new_with_range(200, 12400, 100)
            cur = Gtk.RadioButton.new_with_label_from_widget(group, "")
            if group is None:
                group = cur
            grid.attach(Gtk.Label(label=f"{i + 1}"), 0, i + 1, 1, 1)
            grid.attach(used, 1, i + 1, 1, 1)
            grid.attach(x, 2, i + 1, 1, 1)
            grid.attach(y, 3, i + 1, 1, 1)
            grid.attach(cur, 4, i + 1, 1, 1)
            self.dpi_rows.append({"used": used, "x": x, "y": y, "cur": cur})
        self.link_xy = Gtk.CheckButton(label="Связать X и Y")
        self.link_xy.set_active(True)
        box.pack_start(self.link_xy, False, False, 0)
        for i, row in enumerate(self.dpi_rows):
            row["x"].connect("value-changed", self._on_dpi_x_changed, i)

        poll_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        poll_box.pack_start(Gtk.Label(label="Частота опроса:"), False, False, 0)
        self.poll_combo = Gtk.ComboBoxText()
        for hz in (1000, 500, 250, 125):
            self.poll_combo.append(str(hz), f"{hz} Гц")
        self.poll_combo.set_active_id("500")
        poll_box.pack_start(self.poll_combo, False, False, 0)
        box.pack_start(poll_box, False, False, 0)

        apply_btn = Gtk.Button(label="Применить DPI и частоту опроса")
        apply_btn.connect("clicked", self.apply_dpi)
        box.pack_start(apply_btn, False, False, 0)
        self.notebook.append_page(box, Gtk.Label(label="DPI и опрос"))

    def _on_dpi_x_changed(self, spin, i):
        if self.link_xy.get_active() and not self.loading:
            self.dpi_rows[i]["y"].set_value(spin.get_value())

    def apply_dpi(self, *_):
        p = self.edit_profile
        stages = []
        cur_idx = 0
        for i, row in enumerate(self.dpi_rows):
            stages.append(
                {
                    "used": row["used"].get_active(),
                    "x": row["x"].get_value_as_int(),
                    "y": row["y"].get_value_as_int(),
                }
            )
            if row["cur"].get_active():
                cur_idx = i
        hz = int(self.poll_combo.get_active_id())

        def op():
            self.mouse.set_dpis(p, stages)
            self.mouse.set_dpi_index(p, cur_idx)
            self.mouse.set_poll_rate(p, hz)

        self.run_op(op, f"DPI и частота опроса применены к профилю {p + 1}")

    # --- вкладка LED ---
    def _build_led_tab(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_border_width(10)
        grid = Gtk.Grid()
        grid.set_row_spacing(8)
        grid.set_column_spacing(10)
        box.pack_start(grid, False, False, 0)

        grid.attach(Gtk.Label(label="Режим:", xalign=0), 0, 0, 1, 1)
        self.led_mode = Gtk.ComboBoxText()
        for ui, m in rd.LED_MODES.items():
            self.led_mode.append(str(ui), m["name"])
        self.led_mode.set_active(0)
        grid.attach(self.led_mode, 1, 0, 1, 1)

        grid.attach(Gtk.Label(label="Цвет:", xalign=0), 0, 1, 1, 1)
        self.led_color = Gtk.ColorButton()
        grid.attach(self.led_color, 1, 1, 1, 1)

        grid.attach(Gtk.Label(label="Яркость:", xalign=0), 0, 2, 1, 1)
        self.led_bright = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 3, 1)
        self.led_bright.set_draw_value(True)
        self.led_bright.set_hexpand(True)
        grid.attach(self.led_bright, 1, 2, 1, 1)

        grid.attach(Gtk.Label(label="Скорость:", xalign=0), 0, 3, 1, 1)
        self.led_speed = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 1, 9, 1)
        self.led_speed.set_draw_value(True)
        self.led_speed.set_hexpand(True)
        grid.attach(self.led_speed, 1, 3, 1, 1)

        hint = Gtk.Label(
            label="Цвет действует в режимах «Статичный» и «Дыхание».\n"
            "Скорость — для дыхания/радуги/волны (9 — быстрее всего)."
        )
        hint.set_xalign(0)
        box.pack_start(hint, False, False, 0)
        apply_btn = Gtk.Button(label="Применить подсветку")
        apply_btn.connect("clicked", self.apply_led)
        box.pack_start(apply_btn, False, False, 0)
        self.notebook.append_page(box, Gtk.Label(label="Подсветка"))

    def apply_led(self, *_):
        p = self.edit_profile
        mode = int(self.led_mode.get_active_id())
        rgba = self.led_color.get_rgba()
        r, g, b = int(rgba.red * 255), int(rgba.green * 255), int(rgba.blue * 255)
        bright = int(self.led_bright.get_value())
        speed = int(self.led_speed.get_value())
        self.run_op(
            lambda: self.mouse.set_led(p, mode, r, g, b, bright, speed),
            f"Подсветка применена к профилю {p + 1}",
        )

    # --- вкладка кнопки ---
    def _build_buttons_tab(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_border_width(10)
        grid = Gtk.Grid()
        grid.set_row_spacing(6)
        grid.set_column_spacing(10)
        box.pack_start(grid, False, False, 0)
        grid.attach(Gtk.Label(label="Кнопка", xalign=0), 0, 0, 1, 1)
        grid.attach(Gtk.Label(label="Функция", xalign=0), 1, 0, 1, 1)
        grid.attach(Gtk.Label(label="Своя функция (необязательно)", xalign=0), 2, 0, 1, 1)
        self.btn_rows = []
        for i, name in enumerate(rd.BUTTON_NAMES):
            label = Gtk.Label(label=name)
            label.set_xalign(0)
            combo = Gtk.ComboBoxText()
            for spec, lbl in FUNC_CHOICES:
                combo.append(spec, lbl)
            combo.set_active(0)
            entry = Gtk.Entry()
            entry.set_placeholder_text("key:f / combo:ctrl+shift+s / raw:90,00,04")
            entry.set_width_chars(28)
            grid.attach(label, 0, i + 1, 1, 1)
            grid.attach(combo, 1, i + 1, 1, 1)
            grid.attach(entry, 2, i + 1, 1, 1)
            self.btn_rows.append({"combo": combo, "entry": entry})
        hint = Gtk.Label(
            label="Своя функция: key:<клавиша> (например key:f),\n"
            "combo:<модификаторы>+<клавиша> (combo:ctrl+c), raw:<type>,<mod>,<key>.\n"
            "Клавиши: a-z, 0-9, f1-f12, enter, esc, space, tab, delete, стрелки и др."
        )
        hint.set_xalign(0)
        box.pack_start(hint, False, False, 0)
        apply_btn = Gtk.Button(label="Применить кнопки")
        apply_btn.connect("clicked", self.apply_buttons)
        box.pack_start(apply_btn, False, False, 0)
        self.notebook.append_page(box, Gtk.Label(label="Кнопки"))

    def apply_buttons(self, *_):
        p = self.edit_profile
        codes = []
        for row in self.btn_rows:
            custom = row["entry"].get_text().strip()
            spec = custom if custom else row["combo"].get_active_id()
            if not spec:
                self.set_status("Выберите функцию для каждой кнопки", error=True)
                return
            try:
                codes.append(rd.parse_key(spec))
            except ValueError as e:
                self.set_status(str(e), error=True)
                return
        self.run_op(
            lambda: self.mouse.set_keymap(p, codes),
            f"Кнопки применены к профилю {p + 1}",
        )

    # --- вкладка профили ---
    def _build_profile_tab(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_border_width(10)
        row1 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row1.pack_start(Gtk.Label(label="Активный профиль мыши:"), False, False, 0)
        self.active_combo = Gtk.ComboBoxText()
        for p in range(rd.PROFILES):
            self.active_combo.append_text(f"Профиль {p + 1}")
        self.active_combo.set_active(0)
        row1.pack_start(self.active_combo, False, False, 0)
        switch = Gtk.Button(label="Переключить")
        switch.connect("clicked", self.apply_active)
        row1.pack_start(switch, False, False, 0)
        box.pack_start(row1, False, False, 0)

        row2 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row2.pack_start(Gtk.Label(label="Скорость прокрутки (1..9):"), False, False, 0)
        self.scroll_spin = Gtk.SpinButton.new_with_range(1, 9, 1)
        row2.pack_start(self.scroll_spin, False, False, 0)
        scroll_btn = Gtk.Button(label="Применить")
        scroll_btn.connect("clicked", self.apply_scroll)
        row2.pack_start(scroll_btn, False, False, 0)
        box.pack_start(row2, False, False, 0)

        dump_btn = Gtk.Button(label="Сохранить дамп настроек в JSON…")
        dump_btn.connect("clicked", self.save_dump)
        box.pack_start(dump_btn, False, False, 0)

        info = Gtk.Label(
            label="Настройки хранятся в памяти мыши и работают на любом ПК.\n"
            "Профиль выбирается для редактирования в верхней панели."
        )
        info.set_xalign(0)
        box.pack_start(info, False, False, 0)
        self.notebook.append_page(box, Gtk.Label(label="Профили"))

    def apply_active(self, *_):
        idx = self.active_combo.get_active()
        self.run_op(
            lambda: self.mouse.set_active_profile(idx),
            f"Мышь переключена на профиль {idx + 1}",
        )

    def apply_scroll(self, *_):
        p = self.edit_profile
        v = self.scroll_spin.get_value_as_int()
        self.run_op(
            lambda: self.mouse.set_scroll_speed(p, v),
            f"Скорость прокрутки {v} применена к профилю {p + 1}",
        )

    def save_dump(self, *_):
        dialog = Gtk.FileChooserDialog(
            title="Сохранить дамп", parent=self, action=Gtk.FileChooserAction.SAVE
        )
        dialog.add_buttons(
            Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL,
            Gtk.STOCK_SAVE, Gtk.ResponseType.OK,
        )
        dialog.set_current_name("m808-backup.json")
        if dialog.run() == Gtk.ResponseType.OK:
            path = dialog.get_filename()
            import json

            try:
                data = self.mouse.dump()
                with open(path, "w") as f:
                    json.dump(data, f, indent=1)
                self.set_status(f"Дамп сохранён: {path}")
            except (rd.DeviceError, OSError) as e:
                self.set_status(str(e), error=True)
        dialog.destroy()


def main():
    win = Configurator()
    win.show_all()
    Gtk.main()


if __name__ == "__main__":
    main()