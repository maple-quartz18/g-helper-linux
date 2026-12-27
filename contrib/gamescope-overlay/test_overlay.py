import importlib.util
import os
import socket
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('overlay', Path(__file__).with_name('overlay.py'))
overlay = importlib.util.module_from_spec(spec)
spec.loader.exec_module(overlay)


class BackendProtocolTests(unittest.TestCase):
    def test_gamescope_discovery_skips_missing_atom(self):
        class Root:
            def get_full_property(self, atom, _):
                return object() if atom == 12 else None

        class Screen:
            root = Root()

        class Connection:
            def __init__(self, name):
                self.name = name
            def intern_atom(self, name, only_if_exists):
                return 0 if self.name == ':0' else 12
            def screen(self):
                return Screen()
            def close(self):
                pass

        with patch.object(overlay.glob, 'glob', return_value=['/tmp/.X11-unix/X0', '/tmp/.X11-unix/X1']), \
             patch.object(overlay.display, 'Display', Connection):
            self.assertEqual(overlay.gamescope_display(), ':1')

    def test_request_and_response_use_existing_protocol(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, 'control.sock')
            listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            listener.bind(path)
            listener.listen()
            original_socket = socket.socket
            received = []

            def serve():
                conn, _ = listener.accept()
                with conn:
                    received.append(conn.recv(1024))
                    conn.sendall(b'0\ncpu_rpm=4200 gpu_rpm=4600')

            thread = threading.Thread(target=serve)
            thread.start()

            class RedirectSocket(original_socket):
                def connect(self, _):
                    return super().connect(path)

            with patch.object(overlay.socket, 'socket', RedirectSocket):
                code, text = overlay.control_call('--fan-status')
            thread.join(timeout=2)
            listener.close()
            self.assertEqual(received, [b'cli\n--fan-status\n\n'])
            self.assertEqual((code, text), (0, 'cpu_rpm=4200 gpu_rpm=4600'))

    def test_rejects_protocol_injection(self):
        with self.assertRaises(ValueError):
            overlay.control_call('--fan-status\n--mode')

    def test_dpad_direction_and_repeat_suppression(self):
        self.assertEqual(overlay.hat_direction('x', -1, 0), (-1, 'left'))
        self.assertEqual(overlay.hat_direction('y', 1, 0), (1, 'down'))
        self.assertEqual(overlay.hat_direction('y', 1, 1), (1, None))
        self.assertEqual(overlay.hat_direction('y', 0, 1), (0, None))

    def test_status_labels_keep_unknown_and_report_actual_fan(self):
        self.assertIn('CPU  4200 RPM', overlay.display_fan('cpu_rpm=4200 gpu_rpm=4600 target_rpm=0'))
        self.assertIn('目标  自动', overlay.display_fan('cpu_rpm=4200 gpu_rpm=4600 target_rpm=0'))
        text = overlay.display_gpu('hardware_co=unknown mode=auto range_mhz=600..2900 average_mhz=1100 firmware_limit_mhz=2900')
        self.assertIn('未知 / 当前驱动未提供', text)
        self.assertIn('实际频率  1100 MHz', text)


if __name__ == '__main__':
    unittest.main()
