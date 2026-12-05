#!/usr/bin/env python3
"""rdctl — CLI для настройки REDRAGON M808-RGB под Linux.

Примеры:
  rdctl.py info
  rdctl.py show --profile 0
  rdctl.py profile 1
  rdctl.py dpi 0 400 800 1600 3200 6400
  rdctl.py poll 0 1000
  rdctl.py led 0 --mode 0 --color ff0000 --brightness 2 --speed 5
  rdctl.py button 0 4 combo:ctrl+c
  rdctl.py dump backup.json
"""

import argparse
import json
import sys

import redragon as rd


def fmt_poll(code):
    return f"{rd.POLL_RATES_INV.get(code, '?')}Hz (code {code})"


def cmd_info(m, args):
    print(f"Устройство: {m.path}")
    print(f"VID:PID = {rd.VENDOR_ID:04x}:{rd.PRODUCT_ID:04x} (REDRAGON M808-RGB)")
    print(f"Активный профиль: {m.get_active_profile()}")


def cmd_show(m, args):
    p = args.profile
    print(f"=== Профиль {p} ===")
    print(f"Активный профиль мыши: {m.get_active_profile()}")
    print(f"Частота опроса: {fmt_poll(m.get_poll_rates()[p])}")
    print(f"Скорость прокрутки: {m.get_scroll_speeds()[p]}")
    print(f"Текущая ступень DPI: {m.get_dpi_index(p)}")
    print("Ступени DPI:")
    for i, s in enumerate(m.get_dpis(p)):
        mark = "*" if s["used"] else " "
        print(f"  {mark}{i}: X={s['x']} Y={s['y']}  raw={s['raw']}")
    led = m.get_led(p)
    mode = rd.LED_MODES.get(led["mode"], {}).get("name", "?")
    print(
        f"Подсветка: режим={led['mode']} ({mode}) "
        f"цвет=#{led['r']:02x}{led['g']:02x}{led['b']:02x} "
        f"яркость={led['brightness']} скорость={led['speed']} raw={led['raw']}"
    )
    print("Кнопки:")
    for ui, code in enumerate(m.get_keymap(p)):
        print(f"  {ui} {rd.BUTTON_NAMES[ui]:20s} -> {rd.describe_key(code)}  {code}")


def cmd_profile(m, args):
    m.set_active_profile(args.index)
    print(f"Активный профиль переключён на {args.index}")


def cmd_dpi(m, args):
    stages = [{"used": True, "x": d, "y": d} for d in args.values]
    m.set_dpis(args.profile, stages)
    print(f"Профиль {args.profile}: DPI = {args.values}")
    for i, s in enumerate(m.get_dpis(args.profile)):
        print(f"  проверка {i}: X={s['x']} Y={s['y']} used={s['used']}")


def cmd_poll(m, args):
    m.set_poll_rate(args.profile, args.hz)
    print(f"Профиль {args.profile}: частота опроса {args.hz}Hz")
    print(f"  проверка: {fmt_poll(m.get_poll_rates()[args.profile])}")


def cmd_scroll(m, args):
    m.set_scroll_speed(args.profile, args.speed)
    print(f"Профиль {args.profile}: скорость прокрутки {args.speed}")


def cmd_led(m, args):
    r, g, b = 0, 0, 0
    if args.color:
        c = args.color.lstrip("#")
        if len(c) != 6:
            sys.exit("цвет должен быть RRGGBB")
        r, g, b = int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)
    m.set_led(args.profile, args.mode, r, g, b, args.brightness, args.speed)
    led = m.get_led(args.profile)
    print(f"Профиль {args.profile}: подсветка установлена, проверка: {led}")


def cmd_button(m, args):
    codes = m.get_keymap(args.profile)
    codes[args.button] = rd.parse_key(args.function)
    m.set_keymap(args.profile, codes)
    print(f"Профиль {args.profile}, кнопка {args.button} ({rd.BUTTON_NAMES[args.button]}): {args.function}")
    print(f"  проверка: {m.get_keymap(args.profile)[args.button]}")


def cmd_dump(m, args):
    data = m.dump()
    with open(args.file, "w") as f:
        json.dump(data, f, indent=1)
    print(f"Дамп сохранён в {args.file}")


def cmd_raw_read(m, args):
    data = m._op(lambda: m.read(args.addr, args.n))
    print(" ".join(f"{b:02x}" for b in data))


def main():
    ap = argparse.ArgumentParser(description="Настройка REDRAGON M808-RGB под Linux")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("info").set_defaults(fn=cmd_info)

    sp = sub.add_parser("show"); sp.add_argument("--profile", type=int, default=0); sp.set_defaults(fn=cmd_show)

    sp = sub.add_parser("profile"); sp.add_argument("index", type=int); sp.set_defaults(fn=cmd_profile)

    sp = sub.add_parser("dpi"); sp.add_argument("profile", type=int); sp.add_argument("values", type=int, nargs="+"); sp.set_defaults(fn=cmd_dpi)

    sp = sub.add_parser("poll"); sp.add_argument("profile", type=int); sp.add_argument("hz", type=int, choices=[125, 250, 500, 1000]); sp.set_defaults(fn=cmd_poll)

    sp = sub.add_parser("scroll"); sp.add_argument("profile", type=int); sp.add_argument("speed", type=int); sp.set_defaults(fn=cmd_scroll)

    sp = sub.add_parser("led")
    sp.add_argument("profile", type=int)
    sp.add_argument("--mode", type=int, required=True, help="0 статичный, 1 дыхание, 2 радуга, 3 волна, 4 вспышки по зонам, 5 выкл, 6 реактивный")
    sp.add_argument("--color", default="ff0000")
    sp.add_argument("--brightness", type=int, default=3)
    sp.add_argument("--speed", type=int, default=5)
    sp.set_defaults(fn=cmd_led)

    sp = sub.add_parser("button")
    sp.add_argument("profile", type=int)
    sp.add_argument("button", type=int, help="0 ЛКМ, 1 ПКМ, 2 СКМ, 3 DPI+, 4 Forward, 5 Back, 6 DPI-")
    sp.add_argument("function", help="left/right/middle/back/forward/dpi_cycle/dpi_up/dpi_down/profile_switch/key:<k>/combo:<mods>+<k>")
    sp.set_defaults(fn=cmd_button)

    sp = sub.add_parser("dump"); sp.add_argument("file"); sp.set_defaults(fn=cmd_dump)

    sp = sub.add_parser("rawread"); sp.add_argument("addr", type=lambda x: int(x, 0)); sp.add_argument("n", type=int); sp.set_defaults(fn=cmd_raw_read)

    args = ap.parse_args()
    try:
        with rd.Mouse() as m:
            args.fn(m, args)
    except rd.DeviceError as e:
        sys.exit(str(e))
    except PermissionError as e:
        sys.exit(f"Нет доступа: {e}. Выполните: sudo bash install.sh")


if __name__ == "__main__":
    main()