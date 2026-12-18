#!/usr/bin/env python3
"""Install Trio for this user without requiring root access."""

import argparse
from datetime import datetime
import hashlib
from pathlib import Path
import os
import shlex
import shutil
import subprocess
import tempfile

from platforms import (is_linux, is_macos, is_windows, settings_path, user_dir)

ROOT = Path(__file__).resolve().parent
HOME = Path.home()
SETTINGS = settings_path()
CONFIG = SETTINGS.parent.parent
NIRI = (CONFIG / "niri/config.kdl").resolve()
COMMAND = HOME / ".local/bin/trio-translate"
DESKTOP = user_dir("data") / "applications/local.trio.Translate.desktop"
STATE = user_dir("state")
WINDOWS_COMMAND = user_dir("data") / "trio-translate.cmd"
MAC_APP = HOME / "Applications/Trio Translate.app"
RULE = r'''// Trio Translate
window-rule {
    match app-id=r#"^local\.trio\.Translate$"#
    open-floating true
    open-focused true
    default-floating-position x=0 y=230 relative-to="top"
    default-column-width {}
    geometry-corner-radius 14
    clip-to-geometry true
    focus-ring {
        width 2
        active-color "#389783"
    }
}

'''
BIND = f'''    Super+Shift+T repeat=false hotkey-overlay-title="Translate selection with Trio" {{ spawn "{COMMAND}" "--selection"; }}
'''
SCREEN_BIND = f'''    Super+Shift+S repeat=false hotkey-overlay-title="Translate a screen region with Trio" {{ spawn "{COMMAND}" "--screen"; }}
'''
ENTRY = f'''[Desktop Entry]
Type=Application
Name=Trio Translate
GenericName=Translator
Comment=Translate between English, Japanese and Simplified Chinese
Exec="{COMMAND}"
Icon={ROOT}/trio.svg
Terminal=false
Categories=Education;Languages;
Keywords=translate;Japanese;Chinese;English;翻译;翻訳;
StartupNotify=true
'''
SETTINGS_TEXT = '''# Fallback when the desktop has no HTTPS_PROXY. Use "" for direct access.
proxy = "{proxy}"
# "auto" allows MyMemory when Google is rate limited. Or use "google" or "mymemory".
provider = "auto"
'''
WINDOWS_MARKER = "rem trio-translate launcher"
MAC_ID = "local.trio.Translate"


def default_settings(proxy):
    return SETTINGS_TEXT.format(proxy=proxy)


def patch_niri(original, remove):
    clean = original.replace(RULE, "").replace(BIND, "").replace(SCREEN_BIND, "")
    if remove:
        return clean
    marker = "binds {\n"
    if clean.count("\n" + marker) != 1:
        raise SystemExit("Could not identify the binds section. Left niri unchanged.")
    return clean.replace("\n" + marker, "\n" + RULE + marker + BIND + SCREEN_BIND, 1)


def ensure_capture_tools():
    """Use system packages when available or unpack verified Arch binaries locally."""
    directory = ROOT / ".tools"
    for name in ("slurp", "grim"):
        target = directory / name
        if shutil.which(name) or os.access(target, os.X_OK):
            continue
        package = subprocess.check_output(
            ["pacman", "-Sp", "--print-format", "%n %h %l", name],
            text=True, encoding="utf-8")
        digest, url = next(row.split()[1:] for row in package.splitlines()
                           if row.startswith(name + " "))
        archive = f"https://archive.archlinux.org/packages/{name[0]}/{name}/{url.split('/')[-1]}"
        for mirror in (url, archive):
            data = subprocess.run(["curl", "-fsSL", "--max-time", "25", mirror],
                                  stdout=subprocess.PIPE)
            if not data.returncode and hashlib.sha256(data.stdout).hexdigest() == digest:
                break
        else:
            raise SystemExit(f"Couldn't verify the Arch package for {name}.")
        contents = subprocess.check_output(["bsdtar", "-xOf", "-", f"usr/bin/{name}"],
                                           input=data.stdout)
        directory.mkdir(exist_ok=True)
        target.write_bytes(contents)
        target.chmod(0o755)


def _read_text(path):
    return path.read_text(encoding="utf-8")


def _write_text(path, text, newline=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    if newline is None:
        path.write_text(text, encoding="utf-8")
    else:
        path.write_text(text, encoding="utf-8", newline=newline)


def _settings_proxy_default(is_niri):
    # Old Linux+niri installs keep their local proxy default; new platforms
    # should not pretend a proxy is running on 127.0.0.1:10808.
    return "http://127.0.0.1:10808" if is_niri else ""


def _write_default_settings(proxy, dry_run=False):
    if SETTINGS.exists():
        return
    if dry_run:
        print(f"[dry-run] Would create {SETTINGS}")
        return
    _write_text(SETTINGS, default_settings(proxy))


def _check_unrelated_launcher(command, expected_symlink=None):
    if (command.is_symlink() or command.exists()) and (
            not command.is_symlink() or (
                expected_symlink is not None and command.resolve() != expected_symlink)):
        raise SystemExit(f"Unrelated launcher at {command}. Left unchanged.")


def _check_desktop_entry(dry_run=False):
    if DESKTOP.exists() and _read_text(DESKTOP) != ENTRY:
        raise SystemExit(f"Unrelated launcher at {DESKTOP}. Left unchanged.")
    if dry_run and not DESKTOP.exists():
        print(f"[dry-run] Would create {DESKTOP}")


def _install_linux(niri, remove, dry_run):
    _check_unrelated_launcher(COMMAND, ROOT / "launch")
    _check_desktop_entry(dry_run)

    if niri:
        original = _read_text(NIRI)
        modified = patch_niri(original, remove)
        if dry_run:
            if not remove:
                if not COMMAND.is_symlink():
                    print(f"[dry-run] Would link {COMMAND} -> {ROOT / 'launch'}")
                if not SETTINGS.exists():
                    print(f"[dry-run] Would create {SETTINGS} with proxy default "
                          f"{_settings_proxy_default(True)}")
                print("[dry-run] Would validate and patch niri config with "
                      "Super+Shift+T and Super+Shift+S")
            if original != modified:
                stamp = datetime.now().strftime("config-%Y%m%d-%H%M%S-%f.kdl")
                print(f"[dry-run] Would back up niri to {STATE / stamp}")
            if remove:
                print(f"[dry-run] Would remove {DESKTOP} and {COMMAND}")
            return
        with tempfile.TemporaryDirectory(dir=NIRI.parent) as folder:
            new = Path(folder) / "config.kdl"
            _write_text(new, modified)
            shutil.copymode(NIRI, new)
            subprocess.run(["niri", "validate", "-c", str(new)], check=True)
            if not remove:
                ensure_capture_tools()
                COMMAND.parent.mkdir(parents=True, exist_ok=True)
                DESKTOP.parent.mkdir(parents=True, exist_ok=True)
                if not COMMAND.is_symlink():
                    COMMAND.symlink_to(ROOT / "launch")
                _write_text(DESKTOP, ENTRY)
                _write_default_settings(_settings_proxy_default(True))
            if original != modified:
                backup_dir = STATE
                if not dry_run:
                    backup_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
                backup = backup_dir / datetime.now().strftime("config-%Y%m%d-%H%M%S-%f.kdl")
                if _read_text(NIRI) != original:
                    raise SystemExit("The niri file changed during installation. Please retry.")
                shutil.copy2(NIRI, backup)
                new.replace(NIRI)
                print("Backed up niri to", backup)
            if remove:
                DESKTOP.unlink(missing_ok=True)
                COMMAND.unlink(missing_ok=True)
        print("Shortcuts and launcher removed." if remove else
              "Installed Trio Translate with Super+Shift+T and Super+Shift+S.")
        return

    # Other Linux desktops: only per-user launcher and desktop entry.
    if remove:
        if dry_run:
            print(f"[dry-run] Would remove {DESKTOP} and {COMMAND}")
            return
        DESKTOP.unlink(missing_ok=True)
        COMMAND.unlink(missing_ok=True)
        print("Launcher removed.")
        return
    if dry_run:
        if not COMMAND.is_symlink():
            print(f"[dry-run] Would link {COMMAND} -> {ROOT / 'launch'}")
        if not SETTINGS.exists():
            print(f"[dry-run] Would create {SETTINGS} with direct proxy default")
        return
    COMMAND.parent.mkdir(parents=True, exist_ok=True)
    DESKTOP.parent.mkdir(parents=True, exist_ok=True)
    if not COMMAND.is_symlink():
        COMMAND.symlink_to(ROOT / "launch")
    _write_text(DESKTOP, ENTRY)
    _write_default_settings(_settings_proxy_default(False))
    print("Installed Trio Translate launcher for this user. Add --selection and "
          "--screen shortcuts in your desktop settings if desired.")


def _windows_command_text():
    root = str(ROOT)
    return f'''@echo off
{WINDOWS_MARKER}
chcp 65001 >nul 2>nul
setlocal
set "ROOT={root}"
if exist "%ROOT%\\.venv\\Scripts\\pythonw.exe" (
    start "" "%ROOT%\\.venv\\Scripts\\pythonw.exe" "%ROOT%\\launch.py" %*
    exit /b 0
)
where pyw >nul 2>nul
if not errorlevel 1 (
    start "" pyw -3 "%ROOT%\\launch.py" %*
    exit /b 0
)
where pythonw >nul 2>nul
if not errorlevel 1 (
    start "" pythonw "%ROOT%\\launch.py" %*
    exit /b 0
)
where py >nul 2>nul
if not errorlevel 1 (
    py -3 "%ROOT%\\launch.py" %*
    exit /b %errorlevel%
)
python "%ROOT%\\launch.py" %*
'''


def _install_windows(remove, dry_run):
    command = WINDOWS_COMMAND
    if command.exists() and WINDOWS_MARKER not in _read_text(command):
        raise SystemExit(f"Unrelated launcher at {command}. Left unchanged.")
    if remove:
        if dry_run:
            print(f"[dry-run] Would remove {command}")
            return
        command.unlink(missing_ok=True)
        print("Launcher removed.")
        return
    if dry_run:
        print(f"[dry-run] Would create {command} (uses pythonw/pyw when available)")
        if not SETTINGS.exists():
            print(f"[dry-run] Would create {SETTINGS} with direct proxy default")
        return
    _write_text(command, _windows_command_text(), newline="\r\n")
    _write_default_settings(_settings_proxy_default(False))
    print("Installed Trio Translate launcher at", command)


def _mac_script_text():
    root = shlex.quote(str(ROOT))
    return f'''#!/bin/sh
set -eu
ROOT={root}
if [ -x "$ROOT/.venv/bin/python" ]; then
    PY="$ROOT/.venv/bin/python"
elif command -v python3 >/dev/null 2>&1; then
    PY=$(command -v python3)
else
    PY=/usr/bin/python3
fi
exec "$PY" "$ROOT/launch.py" "$@"
'''


def _mac_plist_text():
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>Trio Translate</string>
  <key>CFBundleDisplayName</key><string>Trio Translate</string>
  <key>CFBundleIdentifier</key><string>{MAC_ID}</string>
  <key>CFBundleExecutable</key><string>TrioTranslate</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>NSHighResolutionCapable</key><true/>
</dict>
</plist>
'''


def _check_mac_app():
    if not MAC_APP.exists():
        return False
    plist = MAC_APP / "Contents/Info.plist"
    if not MAC_APP.is_dir() or not plist.is_file() or MAC_ID not in _read_text(plist):
        raise SystemExit(f"Unrelated launcher at {MAC_APP}. Left unchanged.")
    return True


def _install_macos(remove, dry_run):
    exists = _check_mac_app()
    if remove:
        if dry_run:
            print(f"[dry-run] Would remove {MAC_APP}")
            return
        if exists:
            shutil.rmtree(MAC_APP)
        print("Launcher removed.")
        return
    if dry_run:
        print(f"[dry-run] Would create {MAC_APP}")
        if not SETTINGS.exists():
            print(f"[dry-run] Would create {SETTINGS} with direct proxy default")
        return
    contents = MAC_APP / "Contents"
    executable = contents / "MacOS/TrioTranslate"
    _write_text(contents / "Info.plist", _mac_plist_text())
    _write_text(executable, _mac_script_text())
    executable.chmod(0o755)
    _write_default_settings(_settings_proxy_default(False))
    print("Installed Trio Translate app at", MAC_APP)


def use_niri():
    return is_linux() and NIRI.is_file()


def install(remove=False, dry_run=False):
    if is_windows():
        _install_windows(remove, dry_run)
    elif is_macos():
        _install_macos(remove, dry_run)
    else:
        _install_linux(use_niri(), remove, dry_run)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Install or remove Trio Translate launchers.")
    parser.add_argument("--uninstall", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    install(args.uninstall, dry_run=args.dry_run)
