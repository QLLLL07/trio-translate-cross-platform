"""Offline tests for installer startup entries, ownership and niri bindings."""

import contextlib
import io
import os
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch

import install
import hotkeys


class StartupInstallTestCase(TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name) / "项目 with space"
        self.base = base
        self.home = base / "home"
        self.project = base / "project"
        self.project.mkdir(parents=True)
        (self.project / "launch").write_text("#!/bin/sh\n", encoding="utf-8")
        self.settings = base / "xdg/config/trio-translate/settings.toml"
        self.config = base / "xdg/config"
        self.niri = self.config / "niri/config.kdl"
        self.command = self.home / ".local/bin/trio-translate"
        self.desktop = base / "xdg/data/applications/local.trio.Translate.desktop"
        self.state = base / "xdg/state/trio-translate"
        self.windows_command = base / "appdata/trio-translate/trio-translate.cmd"
        self.mac_app = self.home / "Applications/Trio Translate.app"
        patcher = patch.multiple(
            install,
            ROOT=self.project,
            HOME=self.home,
            SETTINGS=self.settings,
            CONFIG=self.config,
            NIRI=self.niri,
            COMMAND=self.command,
            DESKTOP=self.desktop,
            STATE=self.state,
            WINDOWS_COMMAND=self.windows_command,
            MAC_APP=self.mac_app,
            ENTRY='[Desktop Entry]\nExec="' + str(self.command) + '"\n',
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_platform(self, platform, *args, **kwargs):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            with patch.object(install, "is_linux", return_value=platform == "linux"), \
                    patch.object(install, "is_windows", return_value=platform == "windows"), \
                    patch.object(install, "is_macos", return_value=platform == "macos"):
                install.install(*args, **kwargs)
        return output.getvalue()


class LinuxStartupTests(StartupInstallTestCase):
    def test_x11_install_creates_owned_autostart_and_uninstall_removes_it(self):
        env = {"XDG_SESSION_TYPE": "x11", "DISPLAY": ":0", "HOME": str(self.home)}
        with patch.dict(os.environ, env, clear=True):
            self.run_platform("linux", False)
            autostart = self.config / "autostart/trio-translate-service.desktop"
            self.assertTrue(autostart.is_file())
            text = autostart.read_text(encoding="utf-8")
            self.assertIn("--service", text)
            self.assertIn(install.LINUX_AUTOSTART_MARKER, text)
            settings_text = self.settings.read_text(encoding="utf-8")
            self.assertIn("[hotkeys]", settings_text)
            self.assertIn('invoke = "Ctrl+Alt+Shift+I"', settings_text)
            # Idempotent second install.
            self.run_platform("linux", False)
            self.assertEqual(autostart.read_text(encoding="utf-8"), text)
            self.run_platform("linux", True)
            self.assertFalse(autostart.exists())
            self.assertFalse(self.desktop.exists())
            self.assertFalse(self.command.exists())
            self.assertTrue(self.settings.exists())

    def test_unrelated_autostart_is_not_overwritten_or_removed(self):
        autostart = self.config / "autostart/trio-translate-service.desktop"
        autostart.parent.mkdir(parents=True)
        autostart.write_text("owner=someone-else\n", encoding="utf-8")
        env = {"XDG_SESSION_TYPE": "x11", "DISPLAY": ":0", "HOME": str(self.home)}
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaises(SystemExit):
                self.run_platform("linux", False)
            self.run_platform("linux", True)
        self.assertEqual(autostart.read_text(encoding="utf-8"),
                         "owner=someone-else\n")

    def test_wayland_without_niri_does_not_install_service(self):
        env = {"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0",
               "XDG_CURRENT_DESKTOP": "GNOME", "HOME": str(self.home)}
        with patch.dict(os.environ, env, clear=True):
            output = self.run_platform("linux", False)
        autostart = self.config / "autostart/trio-translate-service.desktop"
        self.assertFalse(autostart.exists())
        self.assertIn("Wayland", output)
        self.assertIn("--selection", output)

    def test_niri_patch_adds_invoke_and_removes_only_trio_lines(self):
        original = '// settings\nbinds {\n    Print { screenshot; }\n}\n'
        bindings = hotkeys.default_bindings("linux", niri=True)
        patched = install.patch_niri(original, False, bindings)
        for binding in ("Super+Shift+I", "Super+Shift+T", "Super+Shift+S"):
            self.assertEqual(patched.count(binding), 1)
        self.assertIn('"--invoke"', patched)
        self.assertIn("Print { screenshot; }", patched)
        self.assertEqual(install.patch_niri(patched, False, bindings), patched)
        self.assertEqual(install.patch_niri(patched, True, bindings),
                         original)
        custom = {"invoke": "Super+Shift+J", "selection": "Super+Shift+T",
                  "screenshot": "Super+Shift+S"}
        custom_patched = install.patch_niri(original, False, custom)
        self.assertIn("Super+Shift+J", custom_patched)
        self.assertNotIn("Super+Shift+I", custom_patched)


class WindowsStartupTests(StartupInstallTestCase):
    def startup_path(self):
        return (self.home / "AppData/Roaming/Microsoft/Windows/Start Menu/"
                "Programs/Startup/trio-translate-service.cmd")

    def test_windows_install_creates_and_removes_owned_startup(self):
        with patch.dict(os.environ, {}, clear=True):
            output = self.run_platform("windows", False)
        startup = self.startup_path()
        self.assertTrue(startup.is_file())
        text = startup.read_text(encoding="utf-8")
        self.assertIn(install.WINDOWS_SERVICE_MARKER, text)
        self.assertIn("launch.py", text)
        self.assertIn("--service", text)
        self.assertIn("pythonw", text)
        self.assertIn("Installed Trio Translate", output)
        settings_text = self.settings.read_text(encoding="utf-8")
        self.assertIn('invoke = "Ctrl+Alt+Shift+I"', settings_text)
        with patch.dict(os.environ, {}, clear=True):
            self.run_platform("windows", True)
        self.assertFalse(startup.exists())
        self.assertFalse(self.windows_command.exists())
        self.assertTrue(self.settings.exists())

    def test_windows_refuses_unrelated_startup_and_dry_run_writes_nothing(self):
        with patch.dict(os.environ, {}, clear=True):
            self.run_platform("windows", False, dry_run=True)
        self.assertFalse(self.startup_path().exists())
        self.startup_path().parent.mkdir(parents=True)
        self.startup_path().write_text("echo unrelated\n", encoding="utf-8")
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(SystemExit):
                self.run_platform("windows", False)


class MacStartupTests(StartupInstallTestCase):
    def agent_path(self):
        return self.home / "Library/LaunchAgents/local.trio.Translate.service.plist"

    def test_mac_install_creates_and_removes_owned_launch_agent(self):
        with patch.dict(os.environ, {}, clear=True):
            output = self.run_platform("macos", False)
        agent = self.agent_path()
        self.assertTrue(agent.is_file())
        text = agent.read_text(encoding="utf-8")
        self.assertIn(install.MAC_SERVICE_LABEL, text)
        self.assertIn("--service", text)
        self.assertIn(install.MAC_AGENT_MARKER, text)
        self.assertIn("Installed Trio Translate", output)
        settings_text = self.settings.read_text(encoding="utf-8")
        self.assertIn('invoke = "Ctrl+Alt+Shift+I"', settings_text)
        with patch.dict(os.environ, {}, clear=True):
            self.run_platform("macos", True)
        self.assertFalse(agent.exists())
        self.assertFalse(self.mac_app.exists())
        self.assertTrue(self.settings.exists())

    def test_mac_refuses_unrelated_launch_agent_and_dry_run_writes_nothing(self):
        with patch.dict(os.environ, {}, clear=True):
            self.run_platform("macos", False, dry_run=True)
        self.assertFalse(self.agent_path().exists())
        self.agent_path().parent.mkdir(parents=True)
        self.agent_path().write_text("<plist>other</plist>", encoding="utf-8")
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(SystemExit):
                self.run_platform("macos", False)
