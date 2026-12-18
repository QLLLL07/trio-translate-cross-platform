"""Installer dry-run and per-platform launcher tests using temporary paths."""

import contextlib
import io
import os
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch

import install


class InstallTestCase(TestCase):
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

    def run_install(self, *args, **kwargs):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            with patch.object(install, "is_linux", return_value=True), \
                    patch.object(install, "is_windows", return_value=False), \
                    patch.object(install, "is_macos", return_value=False):
                install.install(*args, **kwargs)
        return output.getvalue()

    def run_windows_install(self, *args, **kwargs):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            with patch.object(install, "is_linux", return_value=False), \
                    patch.object(install, "is_windows", return_value=True), \
                    patch.object(install, "is_macos", return_value=False):
                install.install(*args, **kwargs)
        return output.getvalue()

    def run_mac_install(self, *args, **kwargs):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            with patch.object(install, "is_linux", return_value=False), \
                    patch.object(install, "is_windows", return_value=False), \
                    patch.object(install, "is_macos", return_value=True):
                install.install(*args, **kwargs)
        return output.getvalue()


class LinuxInstallTests(InstallTestCase):
    def make_niri_config(self):
        self.niri.parent.mkdir(parents=True, exist_ok=True)
        original = '// settings\nbinds {\n    Print { screenshot; }\n}\n'
        self.niri.write_text(original, encoding="utf-8")
        return original

    def test_niri_dry_run_makes_no_changes(self):
        original = self.make_niri_config()
        output = self.run_install(False, dry_run=True)
        self.assertEqual(self.niri.read_text(encoding="utf-8"), original)
        self.assertFalse(self.command.exists())
        self.assertFalse(self.desktop.exists())
        self.assertFalse(self.settings.exists())
        self.assertIn("Super+Shift+T", output)
        self.assertIn("Super+Shift+S", output)
        self.assertIn("dry-run", output)
        self.assertIn("127.0.0.1:10808", output)

    def test_niri_dry_run_uninstall_makes_no_changes(self):
        original = self.make_niri_config()
        output = self.run_install(True, dry_run=True)
        self.assertEqual(self.niri.read_text(encoding="utf-8"), original)
        self.assertIn("dry-run", output)
        self.assertIn("remove", output)

    def test_niri_dry_run_rejects_unrelated_launcher(self):
        self.make_niri_config()
        self.command.parent.mkdir(parents=True, exist_ok=True)
        self.command.write_text("#!/bin/sh\necho other\n", encoding="utf-8")
        with self.assertRaises(SystemExit):
            self.run_install(False, dry_run=True)

    def test_plain_linux_dry_run_avoids_loopback_proxy_default(self):
        output = self.run_install(False, dry_run=True)
        self.assertIn("Would link", output)
        self.assertIn("direct proxy default", output)
        self.assertNotIn("127.0.0.1:10808", output)
        self.assertFalse(self.command.exists())
        self.assertFalse(self.desktop.exists())
        self.assertFalse(self.settings.exists())

    def test_plain_linux_install_and_uninstall_only_user_files(self):
        output = self.run_install(False)
        self.assertIn("Installed Trio Translate", output)
        self.assertTrue(self.command.is_symlink())
        self.assertEqual(self.command.resolve(), self.project / "launch")
        self.assertEqual(self.desktop.read_text(encoding="utf-8"), install.ENTRY)
        settings = self.settings.read_text(encoding="utf-8")
        self.assertIn('proxy = ""', settings)
        self.assertNotIn("127.0.0.1:10808", settings)
        self.assertFalse(self.niri.exists())

        output = self.run_install(True)
        self.assertIn("removed", output)
        self.assertFalse(self.command.exists())
        self.assertFalse(self.desktop.exists())
        self.assertTrue(self.settings.exists())


class WindowsInstallTests(InstallTestCase):
    def test_windows_dry_run_makes_no_changes(self):
        output = self.run_windows_install(False, dry_run=True)
        self.assertIn("Would create", output)
        self.assertIn("direct proxy default", output)
        self.assertNotIn("127.0.0.1:10808", output)
        self.assertFalse(self.windows_command.exists())
        self.assertFalse(self.settings.exists())

    def test_windows_install_and_uninstall(self):
        self.run_windows_install(False)
        self.assertTrue(self.windows_command.is_file())
        text = self.windows_command.read_text(encoding="utf-8")
        self.assertIn(str(self.project), text)
        self.assertIn("launch.py", text)
        self.assertIn("pythonw", text)
        self.assertIn("pyw", text)
        settings = self.settings.read_text(encoding="utf-8")
        self.assertIn('proxy = ""', settings)
        self.assertNotIn("127.0.0.1:10808", settings)

        self.run_windows_install(True)
        self.assertFalse(self.windows_command.exists())
        self.assertTrue(self.settings.exists())

    def test_windows_refuses_unrelated_launcher(self):
        self.windows_command.parent.mkdir(parents=True, exist_ok=True)
        self.windows_command.write_text("echo unrelated\n", encoding="utf-8")
        with self.assertRaises(SystemExit):
            self.run_windows_install(False, dry_run=True)


class MacInstallTests(InstallTestCase):
    def test_mac_dry_run_makes_no_changes(self):
        output = self.run_mac_install(False, dry_run=True)
        self.assertIn("Would create", output)
        self.assertIn("direct proxy default", output)
        self.assertNotIn("127.0.0.1:10808", output)
        self.assertFalse(self.mac_app.exists())
        self.assertFalse(self.settings.exists())

    def test_mac_install_and_uninstall(self):
        self.run_mac_install(False)
        plist = self.mac_app / "Contents/Info.plist"
        executable = self.mac_app / "Contents/MacOS/TrioTranslate"
        self.assertTrue(plist.is_file())
        self.assertTrue(executable.is_file())
        self.assertTrue(os.access(executable, os.X_OK))
        self.assertIn("local.trio.Translate", plist.read_text(encoding="utf-8"))
        script = executable.read_text(encoding="utf-8")
        self.assertIn(str(self.project), script)
        self.assertIn("launch.py", script)
        self.assertIn("python3", script)
        settings = self.settings.read_text(encoding="utf-8")
        self.assertIn('proxy = ""', settings)
        self.assertNotIn("127.0.0.1:10808", settings)

        self.run_mac_install(True)
        self.assertFalse(self.mac_app.exists())
        self.assertTrue(self.settings.exists())

    def test_mac_refuses_unrelated_app(self):
        plist = self.mac_app / "Contents/Info.plist"
        plist.parent.mkdir(parents=True, exist_ok=True)
        plist.write_text("<plist><dict></dict></plist>", encoding="utf-8")
        with self.assertRaises(SystemExit):
            self.run_mac_install(False, dry_run=True)


class SettingsTemplateTests(TestCase):
    def test_old_niri_proxy_default_preserved_and_new_platforms_direct(self):
        self.assertIn('proxy = "http://127.0.0.1:10808"',
                      install.default_settings(install._settings_proxy_default(True)))
        self.assertIn('proxy = ""',
                      install.default_settings(install._settings_proxy_default(False)))
        self.assertEqual(install._settings_proxy_default(True), "http://127.0.0.1:10808")
        self.assertEqual(install._settings_proxy_default(False), "")
