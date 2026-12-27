#!/bin/sh
set -eu
src=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
data="$HOME/.local/share/ghelper-gamescope-overlay"
units="$HOME/.config/systemd/user"
python3 -c 'import evdev, Xlib, PyQt6.QtWidgets'
python3 -m py_compile "$src/overlay.py"
install -d -m 0755 "$data" "$units"
install -m 0644 "$src/overlay.py" "$data/overlay.py"
install -m 0644 "$src/ghelper-gamescope-overlay.service" "$units/ghelper-gamescope-overlay.service"
systemctl --user daemon-reload
printf '%s\n' 'Installed. Start with systemctl --user start ghelper-gamescope-overlay.service'
