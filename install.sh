#!/usr/bin/env bash
# Установка udev-правила доступа к мыши REDRAGON (требует sudo).
set -euo pipefail
cd "$(dirname "$0")"
install -Dm644 99-redragon.rules /etc/udev/rules.d/99-redragon.rules
udevadm control --reload-rules
udevadm trigger --action=add --subsystem-match=hidraw || true
udevadm trigger --action=add --subsystem-match=usb || true
echo "Готово. Если доступа всё ещё нет — переподключите мышь (или перелогиньтесь)."