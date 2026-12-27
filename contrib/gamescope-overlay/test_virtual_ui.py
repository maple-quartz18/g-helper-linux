"""Exercise the overlay in a private Xvfb with a simulated input device."""
import os
import select
import subprocess
import sys
import time
import types
from pathlib import Path

from Xlib import X, Xatom, display


class FakeDevice:
    instances = []

    def __init__(self, path):
        self.path = path
        self.name = 'Asus WMI hotkeys' if 'asus-nb-wmi' in path else 'Test gamepad'
        self.fd, self.write_fd = os.pipe()
        self.grabbed = False
        self.events = []
        FakeDevice.instances.append(self)

    def capabilities(self):
        return {1: [304, 314]}

    def absinfo(self, code):
        return types.SimpleNamespace(min=0, max=65535)

    def grab(self):
        self.grabbed = True

    def ungrab(self):
        self.grabbed = False

    def read(self):
        os.read(self.fd, 1)
        events, self.events = self.events, []
        return events

    def emit(self, kind, code, value):
        self.events.append(types.SimpleNamespace(type=kind, code=code, value=value))
        os.write(self.write_fd, b'x')

    def close(self):
        os.close(self.fd)
        os.close(self.write_fd)


def main():
    use_real_evdev = sys.argv[1] == '--gamescope-real-evdev'
    use_gamescope = sys.argv[1] in ('--gamescope', '--gamescope-real-evdev')
    display_name = os.environ['DISPLAY'] if use_gamescope else ':77'
    server = None if use_gamescope else subprocess.Popen(
        [sys.argv[1], display_name, '-screen', '0', '1280x800x24', '-nolisten', 'tcp', '-ac'],
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        if server:
            for _ in range(100):
                if Path('/tmp/.X11-unix/X77').exists():
                    break
                if server.poll() is not None:
                    raise RuntimeError(server.stderr.read().decode())
                time.sleep(0.05)
            else:
                raise RuntimeError('private X server did not start')

        fake = types.ModuleType('evdev')
        ui = None
        if use_real_evdev:
            import evdev as real_evdev
            ui = real_evdev.UInput({real_evdev.ecodes.EV_MSC: [real_evdev.ecodes.MSC_SCAN]},
                                   name='GHelper isolated input test')
            time.sleep(.1)
            test_path = ui.device.path
            observer = real_evdev.InputDevice(test_path)

            class RealPad:
                def __init__(self, path):
                    self.dev = real_evdev.InputDevice(path)
                    self.name = 'Test gamepad'
                    self.fd = self.dev.fd
                    self.grabbed = False
                    self.events = []
                def capabilities(self):
                    return {1: [304, 314]}
                def absinfo(self, code):
                    return types.SimpleNamespace(min=0, max=65535)
                def grab(self):
                    self.dev.grab()
                    self.grabbed = True
                def ungrab(self):
                    self.dev.ungrab()
                    self.grabbed = False
                def emit(self, kind, code, value):
                    self.events.append(types.SimpleNamespace(type=kind, code=code, value=value))
                    ui.write(real_evdev.ecodes.EV_MSC, real_evdev.ecodes.MSC_SCAN, 1)
                    ui.syn()
                    time.sleep(.02)
                def read(self):
                    list(self.dev.read())
                    events, self.events = self.events, []
                    return events
                def close(self):
                    self.dev.close()

            fake.InputDevice = lambda path: FakeDevice(path) if 'asus-nb-wmi' in path else RealPad(path)
            fake.list_devices = lambda: [test_path]
        else:
            fake.InputDevice = FakeDevice
            fake.list_devices = lambda: ['/dev/input/event999']
        fake.ecodes = types.SimpleNamespace(EV_SYN=0, EV_KEY=1, EV_ABS=3, EV_MSC=4, MSC_SCAN=4, KEY_PROG3=202,
            BTN_SOUTH=304, BTN_EAST=305, BTN_TL=310, BTN_TR=311, BTN_SELECT=314, ABS_HAT0X=16, ABS_HAT0Y=17, ABS_X=0, ABS_Y=1)
        sys.modules['evdev'] = fake
        os.environ['DISPLAY'] = display_name

        # A simulated Steam window provides observable focus/overlay attributes.
        conn = display.Display(display_name)
        root = conn.screen().root
        steam = root.create_window(0, 0, 1280, 800, 0, conn.screen().root_depth,
                                   X.InputOutput, X.CopyFromParent)
        steam.set_wm_class('steam', 'Steam')
        focus = conn.intern_atom('STEAM_INPUT_FOCUS')
        overlay = conn.intern_atom('STEAM_OVERLAY')
        steam.change_property(focus, Xatom.CARDINAL, 32, [1])
        steam.change_property(overlay, Xatom.CARDINAL, 32, [1])
        steam.map()
        conn.sync()

        source = Path(__file__).with_name('overlay.py').read_text()
        source = source.replace('    name = gamescope_display()', '    name = os.environ["DISPLAY"]', 1)
        if use_real_evdev:
            source = source.replace("and '/virtual/' not in realpath:", "and ('/virtual/' not in realpath or path == test_path):", 1)
        source = source.replace('    return app.exec()', '''    overlay.refresh = lambda: None
    def checks():
        try:
            overlay.device.emit(4, 4, 179)
            overlay.device.emit(1, 202, 1)
            overlay.device.emit(0, 0, 0)
            overlay.on_input()
            assert not overlay.isVisible(), 'non-M4 PROG3 opened the panel'
            overlay.device.emit(4, 4, 0xFFFF01)
            overlay.device.emit(1, 202, 1)
            overlay.on_input()
            overlay.enable_overlay()
            overlay.connection.sync()
            app.processEvents()
            calls = []
            overlay.call = lambda *args: calls.append(args)
            overlay.first_action.click()
            submit = next(button for button in overlay.findChildren(QtWidgets.QPushButton)
                          if button.text() == '提交功耗请求')
            submit.click()
            assert calls == [('command', '--mode', 'silent'), ('power', 'ppt', '80', '90', '90')], calls
            overlay.on_result('power', 0, '{"Request":{"Spl":80},"First":{"Spl":79.5},"Latest":null}')
            assert '79.5' in overlay.power.text() and '未提供' in overlay.power.text()
            overlay.grab().save(str(Path(__file__).with_name('overlay-virtual.png')))
            assert overlay.isVisible()
            assert overlay.pad_list.count() == 1
            assert list(steam.get_full_property(focus, Xatom.CARDINAL).value) == [0]
            from Xlib.ext import xtest
            point = overlay.pad_toggle.mapToGlobal(QtCore.QPoint(8, overlay.pad_toggle.height() // 2))
            if os.environ.get('GHELPER_EI_TEST') == '1':
                app.processEvents()
                time.sleep(.4)
                import subprocess
                subprocess.run([str(Path(__file__).with_name('test_ei_click')),
                                str(point.x()), str(point.y())], check=True, timeout=8)
                time.sleep(.2)
            else:
                xtest.fake_input(conn, X.MotionNotify, x=point.x(), y=point.y())
                xtest.fake_input(conn, X.ButtonPress, 1)
                xtest.fake_input(conn, X.ButtonRelease, 1)
                conn.sync()
            for _ in range(10):
                app.processEvents()
            assert overlay.pad_toggle.isChecked(), 'pointer click did not enable capture'
            pad = overlay.pad
            assert pad is not None and pad.grabbed
            if 'observer' in globals():
                while select.select([observer.fd], [], [], 0)[0]:
                    list(observer.read())
                ui.write(real_evdev.ecodes.EV_MSC, real_evdev.ecodes.MSC_SCAN, 42)
                ui.syn()
                time.sleep(.02)
                assert not select.select([observer.fd], [], [], 0)[0], 'grab leaked input to observer'
                list(pad.dev.read())
            app.processEvents()
            assert overlay.first_action.hasFocus(), 'initial controller focus was not set'
            pad.emit(3, 17, 1)
            overlay.on_pad_input()
            app.processEvents()
            assert not overlay.first_action.hasFocus(), 'D-pad did not move focus'
            overlay.first_action.setFocus()
            app.processEvents()
            pad.emit(3, 0, 65535)
            overlay.on_pad_input()
            app.processEvents()
            assert not overlay.first_action.hasFocus(), 'left stick did not move focus'
            pad.emit(1, 305, 1)
            overlay.on_pad_input()
            assert not overlay.isVisible()
            assert overlay.pad is None and not pad.grabbed
            if 'observer' in globals():
                ui.write(real_evdev.ecodes.EV_MSC, real_evdev.ecodes.MSC_SCAN, 43)
                ui.syn()
                assert select.select([observer.fd], [], [], 1)[0], 'release did not restore observer input'
                assert any(e.type == real_evdev.ecodes.EV_MSC and e.value == 43 for e in observer.read())
            conn.sync()
            assert list(steam.get_full_property(focus, Xatom.CARDINAL).value) == [1]
            assert list(steam.get_full_property(overlay_atom, Xatom.CARDINAL).value) == [1]
            overlay.show_overlay()
            overlay.enable_overlay()
            import evdev
            original_list_devices = evdev.list_devices
            evdev.list_devices = lambda: []
            overlay.on_input_hotplug('/dev/input')
            assert overlay.pad_list.currentData() is None
            evdev.list_devices = original_list_devices
            if 'real_evdev' in globals():
                trigger = real_evdev.UInput({real_evdev.ecodes.EV_MSC: [real_evdev.ecodes.MSC_SCAN]},
                                           name='GHelper hotplug notification test')
                for _ in range(50):
                    app.processEvents()
                    if overlay.pad_list.currentData() is not None:
                        break
                    time.sleep(.02)
                trigger.close()
            else:
                overlay.on_input_hotplug('/dev/input')
            assert overlay.pad_list.currentData() is not None
            watch = overlay.pad_watch
            assert watch is not None and not watch.grabbed
            watch.emit(1, 314, 1)
            overlay.on_pad_watch()
            assert overlay.pad_toggle.isChecked()
            pad2 = overlay.pad
            assert pad2 is not None and pad2.grabbed
            overlay.device.emit(4, 4, 0xFFFF01)
            overlay.device.emit(1, 202, 1)
            overlay.on_input()
            assert overlay.pad is None and not pad2.grabbed and not overlay.isVisible()
            overlay.show_overlay()
            overlay.enable_overlay()
            overlay.pad_toggle.setChecked(True)
            pad3 = overlay.pad
            assert pad3 is not None and pad3.grabbed
            evdev.list_devices = lambda: []
            def disconnected():
                raise OSError('simulated disconnect')
            pad3.read = disconnected
            overlay.on_pad_input()
            assert overlay.pad is None and not pad3.grabbed
            assert overlay.pad_list.currentData() is None
            evdev.list_devices = original_list_devices
            overlay.on_input_hotplug('/dev/input')
            overlay.pad_toggle.setChecked(True)
            pad4 = overlay.pad
            assert pad4 is not None and pad4.grabbed
            shutdown()
            assert overlay.pad is None and not pad4.grabbed
            conn.sync()
            assert list(steam.get_full_property(focus, Xatom.CARDINAL).value) == [1]
            print('PASS M4 toggle, controller capture, B/M4 release, shutdown cleanup and focus restoration')
        except Exception as exc:
            import traceback
            traceback.print_exc()
            app.exit(1)
    overlay_atom = conn.intern_atom('STEAM_OVERLAY')
    QtCore.QTimer.singleShot(100, checks)
    return app.exec()''', 1)
        namespace = {'__name__': 'overlay_virtual_test', '__file__': str(Path(__file__).with_name('overlay.py')), 'conn': conn, 'steam': steam, 'focus': focus, 'X': X, 'time': time}
        if use_real_evdev:
            namespace['test_path'] = test_path
            namespace['observer'] = observer
            namespace['ui'] = ui
            namespace['real_evdev'] = real_evdev
            namespace['select'] = select
        exec(compile(source, namespace['__file__'], 'exec'), namespace)
        result = namespace['main']()
        conn.close()
        if ui:
            observer.close()
            ui.close()
        return result
    finally:
        if server:
            server.terminate()
            server.wait(timeout=5)


if __name__ == '__main__':
    sys.exit(main())
