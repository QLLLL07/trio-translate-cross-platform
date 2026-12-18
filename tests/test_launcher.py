"""Platform launcher dispatch tests; no real GTK/Tk window is opened."""

import contextlib
import io
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

import launch


class LauncherTests(TestCase):
    def test_linux_defaults_to_gtk(self):
        self.assertEqual(launch.select_frontend("linux", gtk_ok=True, tk_ok=True),
                         launch.GTK_SCRIPT)

    def test_linux_falls_back_to_tk_when_gtk_import_fails(self):
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            selected = launch.select_frontend("linux", gtk_ok=False, tk_ok=True)
        self.assertEqual(selected, launch.TK_SCRIPT)
        self.assertIn("GTK", stderr.getvalue())

    def test_linux_without_any_toolkit_gives_clear_error(self):
        with self.assertRaises(SystemExit) as caught:
            launch.select_frontend("linux", gtk_ok=False, tk_ok=False)
        self.assertIn("GTK 4", str(caught.exception))

    def test_windows_and_macos_use_tk(self):
        self.assertEqual(launch.select_frontend("win32", gtk_ok=True, tk_ok=True),
                         launch.TK_SCRIPT)
        self.assertEqual(launch.select_frontend("darwin", gtk_ok=True, tk_ok=True),
                         launch.TK_SCRIPT)

    def test_missing_tk_has_clear_error(self):
        for platform in ("win32", "darwin"):
            with self.subTest(platform=platform):
                with self.assertRaises(SystemExit) as caught:
                    launch.select_frontend(platform, tk_ok=False)
                self.assertIn("Tk", str(caught.exception))

    def test_old_python_is_rejected_with_message(self):
        self.assertFalse(launch.python_supported((3, 10)))
        with patch.object(launch, "python_supported", return_value=False):
            with self.assertRaises(SystemExit) as caught:
                launch.main([])
        self.assertIn("3.11", str(caught.exception))

    def test_entry_scripts_reference_dispatch_entry(self):
        root = Path(launch.__file__).resolve().parent
        for name in ("launch", "launch.py", "launch.command", "launch.cmd"):
            text = (root / name).read_text(encoding="utf-8")
            self.assertTrue((root / name).is_file())
            if name.endswith(".cmd"):
                self.assertIn("launch.py", text)
                self.assertIn("pythonw", text)
            elif name != "launch.py":
                self.assertIn('"$root/launch.py"', text)
