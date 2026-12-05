"""
redragon.py — нативный Linux-драйвер конфигурации мыши REDRAGON M808-RGB
(VID 0x04D9, PID 0xFC5F, контроллер Holtek).

Протокол восстановлен по дизассемблеру RDCfg.exe (официальное ПО) и
сверен с независимым реверсом семейства Holtek (dokutan/mouse_m908,
ernesto-elsaesser/usb-mouse-config).

Транспорт: hidraw feature-репорты на вендорном HID-интерфейсе (input2):
  report ID 2 — 16 байт, report ID 3 — 64 байта.
Формат пакета: [report_id, opcode, addr_lo, addr_hi, n, 0, 0, 0, data...]
  opcode F5 — блокировка записи (0=unlock, 1=lock)
  opcode F2 — установить адрес чтения; ответ приходит в feature-репорте,
              данные начинаются с байта 8
  opcode F3 — запись n байт по адресу
  opcode F1 — применить изменения (commit), байт 3 = маска подсистемы

Зависимости: только стандартная библиотека Python 3.
"""

import fcntl
import glob
import os
import time

VENDOR_ID = 0x04D9
PRODUCT_ID = 0xFC5F  # M808-RGB (fw 1.x); M998-RGB — тот же PID, fw 2.x

PROFILES = 5
BUTTONS = 7  # M808: ЛКМ, ПКМ, СКМ, DPI+, DPI-, Back, Forward

# --- адреса памяти мыши (подтверждены по RDCfg.exe) ---
ADR_SCROLL = 0x0020      # 5 профилей x 2 байта (скорость прокрутки)
ADR_ACTIVE = 0x002C      # активный профиль [idx, 0]
ADR_POLLRATE_0 = 0x0032  # профили 0..2, по 2 байта
ADR_POLLRATE_3 = 0x0038  # профили 3..4, по 2 байта
ADR_KEYMAP_MODE = 0x003E  # [0, 0] — обычный режим кнопок (не макрос)
# текущая ступень DPI профиля p: PROFILE_BASE[p]+2
# число ступеней: PROFILE_BASE[p]+0
PROFILE_BASE = [0x0040, 0x0100, 0x01B0, 0x0260, 0x0310]
# DPI профиля p: base+4 + 6*ступень, 5 байт [used, x_lo, x_hi, y_lo, y_hi]
# Кнопки профиля p: base+0x42 + 4*слот, 4 байта [type, modifier, key, extra]
ADR_LED_MODE = 0x0446    # [flag, 0] — режим подсветки (глобально)
ADR_LED_EFFECTS = 0x0449  # +8*p, 7 байт [R, G, B, mode_lo, 9-speed, mode_hi, bright]
ADR_MACRO = 0x0478       # +200*m — макросы (пока не используются)

# слоты памяти кнопок в порядке UI-кнопок 0..6
BUTTON_SLOT = [0, 1, 2, 5, 3, 4, 6]
BUTTON_NAMES = ["ЛКМ", "ПКМ", "СКМ (колесо)", "DPI +", "Forward (боковая)", "Back (боковая)", "DPI −"]

# commit-маски (opcode F1)
COMMIT_PROFILE = 0x01
COMMIT_DPI = 0x02
COMMIT_BUTTONS = 0x04
COMMIT_POLLRATE = 0x08
COMMIT_LED = 0x10

POLL_RATES = {1000: 1, 500: 2, 250: 4, 125: 8}
POLL_RATES_INV = {v: k for k, v in POLL_RATES.items()}

# Коды DPI: (lo, hi). Таблица из реверса прошивки Holtek.
DPI_CODES = {}
_dpi_table = """
200:04,0 300:06,0 400:09,0 500:0b,0 600:0d,0 700:0f,0 800:12,0 900:14,0
1000:16,0 1100:18,0 1200:1b,0 1300:1d,0 1400:1f,0 1500:21,0 1600:24,0
1700:26,0 1800:28,0 1900:2b,0 2000:2d,0 2100:2f,0 2200:31,0 2300:34,0
2400:36,0 2500:38,0 2600:3a,0 2700:3d,0 2800:3f,0 2900:41,0 3000:43,0
3100:46,0 3200:48,0 3300:4a,0 3400:4d,0 3500:4f,0 3600:51,0 3700:53,0
3800:56,0 3900:58,0 4000:5a,0 4100:5c,0 4200:5f,0 4300:61,0 4400:63,0
4500:66,0 4600:68,0 4700:6a,0 4800:6c,0 4900:6f,0 5000:71,0 5100:73,0
5200:75,0 5300:78,0 5400:7a,0 5500:7c,0 5600:7f,0 5700:81,0 5800:83,0
5900:85,0 6000:87,0 6100:8a,0 6200:8c,0 6400:48,1 6600:4a,1 6800:4d,1
7000:4f,1 7200:51,1 7400:53,1 7600:56,1 7800:58,1 8000:5a,1 8200:5c,1
8400:5f,1 8600:61,1 8800:63,1 9000:66,1 9200:68,1 9400:6a,1 9600:6c,1
9800:6f,1 10000:71,1 10200:73,1 10400:75,1 10600:78,1 10800:7a,1
11000:7c,1 11200:7f,1 11400:81,1 11600:83,1 11800:85,1 12000:87,1
12200:8a,1 12400:8c,1
"""
for _tok in _dpi_table.split():
    _dpi, _code = _tok.split(":")
    _lo, _hi = _code.split(",")
    DPI_CODES[int(_dpi)] = (int(_lo, 16), int(_hi, 16))
DPI_CODES_INV = {v: k for k, v in DPI_CODES.items()}


def dpi_to_code(dpi):
    if dpi in DPI_CODES:
        return DPI_CODES[dpi]
    # промежуточные значения: код ~ dpi * 0.0225 (шаг сенсора)
    nearest = min(DPI_CODES, key=lambda d: abs(d - dpi))
    return DPI_CODES[nearest]


def code_to_dpi(lo, hi):
    return DPI_CODES_INV.get((lo, hi), round((lo + 256 * hi) / 0.0225))


# --- коды функций кнопок [type, modifier, key] ---
KEY_FUNCTIONS = {
    "left":            (0x81, 0, 0),
    "right":           (0x82, 0, 0),
    "middle":          (0x83, 0, 0),
    "back":            (0x84, 0, 0),
    "forward":         (0x85, 0, 0),
    "dpi_cycle":       (0x88, 0, 0),
    "dpi_down":        (0x89, 0, 0),
    "dpi_up":          (0x8A, 0, 0),
    "scroll_up":       (0x8B, 0, 0),
    "scroll_down":     (0x8C, 0, 0),
    "profile_switch":  (0x8D, 0, 0),
    "profile_next":    (0x94, 0, 0),
    "profile_prev":    (0x95, 0, 0),
    "poll_up":         (0x97, 0, 0),
    "poll_down":       (0x98, 0, 0),
    "led_mode_switch": (0x9B, 4, 0),
    "disabled":        (0x00, 0, 0),
    "media_play":      (0x8E, 1, 0xCD),
    "media_stop":      (0x8E, 1, 0xB7),
    "media_prev":      (0x8E, 1, 0xB6),
    "media_next":      (0x8E, 1, 0xB5),
    "media_vol_up":    (0x8E, 1, 0xE9),
    "media_vol_down":  (0x8E, 1, 0xEA),
    "media_mute":      (0x8E, 1, 0xE2),
}

# HID usage клавиш (подмножество; полный список — в README)
HID_KEYS = {
    "a": 0x04, "b": 0x05, "c": 0x06, "d": 0x07, "e": 0x08, "f": 0x09,
    "g": 0x0A, "h": 0x0B, "i": 0x0C, "j": 0x0D, "k": 0x0E, "l": 0x0F,
    "m": 0x10, "n": 0x11, "o": 0x12, "p": 0x13, "q": 0x14, "r": 0x15,
    "s": 0x16, "t": 0x17, "u": 0x18, "v": 0x19, "w": 0x1A, "x": 0x1B,
    "y": 0x1C, "z": 0x1D,
    "1": 0x1E, "2": 0x1F, "3": 0x20, "4": 0x21, "5": 0x22,
    "6": 0x23, "7": 0x24, "8": 0x25, "9": 0x26, "0": 0x27,
    "enter": 0x28, "esc": 0x29, "backspace": 0x2A, "tab": 0x2B,
    "space": 0x2C, "-": 0x2D, "=": 0x2E, "[": 0x2F, "]": 0x30,
    "\\": 0x31, ";": 0x33, "'": 0x34, "`": 0x35, ",": 0x36,
    ".": 0x37, "/": 0x38, "capslock": 0x39,
    "f1": 0x3A, "f2": 0x3B, "f3": 0x3C, "f4": 0x3D, "f5": 0x3E,
    "f6": 0x3F, "f7": 0x40, "f8": 0x41, "f9": 0x42, "f10": 0x43,
    "f11": 0x44, "f12": 0x45, "printscreen": 0x46, "scrolllock": 0x47,
    "pause": 0x48, "insert": 0x49, "home": 0x4A, "pageup": 0x4B,
    "delete": 0x4C, "end": 0x4D, "pagedown": 0x4E,
    "right": 0x4F, "left": 0x50, "down": 0x51, "up": 0x52,
}
MODIFIERS = {
    "ctrl": 0x01, "shift": 0x02, "alt": 0x04, "super": 0x08,
    "rctrl": 0x10, "rshift": 0x20, "ralt": 0x40, "rsuper": 0x80,
}

# --- режимы подсветки ---
# Карта составлена ЭМПИРИЧЕСКИ на M808-RGB (fw 1.22): запись [R,G,B,lo,9-speed,hi,br].
# Таблица из RDCfg.exe не совпала с этой прошивкой — проверено на устройстве.
LED_MODES = {
    0: {"name": "Статичный",          "lo": 1, "hi": 2},
    1: {"name": "Дыхание",            "lo": 1, "hi": 0},
    2: {"name": "Радуга",             "lo": 5, "hi": 1},
    3: {"name": "Волна (бегущие цвета)", "lo": 6, "hi": 1},
    4: {"name": "Вспышки по зонам",   "lo": 4, "hi": 1},
    5: {"name": "Выключена",          "lo": 0, "hi": 0},
    6: {"name": "Реактивный (при активности)", "lo": 7, "hi": 1},
}
#Brightness: 0..3 (проверено), speed: 1..9 (9 — самый быстрый)
# hi — субрежим: для lo=1: hi=0 дыхание, hi=1/2 статика, hi=3 выкл.


def led_mode_from_record(mode_lo, mode_hi):
    for ui, m in LED_MODES.items():
        if (m["lo"], m["hi"]) == (mode_lo, mode_hi):
            return ui
    if mode_lo == 1:
        return 0  # hi=1 — тоже статика
    for ui, m in LED_MODES.items():
        if m["lo"] == mode_lo:
            return ui
    return 0


class DeviceError(Exception):
    pass


def find_hidraw():
    """Найти /dev/hidrawN вендорного интерфейса (input2) мыши."""
    for node in sorted(glob.glob("/sys/class/hidraw/hidraw*")):
        dev = os.path.join(node, "device")
        try:
            with open(os.path.join(dev, "uevent")) as f:
                uevent = f.read()
        except OSError:
            continue
        if f"HID_ID=0003:{VENDOR_ID:08X}:{PRODUCT_ID:08X}" not in uevent:
            continue
        phys = ""
        for line in uevent.splitlines():
            if line.startswith("HID_PHYS="):
                phys = line.split("=", 1)[1]
        if phys.endswith("input2"):
            return "/dev/" + os.path.basename(node)
    raise DeviceError(
        "Мышь 04d9:fc5f не найдена среди hidraw-устройств. "
        "Проверьте подключение (lsusb) и права доступа."
    )


def _ioc(direction, size, nr):
    return (direction << 30) | (size << 16) | (0x48 << 8) | nr


class Mouse:
    def __init__(self, path=None):
        self.path = path or find_hidraw()
        try:
            self.fd = os.open(self.path, os.O_RDWR)
        except PermissionError:
            raise DeviceError(
                f"Нет доступа к {self.path}. Установите udev-правило: "
                "sudo bash install.sh (из каталога проекта), затем переподключите мышь."
            )
        self._IOC_SFEATURE = {}
        self._IOC_GFEATURE = {}

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # --- транспорт ---
    def _sfeature(self, buf):
        n = len(buf)
        if n not in self._IOC_SFEATURE:
            self._IOC_SFEATURE[n] = _ioc(3, n, 0x06)
        data = bytes(buf)
        res = fcntl.ioctl(self.fd, self._IOC_SFEATURE[n], data, True)
        if isinstance(res, int) and res < 0:
            raise DeviceError(f"HIDIOCSFEATURE вернул {res}")

    def _gfeature(self, report_id, length):
        if length not in self._IOC_GFEATURE:
            self._IOC_GFEATURE[length] = _ioc(3, length, 0x07)
        buf = bytearray(length)
        buf[0] = report_id
        fcntl.ioctl(self.fd, self._IOC_GFEATURE[length], buf, True)
        return bytes(buf)

    def _send16(self, payload):
        buf = bytearray(16)
        buf[: len(payload)] = payload
        self._sfeature(buf)
        time.sleep(0.01)

    def _send64(self, payload):
        buf = bytearray(64)
        buf[: len(payload)] = payload
        self._sfeature(buf)
        time.sleep(0.01)

    # --- протокол ---
    def unlock(self):
        self._send16([2, 0xF5, 0])

    def lock(self):
        self._send16([2, 0xF5, 1])

    def read(self, addr, n):
        # Прошивка округляет нечётные адреса вниз до чётных, поэтому всегда
        # читаем с чётного адреса и проверяем эхо адреса в заголовке ответа:
        # [02, n, addr_lo, 0x60+page, 08, 00, fa, fa, data...]
        out = bytearray()
        pos = 0
        while pos < n:
            a = addr + pos
            base = a & ~1
            skip = a & 1
            chunk = min(n - pos, 8 - skip)
            for _attempt in range(6):
                self._send16([2, 0xF2, base & 0xFF, (base >> 8) & 0xFF, 8])
                data = self._gfeature(2, 16)
                if data[2] == (base & 0xFF) and data[3] == 0x60 + ((base >> 8) & 0xFF):
                    out += data[8 + skip : 8 + skip + chunk]
                    break
                time.sleep(0.02)
            else:
                raise DeviceError(f"чтение {a:#06x}: устройство вернуло неверный адрес")
            pos += chunk
        return bytes(out)

    def write(self, addr, data):
        data = bytes(data)
        pos = 0
        while pos < len(data):
            chunk = data[pos : pos + 56]
            n = len(chunk)
            a = addr + pos
            hdr = [0xF3, a & 0xFF, (a >> 8) & 0xFF, n, 0, 0, 0]
            if n <= 8:
                self._send16([2] + hdr + list(chunk))
            else:
                self._send64([3] + hdr + list(chunk))
            pos += n

    def commit(self, mask):
        self._send16([2, 0xF1, 2, mask])

    # --- операции верхнего уровня (каждая в unlock/lock) ---
    def _op(self, fn, *args, **kwargs):
        self.unlock()
        try:
            return fn(*args, **kwargs)
        finally:
            self.lock()

    # активный профиль
    def get_active_profile(self):
        return self._op(lambda: self.read(ADR_ACTIVE, 1)[0])

    def set_active_profile(self, idx):
        if not 0 <= idx < PROFILES:
            raise ValueError("профиль 0..4")

        def do():
            self.write(ADR_ACTIVE, [idx, 0])
            self.commit(COMMIT_PROFILE)
            time.sleep(0.1)

        self._op(do)

    # частота опроса
    def get_poll_rates(self):
        def do():
            a = self.read(ADR_POLLRATE_0, 6)
            b = self.read(ADR_POLLRATE_3, 4)
            return [a[i] for i in range(0, 6, 2)] + [b[i] for i in range(0, 4, 2)]

        return self._op(do)

    def set_poll_rate(self, profile, hz):
        if hz not in POLL_RATES:
            raise ValueError(f"частота должна быть одной из {sorted(POLL_RATES, reverse=True)}")
        code = POLL_RATES[hz]

        def do():
            if profile < 3:
                cur = bytearray(self.read(ADR_POLLRATE_0, 6))
                cur[profile * 2] = code
                self.write(ADR_POLLRATE_0, cur)
            else:
                cur = bytearray(self.read(ADR_POLLRATE_3, 4))
                cur[(profile - 3) * 2] = code
                self.write(ADR_POLLRATE_3, cur)
            self.commit(COMMIT_POLLRATE)
            time.sleep(0.05)

        self._op(do)

    # прокрутка
    def get_scroll_speeds(self):
        return self._op(lambda: list(self.read(ADR_SCROLL, 10)[::2]))

    def set_scroll_speed(self, profile, speed):
        if not 1 <= speed <= 9:
            raise ValueError("скорость прокрутки 1..9")

        def do():
            cur = bytearray(self.read(ADR_SCROLL, 10))
            cur[profile * 2] = speed
            self.write(ADR_SCROLL, cur)
            time.sleep(0.1)

        self._op(do)

    # DPI
    def get_dpis(self, profile):
        """Список из 5 ступеней: dict(used, x, y) в DPI."""
        base = PROFILE_BASE[profile] + 4

        def do():
            raw = self.read(base, 30)
            stages = []
            for i in range(5):
                rec = raw[i * 6 : i * 6 + 5]
                used, xlo, xhi, ylo, yhi = rec
                stages.append(
                    {
                        "used": bool(used),
                        "x": code_to_dpi(xlo, xhi),
                        "y": code_to_dpi(ylo, yhi),
                        "raw": list(rec),
                    }
                )
            return stages

        return self._op(do)

    def set_dpis(self, profile, stages):
        """stages: список до 5 dict(used, x, y) — значения DPI."""
        base = PROFILE_BASE[profile] + 4
        if not any(s.get("used", True) for s in stages):
            raise ValueError("нельзя отключить все ступени DPI — мышь перестанет двигаться")

        def do():
            for i in range(5):
                if i < len(stages):
                    s = stages[i]
                    xlo, xhi = dpi_to_code(int(s["x"]))
                    ylo, yhi = dpi_to_code(int(s.get("y", s["x"])))
                    rec = [1 if s.get("used", True) else 0, xlo, xhi, ylo, yhi]
                else:
                    rec = [0, 0, 0, 0, 0]
                self.write(base + 6 * i, rec)
            self._apply()

        self._op(do)

    def get_dpi_index(self, profile):
        return self._op(lambda: self.read(PROFILE_BASE[profile] + 2, 1)[0])

    def set_dpi_index(self, profile, idx):
        if not 0 <= idx < 5:
            raise ValueError("ступень 0..4")

        def do():
            self.write(PROFILE_BASE[profile] + 2, [idx])
            self.commit(COMMIT_DPI)

        self._op(do)

    # кнопки
    def get_keymap(self, profile):
        """Список из 6 записей [type, modifier, key, extra] в порядке UI-кнопок."""
        base = PROFILE_BASE[profile] + 0x42

        def do():
            out = []
            for ui in range(BUTTONS):
                slot = BUTTON_SLOT[ui]
                out.append(list(self.read(base + 4 * slot, 4)))
            return out

        return self._op(do)

    def set_keymap(self, profile, codes):
        """codes: список из 6 записей [type, modifier, key] (порядок UI-кнопок)."""
        if len(codes) != BUTTONS:
            raise ValueError(f"нужно {BUTTONS} записей")
        if not any(c[0] == 0x81 for c in codes):
            raise ValueError("хотя бы одна кнопка должна быть ЛКМ (left)")
        base = PROFILE_BASE[profile] + 0x42

        def do():
            self.write(ADR_KEYMAP_MODE, [0, 0])
            for ui, code in enumerate(codes):
                slot = BUTTON_SLOT[ui]
                rec = list(code[:3]) + [0]
                self.write(base + 4 * slot, rec)
            self._apply()

        self._op(do)

    def _apply(self):
        """Полное применение настроек.

        Эмпирически установлено: LED-контроллер перечитывает настройки только
        после события смены индекса DPI (запись base+2 + commit 0x02) —
        как при физическом нажатии кнопки DPI. Поэтому перезаписываем
        текущий индекс и отправляем полную последовательность commit,
        как это делает официальное ПО (SendButtonRefesh).
        """
        for mask in (COMMIT_BUTTONS, COMMIT_PROFILE, COMMIT_DPI, COMMIT_POLLRATE, COMMIT_LED):
            self.commit(mask)
            time.sleep(0.05)
        idx = self.read(PROFILE_BASE[self.get_active_profile_unlocked()] + 2, 1)[0]
        self.write(PROFILE_BASE[self.get_active_profile_unlocked()] + 2, [idx])
        self.commit(COMMIT_DPI)

    def get_active_profile_unlocked(self):
        return self.read(ADR_ACTIVE, 1)[0]

    # подсветка
    def get_led(self, profile):
        def do():
            rec = list(self.read(ADR_LED_EFFECTS + 8 * profile, 7))
            r, g, b, lo, speed_inv, hi, bright = rec
            return {
                "r": r, "g": g, "b": b,
                "mode": led_mode_from_record(lo, hi),
                "speed": 9 - speed_inv,
                "brightness": bright,
                "raw": rec,
            }

        return self._op(do)

    def set_led(self, profile, mode, r, g, b, brightness=3, speed=5):
        if mode not in LED_MODES:
            raise ValueError(f"режим должен быть одним из {sorted(LED_MODES)}")
        if not 0 <= brightness <= 3:
            raise ValueError("яркость 0..3")
        if not 1 <= speed <= 9:
            raise ValueError("скорость 1..9")
        m = LED_MODES[mode]
        rec = [r & 0xFF, g & 0xFF, b & 0xFF, m["lo"], 9 - speed, m["hi"], brightness]

        def do():
            self.write(ADR_LED_MODE, [0, 0])
            self.write(ADR_LED_EFFECTS + 8 * profile, rec)
            self._apply()

        self._op(do)

    # полный дамп известных регионов памяти
    def dump(self):
        def do():
            regions = {}
            regions["0x0000-0x00FF"] = list(self.read(0x0000, 64)) + list(self.read(0x0040, 64)) + list(self.read(0x0080, 64)) + list(self.read(0x00C0, 64))
            for p, base in enumerate(PROFILE_BASE):
                regions[f"profile{p}_0x{base:04X}"] = list(self.read(base, 64)) + list(self.read(base + 64, 64)) + list(self.read(base + 128, 64))
            regions["led_0x0440"] = list(self.read(0x0440, 64))
            return regions

        return self._op(do)


def describe_key(code):
    """Человекочитаемое описание записи кнопки."""
    t, mod, key = code[0], code[1], code[2]
    for name, c in KEY_FUNCTIONS.items():
        if (t, mod, key) == c:
            return name
    if t == 0x90:
        inv = {v: k for k, v in HID_KEYS.items()}
        return f"key:{inv.get(key, hex(key))}"
    if t == 0x8F:
        mods = "+".join(n for n, b in MODIFIERS.items() if mod & b) or "none"
        inv = {v: k for k, v in HID_KEYS.items()}
        return f"combo:{mods}+{inv.get(key, hex(key))}"
    if t == 0x91:
        return "macro"
    return f"raw:{t:02x},{mod:02x},{key:02x}"


def parse_key(spec):
    """Разобрать спецификацию кнопки: имя функции, key:<k>, combo:<m1>+<m2>+<k>."""
    if spec in KEY_FUNCTIONS:
        return list(KEY_FUNCTIONS[spec])
    if spec.startswith("key:"):
        k = spec[4:].lower()
        if k not in HID_KEYS:
            raise ValueError(f"неизвестная клавиша {k}")
        return [0x90, 0, HID_KEYS[k]]
    if spec.startswith("combo:"):
        parts = spec[6:].lower().split("+")
        key = parts[-1]
        if key not in HID_KEYS:
            raise ValueError(f"неизвестная клавиша {key}")
        mod = 0
        for p in parts[:-1]:
            if p not in MODIFIERS:
                raise ValueError(f"неизвестный модификатор {p}")
            mod |= MODIFIERS[p]
        return [0x8F, mod, HID_KEYS[key]]
    if spec.startswith("raw:"):
        return [int(x, 16) for x in spec[4:].split(",")]
    raise ValueError(f"неизвестная функция кнопки: {spec}")