"""Offline tests for hotkey parsing, settings, instance forwarding and actions."""

import os
from pathlib import Path
import tempfile
import threading
import time
from unittest import TestCase
from unittest.mock import Mock, patch

import actions
import hotkeys
import instance
import translator


class HotkeyDefaultsTests(TestCase):
    def test_defaults_keep_niri_bindings_and_add_invoke(self):
        niri = hotkeys.default_bindings(platform="linux", niri=True)
        self.assertEqual(niri, {
            "invoke": "Super+Shift+I",
            "selection": "Super+Shift+T",
            "screenshot": "Super+Shift+S",
        })
        other = hotkeys.default_bindings(platform="linux", niri=False)
        self.assertEqual(other, {
            "invoke": "Ctrl+Alt+Shift+I",
            "selection": "Ctrl+Alt+Shift+T",
            "screenshot": "Ctrl+Alt+Shift+S",
        })
        for platform in ("win32", "darwin"):
            self.assertEqual(hotkeys.default_bindings(platform=platform), other)

    def test_niri_detected_from_environment(self):
        niri_env = {"NIRI_SOCKET": "/run/user/1000/niri.sock",
                    "XDG_SESSION_TYPE": "wayland",
                    "WAYLAND_DISPLAY": "wayland-1",
                    "DISPLAY": ":1"}
        self.assertEqual(
            hotkeys.default_bindings("linux", environ=niri_env)["selection"],
            "Super+Shift+T")
        x11_env = {"XDG_SESSION_TYPE": "x11", "DISPLAY": ":0"}
        self.assertEqual(
            hotkeys.default_bindings("linux", environ=x11_env)["selection"],
            "Ctrl+Alt+Shift+T")

    def test_parse_normalize_and_validation(self):
        self.assertEqual(hotkeys.normalize_binding("super+shift+t"), "Super+Shift+T")
        self.assertEqual(hotkeys.normalize_binding("Control+Alt+Shift+f5"),
                         "Ctrl+Alt+Shift+F5")
        for bad in ("", "T", "Ctrl+", "Ctrl+T+U", "Ctrl+Ctrl+T",
                    "Ctrl+Ctrl+Key", "Ctrl+UnknownKey"):
            with self.subTest(bad=bad):
                with self.assertRaises(hotkeys.HotkeyError):
                    hotkeys.normalize_binding(bad)
        with self.assertRaises(hotkeys.HotkeyError):
            hotkeys.validate_bindings({
                "invoke": "Ctrl+Alt+Shift+T",
                "selection": "Ctrl+Alt+Shift+T",
                "screenshot": "Ctrl+Alt+Shift+S",
            })

    def test_wayland_service_error_is_honest_about_limits(self):
        env = {"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-1",
               "XDG_CURRENT_DESKTOP": "GNOME"}
        bindings = hotkeys.default_bindings(platform="linux", niri=False)
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaisesRegex(hotkeys.HotkeyError, "Wayland"):
                hotkeys.create_backend(bindings, lambda _action: None,
                                       platform="linux")
            with patch.dict(os.environ, {"NIRI_SOCKET": "/tmp/niri"}, clear=False):
                with self.assertRaisesRegex(hotkeys.HotkeyError, "niri"):
                    hotkeys.create_backend(bindings, lambda _action: None,
                                           platform="linux")


class HotkeySettingsTests(TestCase):
    def test_settings_roundtrip_and_reset(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "settings.toml"
            file.write_text(
                'backend = "auto"\n[hotkeys]\ninvoke = "Ctrl+Alt+Shift+X"\n'
                'selection = ""\nscreenshot = "Ctrl+Alt+Shift+S"\n',
                encoding="utf-8")
            with patch.dict(os.environ, {}, clear=True):
                config = translator.settings(file)
            self.assertEqual(config.hotkey_invoke, "Ctrl+Alt+Shift+X")
            self.assertEqual(config.hotkey_selection, "")
            self.assertEqual(config.hotkey_screenshot, "")
            with patch.dict(os.environ, {}, clear=True):
                saved = translator.update_setting("hotkey_selection", "ctrl+alt+shift+y", file)
            self.assertEqual(saved.hotkey_selection, "Ctrl+Alt+Shift+Y")
            with patch.dict(os.environ, {}, clear=True):
                reset = translator.update_setting("hotkey_selection", "", file)
            self.assertEqual(reset.hotkey_selection, "")
            with patch.dict(os.environ, {}, clear=True):
                with self.assertRaises(translator.TranslationError):
                    translator.update_setting("hotkey_invoke", "NotAKey", file)
            with patch.dict(os.environ, {}, clear=True):
                rendered = translator.format_settings(translator.Settings())
            self.assertIn("[hotkeys]", rendered)
            self.assertIn('invoke = "Ctrl+Alt+Shift+I"', rendered)
            self.assertIn('selection = "Ctrl+Alt+Shift+T"', rendered)
            self.assertIn('screenshot = "Ctrl+Alt+Shift+S"', rendered)

    def test_invalid_hotkeys_report_invalid_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "settings.toml"
            file.write_text('[hotkeys]\ninvoke = "NoModifier"\n', encoding="utf-8")
            with patch.dict(os.environ, {}, clear=True):
                with self.assertRaisesRegex(translator.TranslationError,
                                            "invalid settings"):
                    translator.settings(file)
            file.write_text(
                '[hotkeys]\ninvoke = "Ctrl+Alt+Shift+T"\n'
                'selection = "Ctrl+Alt+Shift+T"\n', encoding="utf-8")
            with patch.dict(os.environ, {}, clear=True):
                with self.assertRaisesRegex(translator.TranslationError,
                                            "invalid settings"):
                    translator.settings(file)


class SingleInstanceTests(TestCase):
    def test_send_and_receive_action_over_user_socket(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            received = []
            event = threading.Event()

            def on_action(action):
                received.append(action)
                event.set()

            with patch.object(instance, "_state_dir", return_value=state):
                server = instance.SingleInstance("app")
                self.assertTrue(server.start(on_action))
                try:
                    self.assertTrue(instance.send_action("selection"))
                    self.assertTrue(event.wait(2))
                    self.assertEqual(received, ["selection"])
                    server.close()
                    self.assertFalse(instance.send_action("selection"))
                finally:
                    server.close()

    def test_stale_socket_is_replaced(self):
        import socket
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            path = state / "app.sock"
            server_sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            server_sock.bind(str(path))
            server_sock.close()
            with patch.object(instance, "_state_dir", return_value=state):
                server = instance.SingleInstance("app")
                try:
                    self.assertTrue(server.start(lambda _action: None))
                finally:
                    server.close()


class SelectionCaptureTests(TestCase):
    def test_windows_selection_restores_previous_clipboard(self):
        with patch.object(actions, "_windows_clipboard_snapshot",
                          side_effect=[(True, "old"), (True, "new text")]), \
                patch.object(actions, "_windows_clipboard_sequence",
                             side_effect=[10, 11]), \
                patch.object(actions, "_windows_send_copy") as send, \
                patch.object(actions, "_windows_clipboard_set") as restore, \
                patch.object(actions.time, "sleep"):
            self.assertEqual(actions._capture_windows_selection(), "new text")
        send.assert_called_once()
        restore.assert_called_once_with(True, "old")

    def test_windows_selection_failure_still_restores_clipboard(self):
        with patch.object(actions, "_windows_clipboard_snapshot",
                          return_value=(True, "old")), \
                patch.object(actions, "_windows_clipboard_sequence",
                             return_value=7), \
                patch.object(actions, "_windows_send_copy"), \
                patch.object(actions, "_windows_clipboard_set") as restore, \
                patch.object(actions.time, "time", side_effect=[0, 1]), \
                patch.object(actions.time, "sleep"):
            with self.assertRaisesRegex(actions.ActionError, "No selected text"):
                actions._capture_windows_selection()
        restore.assert_called_once_with(True, "old")

    def test_macos_accessibility_error_and_restore(self):
        with patch.object(actions, "_mac_accessibility_trusted", return_value=False):
            with self.assertRaisesRegex(actions.ActionError, "Accessibility"):
                actions._capture_macos_selection()
        with patch.object(actions, "_mac_accessibility_trusted", return_value=True), \
                patch.object(actions, "_mac_clipboard_get",
                             side_effect=["old", "selected"]), \
                patch.object(actions, "_mac_pasteboard_change_count",
                             side_effect=[4, 5]), \
                patch.object(actions, "_mac_send_copy") as send, \
                patch.object(actions, "_mac_clipboard_set") as restore, \
                patch.object(actions.time, "sleep"):
            self.assertEqual(actions._capture_macos_selection(), "selected")
        send.assert_called_once()
        restore.assert_called_once_with("old")

    def test_no_selected_text_error_preserves_clipboard_on_macos(self):
        with patch.object(actions, "_mac_accessibility_trusted", return_value=True), \
                patch.object(actions, "_mac_clipboard_get", return_value="old"), \
                patch.object(actions, "_mac_pasteboard_change_count",
                             side_effect=[4, 4, 4, 4, 4, 4, 4, 4]), \
                patch.object(actions, "_mac_send_copy"), \
                patch.object(actions, "_mac_clipboard_set") as restore, \
                patch.object(actions.time, "time", side_effect=[0, 1]), \
                patch.object(actions.time, "sleep"):
            with self.assertRaisesRegex(actions.ActionError, "No selected text"):
                actions._capture_macos_selection()
        restore.assert_called_once_with("old")


class ForwardActionTests(TestCase):
    def test_forward_uses_existing_window(self):
        with patch.object(actions, "forward_action", return_value=True), \
                patch.object(actions.subprocess, "Popen") as popen:
            self.assertTrue(actions.forward_or_launch("invoke"))
        popen.assert_not_called()

    def test_launch_detached_uses_launch_py_and_action_flag(self):
        with patch.object(actions, "forward_action", return_value=False), \
                patch.object(actions.subprocess, "Popen") as popen:
            actions.forward_or_launch("screenshot")
        command = popen.call_args.args[0]
        self.assertEqual(Path(command[1]).name, "launch.py")
        self.assertEqual(command[2], "--screen")
