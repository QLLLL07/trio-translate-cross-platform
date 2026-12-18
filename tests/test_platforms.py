"""Platform path helpers and Python version gating without touching the host OS."""

import os
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

import platforms


class PlatformPathTests(TestCase):
    def test_linux_xdg_paths(self):
        env = {
            "HOME": "/home/tester",
            "XDG_CONFIG_HOME": "/xdg/config",
            "XDG_CACHE_HOME": "/xdg/cache",
            "XDG_DATA_HOME": "/xdg/data",
            "XDG_STATE_HOME": "/xdg/state",
        }
        with patch.object(platforms.sys, "platform", "linux"), \
                patch.dict(os.environ, env, clear=True):
            self.assertEqual(platforms.user_dir("config"), Path("/xdg/config/trio-translate"))
            self.assertEqual(platforms.user_dir("cache"), Path("/xdg/cache/trio-translate"))
            self.assertEqual(platforms.user_dir("data"), Path("/xdg/data/trio-translate"))
            self.assertEqual(platforms.user_dir("state"), Path("/xdg/state/trio-translate"))
            self.assertEqual(platforms.settings_path(),
                             Path("/xdg/config/trio-translate/settings.toml"))
            self.assertEqual(platforms.cooldown_path(),
                             Path("/xdg/cache/trio-translate/google-limited"))
            self.assertEqual(platforms.tools_dir(),
                             Path("/xdg/data/trio-translate/tools"))

    def test_linux_legacy_defaults_unchanged(self):
        with patch.object(platforms.sys, "platform", "linux"), \
                patch.dict(os.environ, {"HOME": "/home/tester"}, clear=True):
            self.assertEqual(platforms.user_dir("config"),
                             Path("/home/tester/.config/trio-translate"))
            self.assertEqual(platforms.user_dir("cache"),
                             Path("/home/tester/.cache/trio-translate"))
            self.assertEqual(platforms.user_dir("data"),
                             Path("/home/tester/.local/share/trio-translate"))
            self.assertEqual(platforms.user_dir("state"),
                             Path("/home/tester/.local/state/trio-translate"))
            self.assertEqual(platforms.settings_path(),
                             Path("/home/tester/.config/trio-translate/settings.toml"))
            self.assertEqual(platforms.cooldown_path(),
                             Path("/home/tester/.cache/trio-translate/google-limited"))

    def test_windows_appdata_and_localappdata(self):
        env = {
            "HOME": "/home/tester",
            "APPDATA": "/win/roaming",
            "LOCALAPPDATA": "/win/local",
        }
        with patch.object(platforms.sys, "platform", "win32"), \
                patch.dict(os.environ, env, clear=True):
            self.assertEqual(platforms.user_dir("config"),
                             Path("/win/roaming/trio-translate"))
            self.assertEqual(platforms.user_dir("data"),
                             Path("/win/roaming/trio-translate"))
            self.assertEqual(platforms.user_dir("cache"),
                             Path("/win/local/trio-translate"))
            self.assertEqual(platforms.user_dir("state"),
                             Path("/win/local/trio-translate"))
            self.assertEqual(platforms.settings_path(),
                             Path("/win/roaming/trio-translate/settings.toml"))
            self.assertEqual(platforms.cooldown_path(),
                             Path("/win/local/trio-translate/google-limited"))

    def test_windows_fallbacks(self):
        with patch.object(platforms.sys, "platform", "win32"), \
                patch.dict(os.environ, {"HOME": "/home/tester"}, clear=True):
            self.assertEqual(platforms.user_dir("config"),
                             Path("/home/tester/AppData/Roaming/trio-translate"))
            self.assertEqual(platforms.user_dir("cache"),
                             Path("/home/tester/AppData/Local/trio-translate"))

    def test_macos_application_support_and_caches(self):
        with patch.object(platforms.sys, "platform", "darwin"), \
                patch.dict(os.environ, {"HOME": "/Users/tester"}, clear=True):
            base = Path("/Users/tester/Library/Application Support/trio-translate")
            self.assertEqual(platforms.user_dir("config"), base)
            self.assertEqual(platforms.user_dir("data"), base)
            self.assertEqual(platforms.user_dir("state"), base)
            self.assertEqual(platforms.user_dir("cache"),
                             Path("/Users/tester/Library/Caches/trio-translate"))
            self.assertEqual(platforms.settings_path(), base / "settings.toml")
            self.assertEqual(platforms.cooldown_path(),
                             Path("/Users/tester/Library/Caches/trio-translate/google-limited"))

    def test_helpers_and_validation(self):
        self.assertTrue(platforms.python_supported((3, 11)))
        self.assertTrue(platforms.python_supported((3, 12)))
        self.assertFalse(platforms.python_supported((3, 10)))
        with self.assertRaises(ValueError):
            platforms.user_dir("unknown")
