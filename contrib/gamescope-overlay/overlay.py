#!/usr/bin/python3
"""G-Helper Gamescope UI. Hardware operations use the existing control socket."""
import glob
import json
import os
import re
import signal
import socket
import struct
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

from Xlib import Xatom, display, error


def gamescope_display():
    for path in sorted(glob.glob('/tmp/.X11-unix/X[0-9]*')):
        name = ':' + Path(path).name[1:]
        try:
            conn = display.Display(name)
            atom = conn.intern_atom('GAMESCOPE_FOCUSED_WINDOW', only_if_exists=True)
            match = conn.screen().root.get_full_property(atom, Xatom.CARDINAL) if atom else None
            conn.close()
            if match is not None:
                return name
        except (error.XError, OSError):
            continue
    return None


def control_call(*args):
    if not args or any(not arg or '\n' in arg or '\r' in arg for arg in args):
        raise ValueError('无效的后台命令')
    path = f'/run/user/{os.getuid()}/ghelper-control.sock'
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(45)
        client.connect(path)
        _, uid, _ = struct.unpack('3i', client.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        if uid != os.getuid():
            raise PermissionError('后台身份不匹配')
        client.sendall(('cli\n' + ''.join(a + '\n' for a in args) + '\n').encode())
        client.shutdown(socket.SHUT_WR)
        chunks = []
        while True:
            part = client.recv(65536)
            if not part:
                break
            chunks.append(part)
        code, sep, text = b''.join(chunks).decode(errors='replace').partition('\n')
        if not sep:
            raise OSError('后台返回无效响应')
        return int(code), text.strip()


def hat_direction(axis, value, previous):
    """Convert a new directional-pad state to one navigation action."""
    current = 1 if value > 0 else -1 if value < 0 else 0
    if not current or current == previous:
        return current, None
    if axis == 'x':
        return current, 'right' if current > 0 else 'left'
    if axis == 'y':
        return current, 'down' if current > 0 else 'up'
    raise ValueError('unknown controller axis')


def key_values(text):
    return dict(re.findall(r'\b([a-z][a-z0-9_]*)=([^\s]+)', text))


def display_fan(text):
    data = key_values(text)
    if 'cpu_rpm' not in data or 'gpu_rpm' not in data:
        return text
    target = data.get('target_rpm', 'unknown')
    target = '自动' if target == '0' else target + ' RPM'
    return f"CPU  {data['cpu_rpm']} RPM   ·   GPU  {data['gpu_rpm']} RPM\n目标  {target}"


def display_gpu(text):
    data = key_values(text)
    if 'mode' not in data:
        return text
    co = data.get('hardware_co', 'unknown')
    co = '未知 / 当前驱动未提供' if co == 'unknown' else co
    return (f"Margin 硬件回读  {co}\n"
            f"频率模式  {data.get('mode', '未知')}\n"
            f"实际频率  {data.get('average_mhz', '未知')} MHz\n"
            f"驱动范围  {data.get('range_mhz', '未知')} MHz\n"
            f"固件上限  {data.get('firmware_limit_mhz', '未知')} MHz")


def power_limits(value):
    if not isinstance(value, dict):
        return '未提供'
    return '  '.join(f"{name} {value.get(key, '—')} W" for name, key in
                    [('SPL', 'Spl'), ('SPPT', 'Sppt'), ('FPPT', 'Fppt')])


def smu_status(value):
    if value is None:
        return '未发送'
    if not isinstance(value, int):
        return '未知'
    return f'0x{value:02X} ' + ('已接受' if value == 1 else '未确认')


def main():
    name = gamescope_display()
    if not name:
        print('没有找到 Gamescope Xwayland', file=sys.stderr, flush=True)
        return 1
    os.environ['DISPLAY'] = name
    os.environ['QT_QPA_PLATFORM'] = 'xcb'
    from PyQt6 import QtCore, QtGui, QtWidgets
    import evdev

    class Bridge(QtCore.QObject):
        result = QtCore.pyqtSignal(str, int, str)

    class Overlay(QtWidgets.QWidget):
        def __init__(self):
            super().__init__()
            self.bridge = Bridge()
            self.bridge.result.connect(self.on_result)
            self.connection = display.Display(name)
            self.saved = []
            self.device = None
            self.notifier = None
            self.m4_scan = None
            self.pad = None
            self.pad_notifier = None
            self.pad_axis = {}
            self.power_generation = 0
            self.last_power_report = None
            self.apu_power_w = None
            self.pad_watch = None
            self.pad_watch_notifier = None
            self.closing_overlay = False
            self.setWindowTitle('G-Helper Gamescope')
            self.setWindowFlags(QtCore.Qt.WindowType.FramelessWindowHint | QtCore.Qt.WindowType.WindowStaysOnTopHint)
            self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground)
            screen_width = QtWidgets.QApplication.primaryScreen().geometry().width()
            font_size = max(17, min(25, screen_width // 100))
            self.setStyleSheet('''QFrame#panel {background:#181827; border-left:1px solid #8054d1;}
              QLabel {color:#f4efff;font-size:FONT_SIZEpx;} QLabel#title {font-size:34px;font-weight:700;}
              QPushButton {background:#373047;color:#fff;border:1px solid #62527b;border-radius:7px;padding:10px;font-size:FONT_SIZEpx;min-height:38px;}
              QPushButton:hover {background:#614391;} QPushButton:checked {background:#316a50;border:2px solid #82d6a5;}
              QPushButton:focus, QSpinBox:focus, QComboBox:focus {border:3px solid #e0aaff;}
              QSpinBox, QComboBox {background:#302a3c;color:white;padding:8px;font-size:FONT_SIZEpx;}
              QScrollArea {border:0;background:transparent;}'''.replace('FONT_SIZE', str(font_size)))
            root = QtWidgets.QHBoxLayout(self)
            root.setContentsMargins(0, 0, 0, 0)
            root.addStretch(1)
            panel = QtWidgets.QFrame(objectName='panel')
            panel.setFixedWidth(min(900, max(560, int(screen_width * .35))))
            root.addWidget(panel)
            outer = QtWidgets.QVBoxLayout(panel)
            header = QtWidgets.QHBoxLayout()
            header.addWidget(QtWidgets.QLabel('G-HELPER', objectName='title'))
            close = QtWidgets.QPushButton('关闭  ×')
            close.clicked.connect(self.hide_overlay)
            header.addWidget(close)
            outer.addLayout(header)
            self.status = QtWidgets.QLabel('按 M4 开关  ·  后台状态待读取')
            self.status.setWordWrap(True)
            outer.addWidget(self.status)
            padrow = QtWidgets.QHBoxLayout()
            self.pad_list = QtWidgets.QComboBox()
            self.pad_list.setMinimumWidth(200)
            self.pad_list.setMinimumHeight(48)
            self.pad_list.currentIndexChanged.connect(self.on_pad_selection)
            padrow.addWidget(self.pad_list, 1)
            self.pad_toggle = QtWidgets.QPushButton('手柄捕获：关')
            self.pad_toggle.setCheckable(True)
            self.pad_toggle.setMinimumSize(160, 48)
            self.pad_toggle.toggled.connect(self.set_pad_capture)
            padrow.addWidget(self.pad_toggle)
            outer.addLayout(padrow)
            padhelp = QtWidgets.QLabel('按手柄 VIEW / SELECT 开启捕获  ·  方向键选择  ·  A 确认  ·  B 关闭')
            padhelp.setWordWrap(True)
            outer.addWidget(padhelp)
            self.scroll = QtWidgets.QScrollArea()
            self.scroll.setWidgetResizable(True)
            body = QtWidgets.QWidget()
            body.setStyleSheet('background:transparent')
            self.box = QtWidgets.QVBoxLayout(body)
            self.scroll.setWidget(body)
            outer.addWidget(self.scroll)
            self.label('性能模式')
            self.first_action = self.buttons([('安静', ('--mode','silent')), ('均衡', ('--mode','balanced')), ('增强', ('--mode','turbo'))])[0]
            self.label('风扇')
            self.fan = self.label('CPU — RPM   GPU — RPM')
            self.buttons([('自动', ('--fan-rpm','auto'))])
            self.spin_action('恒定转速 RPM', 2000, 8700, 3600, lambda n: ('--fan-rpm',str(n)))
            self.label('iGPU')
            self.gpu = self.label('硬件状态待读取')
            self.buttons([('自动频率', ('--igpu-clock','auto'))])
            self.spin_action('iGPU Margin', -30, 0, 0, lambda n: ('--igpu-margin',str(n)))
            self.label('APU 功耗草稿 W（SPL ≤ SPPT ≤ FPPT）')
            self.apu = self.label('APU 平均功耗：待读取')
            self.current_limits = self.label('当前功耗限制：尚未读取')
            self.asus_spl = self.label('ASUS SPL 请求：尚无记录')
            row = QtWidgets.QHBoxLayout()
            self.watts = []
            for title, value in [('SPL',80),('FPPT',90),('SPPT',90)]:
                col = QtWidgets.QVBoxLayout()
                col.addWidget(QtWidgets.QLabel(title))
                spin = QtWidgets.QSpinBox()
                spin.setRange(1,120)
                spin.setValue(value)
                col.addWidget(spin)
                row.addLayout(col)
                self.watts.append(spin)
            self.box.addLayout(row)
            self.power = self.label('请求、命令状态、实际回读、持续值与实际功耗：尚无结果')
            apply = QtWidgets.QPushButton('提交功耗请求')
            apply.clicked.connect(lambda: self.call('power', 'ppt', *(str(s.value()) for s in self.watts)))
            self.box.addWidget(apply)
            snapshot = QtWidgets.QPushButton('读取当前功耗限制')
            snapshot.clicked.connect(lambda: self.call('power-snapshot','--power-refresh'))
            self.box.addWidget(snapshot)
            refresh = QtWidgets.QPushButton('刷新硬件状态')
            refresh.clicked.connect(self.refresh)
            self.box.addWidget(refresh)
            self.box.addStretch(1)
            self.resize_timer = QtCore.QTimer(self)
            self.resize_timer.timeout.connect(self.attach_input)
            self.resize_timer.start(3000)
            self.input_changes = QtCore.QFileSystemWatcher(['/dev/input'], self)
            self.input_changes.directoryChanged.connect(self.on_input_hotplug)
            self.attach_input()

        def label(self, text):
            label = QtWidgets.QLabel(text)
            label.setWordWrap(True)
            label.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
            self.box.addWidget(label)
            return label

        def buttons(self, items):
            row = QtWidgets.QHBoxLayout()
            buttons = []
            for title, args in items:
                button = QtWidgets.QPushButton(title)
                button.clicked.connect(lambda checked=False, a=args: self.call('command', *a))
                row.addWidget(button)
                buttons.append(button)
            self.box.addLayout(row)
            return buttons

        def spin_action(self, title, minimum, maximum, value, make_args):
            row = QtWidgets.QHBoxLayout()
            row.addWidget(QtWidgets.QLabel(title))
            spin = QtWidgets.QSpinBox()
            spin.setRange(minimum,maximum)
            spin.setValue(value)
            row.addWidget(spin)
            button = QtWidgets.QPushButton('应用')
            button.clicked.connect(lambda: self.call('command', *make_args(spin.value())))
            row.addWidget(button)
            self.box.addLayout(row)

        def attach_input(self):
            if self.device:
                return
            try:
                path = '/dev/input/by-path/platform-asus-nb-wmi-event'
                device = evdev.InputDevice(path)
                if device.name != 'Asus WMI hotkeys':
                    raise OSError('设备名称不匹配')
                self.device = device
                self.notifier = QtCore.QSocketNotifier(device.fd, QtCore.QSocketNotifier.Type.Read, self)
                self.notifier.activated.connect(self.on_input)
                print('M4 监听就绪', flush=True)
            except OSError as exc:
                print(f'M4 监听失败，将重试: {exc}', file=sys.stderr, flush=True)

        def on_input(self):
            try:
                for event in self.device.read():
                    if event.type == evdev.ecodes.EV_MSC and event.code == evdev.ecodes.MSC_SCAN:
                        self.m4_scan = event.value
                    elif event.type == evdev.ecodes.EV_SYN:
                        self.m4_scan = None
                    elif event.type == evdev.ecodes.EV_KEY and event.code == evdev.ecodes.KEY_PROG3 and event.value == 1:
                        if self.m4_scan == 0xFFFF01:
                            self.hide_overlay() if self.isVisible() else self.show_overlay()
            except OSError:
                self.notifier.setEnabled(False)
                self.device.close()
                self.device = None

        def set_prop(self, win, name, value):
            atom = self.connection.intern_atom(name)
            prior = win.get_full_property(atom, Xatom.CARDINAL)
            old = list(prior.value) if prior is not None else None
            self.saved.append((win, atom, old, value))
            win.change_property(atom, Xatom.CARDINAL, 32, [value])

        def show_overlay(self):
            print('overlay: opened', flush=True)
            self.scan_pads()
            self.setGeometry(QtWidgets.QApplication.primaryScreen().geometry())
            self.showFullScreen()
            self.start_pad_watch()
            self.raise_()
            self.activateWindow()
            QtCore.QTimer.singleShot(120, self.enable_overlay)
            self.refresh()

        def enable_overlay(self):
            if not self.isVisible() or self.saved:
                return
            try:
                own = self.connection.create_resource_object('window', int(self.winId()))
                root = self.connection.screen().root
                self.saved = []
                for win in root.query_tree().children:
                    if win.id == own.id:
                        continue
                    cls = win.get_wm_class() or ()
                    if any(c.lower() in ('steam','steamwebhelper') for c in cls):
                        for prop in ('STEAM_INPUT_FOCUS','STEAM_OVERLAY','STEAM_NOTIFICATION'):
                            atom=self.connection.intern_atom(prop)
                            current=win.get_full_property(atom,Xatom.CARDINAL)
                            if current is not None and list(current.value) and current.value[0]:
                                self.set_prop(win,prop,0)
                self.set_prop(own,'STEAM_OVERLAY',1)
                self.set_prop(own,'STEAM_INPUT_FOCUS',1)
                self.connection.sync()
            except (error.XError, OSError) as exc:
                self.status.setText(f'覆盖层焦点设置失败：{exc}')

        def hide_overlay(self):
            if self.isVisible():
                print('overlay: closed', flush=True)
            self.closing_overlay = True
            self.stop_pad_watch()
            if self.pad_toggle.isChecked():
                self.pad_toggle.setChecked(False)
            else:
                self.release_pad()
            for win, atom, old, written in reversed(self.saved):
                try:
                    now = win.get_full_property(atom, Xatom.CARDINAL)
                    if now is not None and list(now.value) == [written]:
                        if old is None:
                            win.delete_property(atom)
                        else:
                            win.change_property(atom,Xatom.CARDINAL,32,old)
                except error.XError:
                    pass
            self.saved=[]
            self.connection.flush()
            self.hide()
            self.closing_overlay = False

        def scan_pads(self):
            selected = self.pad_list.currentData()
            self.pad_list.clear()
            for path in evdev.list_devices():
                try:
                    device = evdev.InputDevice(path)
                    capabilities = device.capabilities()
                    keys = capabilities.get(evdev.ecodes.EV_KEY, [])
                    realpath = os.path.realpath('/sys/class/input/' + os.path.basename(path) + '/device')
                    if evdev.ecodes.BTN_SOUTH in keys and '/virtual/' not in realpath:
                        self.pad_list.addItem(device.name, path)
                        has_view = evdev.ecodes.BTN_SELECT in keys
                        print(f'controller: detected {device.name} path={path} view={has_view}', flush=True)
                    device.close()
                except OSError:
                    continue
            index = self.pad_list.findData(selected)
            if index >= 0:
                self.pad_list.setCurrentIndex(index)
            if self.pad_list.count() == 0:
                self.pad_list.addItem('没有找到实体手柄', None)

        def on_input_hotplug(self, _path):
            if not self.isVisible() or self.pad:
                return
            print('controller: input devices changed, rescanning', flush=True)
            self.scan_pads()
            self.start_pad_watch()

        def set_pad_capture(self, enabled):
            if not enabled:
                self.pad_toggle.setText('手柄捕获：关')
                self.release_pad()
                if self.isVisible() and not self.closing_overlay:
                    self.start_pad_watch()
                return
            path = self.pad_list.currentData()
            try:
                if not path or not self.isVisible():
                    raise OSError('没有可捕获的手柄')
                self.stop_pad_watch()
                pad = evdev.InputDevice(path)
                try:
                    pad.grab()
                except Exception:
                    pad.close()
                    raise
                self.pad = pad
                print('controller: capture enabled ' + pad.name, flush=True)
                self.pad_toggle.setText('手柄捕获：开')
                self.pad_axis = {}
                self.pad_notifier = QtCore.QSocketNotifier(pad.fd, QtCore.QSocketNotifier.Type.Read, self)
                self.pad_notifier.activated.connect(self.on_pad_input)
                self.pad_list.setEnabled(False)
                self.status.setText('手柄已捕获，关闭面板或关闭开关可释放')
                self.first_action.setFocus(QtCore.Qt.FocusReason.OtherFocusReason)
            except OSError as exc:
                print(f'controller: capture failed: {exc}', file=sys.stderr, flush=True)
                self.status.setText(f'无法捕获手柄：{exc}')
                self.pad_toggle.blockSignals(True)
                self.pad_toggle.setChecked(False)
                self.pad_toggle.blockSignals(False)
                self.start_pad_watch()

        def on_pad_selection(self):
            if self.isVisible() and not self.pad:
                self.start_pad_watch()

        def stop_pad_watch(self):
            if self.pad_watch_notifier:
                self.pad_watch_notifier.setEnabled(False)
                self.pad_watch_notifier.deleteLater()
                self.pad_watch_notifier = None
            if self.pad_watch:
                self.pad_watch.close()
                self.pad_watch = None

        def start_pad_watch(self):
            self.stop_pad_watch()
            if not self.isVisible() or self.pad or not self.pad_list.currentData():
                return
            try:
                self.pad_watch = evdev.InputDevice(self.pad_list.currentData())
                self.pad_watch_notifier = QtCore.QSocketNotifier(self.pad_watch.fd, QtCore.QSocketNotifier.Type.Read, self)
                self.pad_watch_notifier.activated.connect(self.on_pad_watch)
                print('controller: waiting for View on ' + self.pad_watch.name, flush=True)
            except OSError as exc:
                self.status.setText(f'手柄监听失败：{exc}')
                self.stop_pad_watch()

        def on_pad_watch(self):
            try:
                for event in self.pad_watch.read():
                    if event.type == evdev.ecodes.EV_KEY and event.code == evdev.ecodes.BTN_SELECT and event.value == 1:
                        print('controller: View requested capture', flush=True)
                        self.pad_toggle.setChecked(True)
                        return
            except OSError as exc:
                self.stop_pad_watch()
                self.scan_pads()
                self.start_pad_watch()
                self.status.setText(f'手柄已断开：{exc}')

        def release_pad(self):
            if self.pad_notifier:
                self.pad_notifier.setEnabled(False)
                self.pad_notifier.deleteLater()
                self.pad_notifier = None
            if self.pad:
                print('controller: capture released', flush=True)
                try:
                    self.pad.ungrab()
                except OSError:
                    pass
                self.pad.close()
                self.pad = None
            self.pad_list.setEnabled(True)

        def pad_step(self, direction):
            print('controller: navigation ' + direction, flush=True)
            focused = QtWidgets.QApplication.focusWidget()
            if isinstance(focused, QtWidgets.QSpinBox) and direction in ('left','right'):
                focused.stepUp() if direction == 'right' else focused.stepDown()
            else:
                self.focusNextPrevChild(direction in ('down','right'))
                QtCore.QTimer.singleShot(0, self.reveal_focus)

        def reveal_focus(self):
            focused = QtWidgets.QApplication.focusWidget()
            if focused is not None and self.scroll.isAncestorOf(focused):
                self.scroll.ensureWidgetVisible(focused, 20, 20)

        def on_pad_input(self):
            try:
                for event in self.pad.read():
                    if event.type == evdev.ecodes.EV_KEY and event.value == 1:
                        if event.code == evdev.ecodes.BTN_SOUTH:
                            print('controller: activate', flush=True)
                            widget = QtWidgets.QApplication.focusWidget()
                            if isinstance(widget, QtWidgets.QAbstractButton):
                                widget.click()
                        elif event.code == evdev.ecodes.BTN_EAST:
                            print('controller: close', flush=True)
                            self.hide_overlay()
                            return
                        elif event.code in (evdev.ecodes.BTN_TL, evdev.ecodes.BTN_TR):
                            self.pad_step('left' if event.code == evdev.ecodes.BTN_TL else 'right')
                    elif event.type == evdev.ecodes.EV_ABS:
                        if event.code not in (evdev.ecodes.ABS_HAT0X, evdev.ecodes.ABS_HAT0Y,
                                              evdev.ecodes.ABS_X, evdev.ecodes.ABS_Y):
                            continue
                        previous = self.pad_axis.get(event.code, 0)
                        axis = 'x' if event.code in (evdev.ecodes.ABS_HAT0X, evdev.ecodes.ABS_X) else 'y'
                        raw = event.value
                        if event.code in (evdev.ecodes.ABS_X, evdev.ecodes.ABS_Y):
                            info = self.pad.absinfo(event.code)
                            centre = (info.min + info.max) / 2
                            threshold = (info.max - info.min) * 0.275
                            raw = 1 if raw > centre + threshold else -1 if raw < centre - threshold else 0
                        value, direction = hat_direction(axis, raw, previous)
                        self.pad_axis[event.code] = value
                        if direction:
                            self.pad_step(direction)
            except OSError as exc:
                self.pad_toggle.setChecked(False)
                self.scan_pads()
                self.start_pad_watch()
                self.status.setText(f'手柄已断开：{exc}')

        def keyPressEvent(self, event):
            if event.key() == QtCore.Qt.Key.Key_Escape:
                self.hide_overlay()
            else:
                super().keyPressEvent(event)

        def refresh(self):
            self.call('status','--control-status')
            self.call('fan','--fan-status')
            self.call('gpu','--igpu-status')
            self.call('power-status','--power-status')

        def render_power(self):
            r = self.last_power_report
            if not isinstance(r, dict):
                self.power.setText('请求、命令状态、实际回读和持续值：尚无提交记录')
                return
            elapsed = r.get('SampleMs', 0) / 1000
            count = r.get('Samples', 0)
            error = r.get('Error') or '无'
            self.power.setText(
                '请求值：' + power_limits(r.get('Request')) +
                '\n命令状态：SPL ' + smu_status(r.get('SplStatus')) +
                '  SPPT ' + smu_status(r.get('SlowStatus')) +
                '  FPPT ' + smu_status(r.get('FastStatus')) +
                '\n250 ms 回读：' + power_limits(r.get('First')) +
                f'\n持续回读（{elapsed:.1f} 秒，{count}/5 次）：' + power_limits(r.get('Latest')) +
                '\n请求值匹配次数 SPL / SPPT / FPPT：' +
                f"{r.get('SplHits', 0)} / {r.get('SpptHits', 0)} / {r.get('FpptHits', 0)}" +
                '\n错误：' + str(error))

        def schedule_power_updates(self):
            self.power_generation += 1
            generation = self.power_generation
            for seconds in (1, 5, 15, 30, 60):
                def update(gen=generation):
                    if self.isVisible() and gen == self.power_generation:
                        self.call('power-status','--power-status')
                QtCore.QTimer.singleShot(seconds * 1000 + 350, update)

        def call(self, kind, *args):
            self.status.setText('正在通过 G-Helper 后台处理…')
            def work():
                try:
                    code, text = control_call(*args)
                except Exception as exc:
                    code, text = 1, str(exc)
                self.bridge.result.emit(kind, code, text)
            threading.Thread(target=work, daemon=True).start()

        def on_result(self, kind, code, text):
            if kind == 'status':
                data = key_values(text)
                if code:
                    self.status.setText('后台状态不可用：' + text[:200])
                else:
                    profile = data.get('profile', '未知')
                    boost = {'0':'关','1':'开'}.get(data.get('boost'), '未知')
                    self.status.setText(f"模式 {profile}  ·  CPU Boost {boost}\nGovernor {data.get('governor','未知')}  ·  EPP {data.get('epp','未知')}")
            elif kind == 'fan':
                self.fan.setText(display_fan(text) if not code else '风扇读数不可用：' + text)
            elif kind == 'gpu':
                self.gpu.setText(display_gpu(text) if 'mode=' in text else 'iGPU 状态不可用：' + text)
            elif kind == 'power':
                self.status.setText('功耗请求已返回，详见下方结果' if not code else '功耗请求失败')
                try:
                    self.last_power_report=json.loads(text)
                    self.render_power()
                    if not self.last_power_report.get('Error') and self.last_power_report.get('First'):
                        self.schedule_power_updates()
                except (ValueError,TypeError):
                    self.power.setText('功耗请求失败：'+text)
            elif kind in ('power-status', 'power-snapshot'):
                if code:
                    if kind == 'power-snapshot':
                        self.status.setText('功耗限制读取失败：' + text[:200])
                    else:
                        self.apu.setText('APU 平均功耗：后台未提供')
                    return
                try:
                    data=json.loads(text)
                    self.last_power_report=data.get('Report')
                    self.apu_power_w=data.get('ApuPowerW')
                    limits = data.get('CurrentLimits')
                    timestamp = data.get('CurrentLimitsUnixMs')
                    when = datetime.fromtimestamp(timestamp / 1000).strftime('%H:%M:%S') if timestamp is not None else '—'
                    self.current_limits.setText('最近限制回读（' + when + '）：' + power_limits(limits))
                    asus = data.get('AsusSpl')
                    if isinstance(asus, dict):
                        accepted = '已接受' if asus.get('Accepted') else '失败'
                        self.asus_spl.setText(f"ASUS SPL 请求 {asus.get('RequestW', '—')} W · {accepted}\n"
                                              f"ASUS 缓存 {asus.get('CachedW', '—')} W · {asus.get('Error') or '无错误'}")
                    else:
                        self.asus_spl.setText('ASUS SPL 请求：尚无记录')
                    self.apu.setText('APU 平均功耗：' +
                        (f'{self.apu_power_w:.1f} W（AMDGPU hwmon）' if self.apu_power_w is not None else '不可用'))
                    self.render_power()
                    if kind == 'power-snapshot':
                        self.status.setText('已读取当前功耗限制')
                except (ValueError,TypeError):
                    self.apu.setText('APU 平均功耗：后台未提供')
            else:
                self.status.setText(('命令失败：' if code else '命令已返回：') + text[:300])
            if kind == 'command' and code == 0:
                self.refresh()

    app=QtWidgets.QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    overlay=Overlay()
    def shutdown(*_):
        overlay.hide_overlay()
        app.quit()
    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    app.aboutToQuit.connect(overlay.hide_overlay)
    return app.exec()


if __name__ == '__main__':
    sys.exit(main())
