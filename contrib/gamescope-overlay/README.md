# G-Helper Gamescope overlay

User-session overlay for the Z13 G-Helper control daemon. It is a separate UI
process and sends commands to the existing same-user control socket. It does
not start another hardware-control daemon or open the SMU mailbox itself.

## Installation

Install Python 3, PyQt6, python-xlib and python-evdev using your distribution's
package manager, and enable the Z13 `ghelper-control.service`. From this directory:

```sh
sh ./install-user.sh
systemctl --user enable --now ghelper-gamescope-overlay.service
```

The service is tied to `gamescope-session.target`. Install it from a Gamescope
session to start it immediately. It is an optional Z13-specific frontend and is
not part of the upstream application's standard installer.

The Z13 M4 emits `MSC_SCAN=0xFFFF01` followed by `KEY_PROG3` from the
`Asus WMI hotkeys` input device. A matching key press toggles the panel. Escape
and the close button also close it. The service runs
only while `gamescope-session.target` is active.

Select a physical controller and enable `捕获手柄` to give its input to the
panel. While captured, that device's events do not reach the game. D-pad
navigates, A activates, B closes and releases the device, and the shoulder
buttons move focus. Closing the panel or disabling the switch releases the
device. Virtual controllers are excluded from the selection. While the panel
is visible and capture is off, VIEW / SELECT requests capture through a
non-exclusive listener. That initiating button press can also reach Steam or
the game.

The screen reports the backend's response. Power fields are draft requests
until explicitly submitted. The backend response can include command status
and the 250 ms PM-table readback. A later retained reading and live APU power
are currently not exposed by this control socket and are shown as unavailable.
`hardware_co=unknown` is an unknown reading, not an applied offset.

The service loads the installed frontend from `~/.local/share/ghelper-gamescope-overlay`.
The frontend looks for Gamescope's Xwayland display at startup and
retries input-device discovery after a failure. It does not poll hardware when
the overlay is closed.

To stop the overlay without affecting the G-Helper control daemon:

```sh
systemctl --user stop ghelper-gamescope-overlay.service
```

## Isolated input testing

`test_virtual_ui.py --gamescope-real-evdev` is intended to run as the child
of a private headless Gamescope. It creates an MSC-only uinput device rather
than using a real controller. A test adapter maps those synthetic events to
controller actions while the real kernel evdev grab and ungrab are exercised.
The test checks that a second reader cannot see events during the grab and can
see them again after release. The default test uses XTest for the Qt button.
When `GHELPER_EI_TEST=1` and `test_ei_click` is built against libei, the test
instead routes a pointer event through the isolated Gamescope compositor. It
does not validate physical touch, controller hardware or Steam itself.
