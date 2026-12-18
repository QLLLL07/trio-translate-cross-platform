#!/usr/bin/env python3
"""Install Trio for this user without requiring root access."""

import argparse
from datetime import datetime
import hashlib
from pathlib import Path
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from xml.sax.saxutils import escape as _xml_escape

import hotkeys
import platforms
import runtime
from platforms import (is_linux, is_macos, is_windows, settings_path, tools_dir,
                       user_dir)
from translator import (Settings, TranslationError, format_settings,
                        settings as load_settings)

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
INVOKE_BIND = f'''    Super+Shift+I repeat=false hotkey-overlay-title="Open Trio Translate" {{ spawn "{COMMAND}" "--invoke"; }}
'''
def _desktop_entry_text():
    return f'''[Desktop Entry]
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


ENTRY = _desktop_entry_text()
SETTINGS_TEXT = format_settings(Settings())
WINDOWS_MARKER = "rem trio-translate launcher"
WINDOWS_SERVICE_MARKER = "rem trio-translate service autostart"
MAC_ID = "local.trio.Translate"
MAC_SERVICE_LABEL = "local.trio.Translate.service"
LINUX_AUTOSTART_MARKER = "X-Trio-Owned=true"
MAC_AGENT_MARKER = "<!-- TrioOwned -->"
PACKAGED = False
NIRI_BIND_TITLES = (
    "Open Trio Translate",
    "Translate selection with Trio",
    "Translate a screen region with Trio",
)
NIRI_BIND_RE = re.compile(
    r'^[^\n]*hotkey-overlay-title="(?:'
    + "|".join(re.escape(title) for title in NIRI_BIND_TITLES)
    + r')"[^\n]*\n?',
    re.MULTILINE,
)


def default_settings(proxy="", platform=None, niri=None):
    bindings = hotkeys.default_bindings(platform=platform, niri=niri)
    config = Settings(
        proxy=proxy,
        hotkey_invoke=bindings["invoke"],
        hotkey_selection=bindings["selection"],
        hotkey_screenshot=bindings["screenshot"],
    )
    return format_settings(config, platform=platform, niri=niri)


def _niri_default_bindings():
    return hotkeys.default_bindings("linux", niri=True)


def _configured_niri_bindings():
    defaults = _niri_default_bindings()
    try:
        config = load_settings(SETTINGS)
    except TranslationError as error:
        raise SystemExit(f"{error} Left niri unchanged.") from None
    bindings = {}
    for action in hotkeys.ACTIONS:
        field = hotkeys.SETTINGS_FIELDS[action]
        value = getattr(config, field, "") or defaults[action]
        try:
            bindings[action] = hotkeys.normalize_binding(value, platform="linux")
        except hotkeys.HotkeyError as error:
            raise SystemExit(
                f"Invalid {field} for {action}: {error} Left niri unchanged."
            ) from None
    try:
        return hotkeys.validate_bindings(bindings, platform="linux")
    except hotkeys.HotkeyError as error:
        raise SystemExit(f"{error} Left niri unchanged.") from None


def _niri_bind_line(key, action):
    flag = hotkeys.CLI_FLAGS[action]
    title = {
        "invoke": "Open Trio Translate",
        "selection": "Translate selection with Trio",
        "screenshot": "Translate a screen region with Trio",
    }[action]
    return (
        f'    {key} repeat=false hotkey-overlay-title="{title}" '
        f'{{ spawn "{COMMAND}" "{flag}"; }}\n'
    )


def _niri_bind_text(bindings):
    return "".join(_niri_bind_line(bindings[action], action)
                   for action in hotkeys.ACTIONS)


def _strip_niri(original):
    clean = original.replace(RULE, "")
    return NIRI_BIND_RE.sub("", clean)


def patch_niri(original, remove, bindings=None):
    clean = _strip_niri(original)
    if remove:
        return clean
    if bindings is None:
        bindings = _niri_default_bindings()
    try:
        normalized = hotkeys.validate_bindings(bindings, platform="linux")
    except hotkeys.HotkeyError as error:
        raise SystemExit(f"{error} Left niri unchanged.") from None
    marker = "binds {\n"
    if clean.count("\n" + marker) != 1:
        raise SystemExit("Could not identify the binds section. Left niri unchanged.")
    return clean.replace(
        "\n" + marker,
        "\n" + RULE + marker + _niri_bind_text(normalized),
        1,
    )


def ensure_capture_tools():
    """Use system packages when available or unpack verified Arch binaries locally."""
    directory = tools_dir()
    for name in ("slurp", "grim"):
        target = directory / name
        if shutil.which(name) or os.access(target, os.X_OK):
            continue
        if not (shutil.which("pacman") and shutil.which("curl") and
                shutil.which("bsdtar")):
            raise SystemExit(
                "Install slurp and grim with your system package manager first. "
                "The automatic fallback helper needs Arch's pacman, curl and bsdtar."
            )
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
        directory.mkdir(parents=True, exist_ok=True)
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


def _write_default_settings(dry_run=False, platform=None, niri=None):
    if SETTINGS.exists():
        return
    if dry_run:
        print(f"[dry-run] Would create {SETTINGS} with direct proxy default")
        return
    _write_text(SETTINGS, default_settings(proxy="", platform=platform, niri=niri))


def _check_unrelated_owned_file(path, marker, label):
    if path.exists():
        try:
            text = _read_text(path)
        except OSError:
            raise SystemExit(f"Could not read {label} at {path}. Left unchanged.") from None
        if marker not in text:
            raise SystemExit(f"Unrelated {label} at {path}. Left unchanged.")


def _write_owned_file(path, text, marker, dry_run=False, label="launcher",
                      newline=None):
    if not dry_run:
        _check_unrelated_owned_file(path, marker, label)
    if dry_run:
        if not path.exists():
            print(f"[dry-run] Would create {path}")
        return
    if path.exists():
        try:
            if _read_text(path) == text and newline is None:
                return
        except OSError:
            pass
    _write_text(path, text, newline=newline)


def _remove_owned_file(path, marker):
    if not path.exists():
        return False
    try:
        if marker not in _read_text(path):
            return False
    except OSError:
        return False
    try:
        path.unlink()
    except OSError:
        return False
    return True


def _linux_autostart_entry():
    return CONFIG / "autostart" / "trio-translate-service.desktop"


def _linux_autostart_text():
    return f'''[Desktop Entry]
Type=Application
Name=Trio Translate shortcuts
Comment=Background global shortcut service for Trio Translate
Exec="{COMMAND}" --service
Icon={ROOT}/trio.svg
Terminal=false
NoDisplay=true
X-GNOME-Autostart-enabled=true
{LINUX_AUTOSTART_MARKER}
'''


def _windows_startup_entry():
    if platforms.is_windows() and os.getenv("APPDATA"):
        base = Path(os.environ["APPDATA"])
    else:
        base = HOME / "AppData/Roaming"
    return base / "Microsoft/Windows/Start Menu/Programs/Startup/trio-translate-service.cmd"


def _windows_exe_path():
    return ROOT / "TrioTranslate.exe"


def _windows_service_text():
    if PACKAGED:
        return f'''@echo off
{WINDOWS_SERVICE_MARKER}
chcp 65001 >nul 2>nul
start "" "{_windows_exe_path()}" --service
'''
    root = str(ROOT)
    return f'''@echo off
{WINDOWS_SERVICE_MARKER}
chcp 65001 >nul 2>nul
setlocal
set "ROOT={root}"
if exist "%ROOT%\\.venv\\Scripts\\pythonw.exe" (
    start "" "%ROOT%\\.venv\\Scripts\\pythonw.exe" "%ROOT%\\launch.py" --service
    exit /b 0
)
where pyw >nul 2>nul
if not errorlevel 1 (
    start "" pyw -3 "%ROOT%\\launch.py" --service
    exit /b 0
)
where pythonw >nul 2>nul
if not errorlevel 1 (
    start "" pythonw "%ROOT%\\launch.py" --service
    exit /b 0
)
where py >nul 2>nul
if not errorlevel 1 (
    start "" py -3 "%ROOT%\\launch.py" --service
    exit /b 0
)
start "" python "%ROOT%\\launch.py" --service
'''


def _mac_launch_agent_path():
    return HOME / "Library/LaunchAgents/local.trio.Translate.service.plist"


def _mac_launch_agent_text():
    executable = str(MAC_APP / "Contents/MacOS/TrioTranslate")
    log_path = str(STATE / "service.log")
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>{MAC_SERVICE_LABEL}</string>
  <key>ProgramArguments</key>
  <array>
    <string>{_xml_escape(executable)}</string>
    <string>--service</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><false/>
  <!-- TrioOwned -->
  <key>StandardOutPath</key><string>{_xml_escape(log_path)}</string>
  <key>StandardErrorPath</key><string>{_xml_escape(log_path)}</string>
</dict>
</plist>
'''


def _mac_launchctl(verb, path):
    if not is_macos() or sys.platform != "darwin":
        return
    executable = shutil.which("launchctl")
    if not executable:
        return
    command = [executable, "bootstrap", f"gui/{os.getuid()}", str(path)] \
        if verb == "bootstrap" else [
            executable, "bootout", f"gui/{os.getuid()}", str(path)]
    try:
        subprocess.run(
            command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, timeout=10)
    except (OSError, subprocess.SubprocessError):
        pass


def _write_mac_launch_agent(dry_run=False):
    path = _mac_launch_agent_path()
    text = _mac_launch_agent_text()
    if path.exists():
        _check_unrelated_owned_file(path, MAC_AGENT_MARKER, "launch agent")
    if dry_run:
        if not path.exists():
            print(f"[dry-run] Would create {path}")
        return
    try:
        STATE.mkdir(parents=True, exist_ok=True, mode=0o700)
    except OSError:
        pass
    _write_owned_file(path, text, MAC_AGENT_MARKER, label="launch agent")
    _mac_launchctl("bootout", path)
    _mac_launchctl("bootstrap", path)


def _remove_mac_launch_agent(dry_run=False):
    path = _mac_launch_agent_path()
    if not path.exists():
        return False
    try:
        owned = MAC_AGENT_MARKER in _read_text(path)
    except OSError:
        owned = False
    if not owned:
        return False
    if dry_run:
        print(f"[dry-run] Would remove {path}")
        return True
    _mac_launchctl("bootout", path)
    try:
        path.unlink()
    except OSError:
        return False
    return True


def _legacy_source_launcher(command):
    if not command.is_symlink():
        return False
    try:
        target = command.resolve()
    except OSError:
        return False
    return target.name == "launch" and (
        (target.parent / "launch.py").is_file() or not target.exists())


def _linux_legacy_desktop(text):
    return (
        text.startswith("[Desktop Entry]")
        and "Name=Trio Translate" in text
        and f'Exec="{COMMAND}"' in text
        and "Icon=" in text
    )


def _check_unrelated_launcher(command, expected_symlink=None):
    if (command.is_symlink() or command.exists()) and (
            not command.is_symlink() or (
                expected_symlink is not None and command.resolve() != expected_symlink)):
        if PACKAGED and _legacy_source_launcher(command):
            return
        raise SystemExit(f"Unrelated launcher at {command}. Left unchanged.")


def _check_desktop_entry(dry_run=False):
    if DESKTOP.exists() and _read_text(DESKTOP) != ENTRY:
        if PACKAGED and _linux_legacy_desktop(_read_text(DESKTOP)):
            if dry_run:
                print(f"[dry-run] Would replace Trio's existing desktop entry {DESKTOP}")
            return
        raise SystemExit(f"Unrelated launcher at {DESKTOP}. Left unchanged.")
    if dry_run and not DESKTOP.exists():
        print(f"[dry-run] Would create {DESKTOP}")


def _link_linux_command():
    if COMMAND.is_symlink():
        try:
            if COMMAND.resolve() == (ROOT / "launch").resolve():
                return
        except OSError:
            pass
        if PACKAGED and _legacy_source_launcher(COMMAND):
            COMMAND.unlink()
        else:
            return
    COMMAND.parent.mkdir(parents=True, exist_ok=True)
    COMMAND.symlink_to(ROOT / "launch")


def _install_linux(niri, remove, dry_run):
    command_owned = True
    if COMMAND.is_symlink():
        command_owned = COMMAND.resolve() == (ROOT / "launch").resolve()
    elif COMMAND.exists():
        command_owned = False
    desktop_owned = True
    if DESKTOP.exists():
        desktop_owned = _read_text(DESKTOP) == ENTRY
        if PACKAGED and not desktop_owned and _linux_legacy_desktop(_read_text(DESKTOP)):
            desktop_owned = True
    if not remove:
        _check_unrelated_launcher(COMMAND, ROOT / "launch")
        _check_desktop_entry(dry_run)
    elif not command_owned:
        print(f"Left unrelated launcher at {COMMAND} unchanged.")
    if remove and not desktop_owned:
        print(f"Left unrelated launcher at {DESKTOP} unchanged.")
    autostart = _linux_autostart_entry()
    autostart_text = _linux_autostart_text()
    session = hotkeys.linux_session()
    if not remove and not niri and session["x11"] and not session["wayland"]:
        _check_unrelated_owned_file(
            autostart, LINUX_AUTOSTART_MARKER, "autostart entry")

    if niri:
        bindings = None if remove else _configured_niri_bindings()
        original = _read_text(NIRI)
        modified = patch_niri(original, remove, bindings)
        if dry_run:
            if not remove:
                if not COMMAND.is_symlink():
                    print(f"[dry-run] Would link {COMMAND} -> {ROOT / 'launch'}")
                if not SETTINGS.exists():
                    print(f"[dry-run] Would create {SETTINGS} with direct proxy default")
                print("[dry-run] Would validate and patch niri config with "
                      f"{bindings['selection']} and {bindings['screenshot']} "
                      f"and {bindings['invoke']}")
            if original != modified:
                stamp = datetime.now().strftime("config-%Y%m%d-%H%M%S-%f.kdl")
                print(f"[dry-run] Would back up niri to {STATE / stamp}")
            if remove:
                print(f"[dry-run] Would remove {DESKTOP} and {COMMAND}")
                if autostart.exists() and LINUX_AUTOSTART_MARKER in _read_text(autostart):
                    print(f"[dry-run] Would remove {autostart}")
            return
        with tempfile.TemporaryDirectory(dir=NIRI.parent) as folder:
            new = Path(folder) / "config.kdl"
            _write_text(new, modified)
            shutil.copymode(NIRI, new)
            subprocess.run(["niri", "validate", "-c", str(new)], check=True)
            if not remove:
                if PACKAGED:
                    try:
                        ensure_capture_tools()
                    except SystemExit as error:
                        print(f"Note: {error} The screen-region shortcut will "
                              "show guidance until they are installed.")
                else:
                    ensure_capture_tools()
                DESKTOP.parent.mkdir(parents=True, exist_ok=True)
                _link_linux_command()
                _write_text(DESKTOP, ENTRY)
                _write_default_settings(platform="linux", niri=True)
                _remove_owned_file(autostart, LINUX_AUTOSTART_MARKER)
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
                if desktop_owned:
                    DESKTOP.unlink(missing_ok=True)
                if command_owned:
                    COMMAND.unlink(missing_ok=True)
                _remove_owned_file(autostart, LINUX_AUTOSTART_MARKER)
        print("Shortcuts and launcher removed." if remove else
              f"Installed Trio Translate with {bindings['selection']}, "
              f"{bindings['screenshot']} and {bindings['invoke']}.")
        return

    # Other Linux desktops: per-user launcher, desktop entry and, on X11, the
    # background shortcut service. Wayland non-niri cannot register global
    # hotkeys from a background app; document desktop shortcut setup instead.
    use_autostart = session["x11"] and not session["wayland"]
    if remove:
        if dry_run:
            print(f"[dry-run] Would remove {DESKTOP} and {COMMAND}")
            if autostart.exists() and LINUX_AUTOSTART_MARKER in _read_text(autostart):
                print(f"[dry-run] Would remove {autostart}")
            return
        if desktop_owned:
            DESKTOP.unlink(missing_ok=True)
        if command_owned:
            COMMAND.unlink(missing_ok=True)
        _remove_owned_file(autostart, LINUX_AUTOSTART_MARKER)
        print("Launcher removed.")
        return
    if dry_run:
        if not COMMAND.is_symlink():
            print(f"[dry-run] Would link {COMMAND} -> {ROOT / 'launch'}")
        if not SETTINGS.exists():
            print(f"[dry-run] Would create {SETTINGS} with direct proxy default")
        if use_autostart:
            print(f"[dry-run] Would create {autostart} for X11 global hotkeys")
        elif session["wayland"]:
            print("[dry-run] Wayland does not allow background global hotkey "
                  "registration; assign shortcuts in desktop settings.")
        return
    DESKTOP.parent.mkdir(parents=True, exist_ok=True)
    _link_linux_command()
    _write_text(DESKTOP, ENTRY)
    _write_default_settings(platform="linux", niri=False)
    if use_autostart:
        _write_owned_file(
            autostart, autostart_text, LINUX_AUTOSTART_MARKER,
            label="autostart entry")
        print("Installed Trio Translate launcher and X11 shortcut service for "
              "this user. Global shortcuts take effect after the next login "
              "or after running `trio-translate --service` in the background.")
    elif session["wayland"]:
        print("Installed Trio Translate launcher for this user. This Wayland "
              "desktop does not let a background app register global hotkeys "
              "and no generic desktop portal is assumed. Add custom shortcuts "
              "in your desktop's keyboard settings for `trio-translate "
              "--invoke`, `trio-translate --selection` and `trio-translate "
              "--screen` (or install niri's optional integration).")
    else:
        print("Installed Trio Translate launcher for this user. Add --invoke, "
              "--selection and --screen shortcuts in your desktop settings if "
              "desired.")


def _windows_command_text():
    if PACKAGED:
        return f'''@echo off
{WINDOWS_MARKER}
chcp 65001 >nul 2>nul
start "" "{_windows_exe_path()}" %*
'''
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


WINDOWS_SHORTCUT_NAME = "Trio Translate.lnk"
WINDOWS_SHORTCUT_COM = '''$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$action = $env:TRIO_LNK_ACTION
$path = $env:TRIO_LNK_PATH
if ($action -eq "remove") {
    if (Test-Path -LiteralPath $path) {
        Remove-Item -LiteralPath $path -Force
    }
    exit 0
}
$shell = New-Object -ComObject WScript.Shell
if ($action -eq "query") {
    if (Test-Path -LiteralPath $path) {
        $shortcut = $shell.CreateShortcut($path)
        [Console]::Out.Write($shortcut.TargetPath)
    }
    exit 0
}
$shortcut = $shell.CreateShortcut($path)
$shortcut.TargetPath = $env:TRIO_LNK_TARGET
$shortcut.WorkingDirectory = $env:TRIO_LNK_WORKDIR
$shortcut.Description = "Trio Translate"
$shortcut.Save()
'''


def _windows_programs_dir():
    if is_windows() and os.getenv("APPDATA"):
        base = Path(os.environ["APPDATA"])
    else:
        base = HOME / "AppData/Roaming"
    return base / "Microsoft/Windows/Start Menu/Programs"


def _windows_shortcut_path():
    return _windows_programs_dir() / WINDOWS_SHORTCUT_NAME


def _powershell_path():
    for name in ("powershell.exe", "powershell"):
        found = shutil.which(name)
        if found:
            return found
    system_root = os.getenv("SystemRoot", r"C:\Windows")
    candidate = Path(system_root) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    if candidate.is_file():
        return str(candidate)
    return None


def _windows_shortcut_action(action, path, target=None):
    """Create/query/remove a Start Menu shortcut on real Windows only."""
    if sys.platform != "win32":
        return None
    powershell = _powershell_path()
    if not powershell:
        raise SystemExit(
            "Windows PowerShell is required to create or remove the Trio "
            "Start Menu shortcut. Run the installer from a standard Windows "
            "PowerShell prompt.")
    with tempfile.TemporaryDirectory() as folder:
        script = Path(folder) / "shortcut.ps1"
        script.write_text(WINDOWS_SHORTCUT_COM, encoding="utf-8")
        env = dict(os.environ)
        env.update({
            "TRIO_LNK_ACTION": action,
            "TRIO_LNK_PATH": str(path),
            "TRIO_LNK_TARGET": str(target or ""),
            "TRIO_LNK_WORKDIR": str(Path(target).parent) if target else "",
        })
        result = subprocess.run(
            [powershell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy",
             "Bypass", "-File", str(script)],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, env=env, timeout=30)
    if result.returncode:
        detail = result.stderr.decode("utf-8", errors="replace").strip().splitlines()
        reason = detail[0] if detail else f"exit {result.returncode}"
        raise SystemExit(f"Couldn't update the Start Menu shortcut: {reason}")
    if action == "query":
        return result.stdout.decode("utf-8", errors="replace").strip()
    return ""


def _windows_shortcut_target_matches(path, expected_target):
    target = _windows_shortcut_action("query", path)
    if target is None:
        return False
    if not target:
        return False
    return os.path.normcase(os.path.abspath(target)) == os.path.normcase(
        os.path.abspath(str(expected_target)))


def _install_windows(remove, dry_run):
    command = WINDOWS_COMMAND
    try:
        command_owned = (not command.exists()
                         or WINDOWS_MARKER in _read_text(command))
    except OSError:
        command_owned = False
    if command.exists() and not command_owned and not remove:
        raise SystemExit(f"Unrelated launcher at {command}. Left unchanged.")
    startup = _windows_startup_entry()
    startup_text = _windows_service_text()
    shortcut = _windows_shortcut_path()
    shortcut_target = _windows_exe_path()
    if (PACKAGED and not remove and shortcut.exists()
            and not _windows_shortcut_target_matches(shortcut, shortcut_target)):
        raise SystemExit(f"Unrelated shortcut at {shortcut}. Left unchanged.")
    if remove:
        if dry_run:
            print(f"[dry-run] Would remove {command}")
            if startup.exists() and WINDOWS_SERVICE_MARKER in _read_text(startup):
                print(f"[dry-run] Would remove {startup}")
            if PACKAGED and shortcut.exists():
                print(f"[dry-run] Would remove {shortcut} if owned by Trio")
            return
        if command_owned:
            command.unlink(missing_ok=True)
        else:
            print(f"Left unrelated launcher at {command} unchanged.")
        _remove_owned_file(startup, WINDOWS_SERVICE_MARKER)
        if PACKAGED and shortcut.exists():
            if _windows_shortcut_target_matches(shortcut, shortcut_target):
                _windows_shortcut_action("remove", shortcut)
            else:
                print(f"Left unrelated shortcut at {shortcut} unchanged.")
        print("Launcher removed.")
        return
    if startup.exists() and WINDOWS_SERVICE_MARKER not in _read_text(startup):
        raise SystemExit(
            f"Unrelated startup file at {startup}. Left unchanged.")
    if dry_run:
        if PACKAGED:
            print(f"[dry-run] Would create {command} (starts the packaged app)")
        else:
            print(f"[dry-run] Would create {command} (uses pythonw/pyw when available)")
        if not SETTINGS.exists():
            print(f"[dry-run] Would create {SETTINGS} with direct proxy default")
        if not startup.exists():
            print(f"[dry-run] Would create {startup} (global shortcut service)")
        if PACKAGED and not shortcut.exists():
            print(f"[dry-run] Would create {shortcut} (Start Menu shortcut)")
        return
    _write_text(command, _windows_command_text(), newline="\r\n")
    _write_default_settings(platform="win32")
    _write_file_if_changed(startup, startup_text, newline="\r\n")
    if PACKAGED:
        shortcut.parent.mkdir(parents=True, exist_ok=True)
        _windows_shortcut_action("create", shortcut, shortcut_target)
    print("Installed Trio Translate launcher at", command,
          "with per-user global shortcuts (no administrator rights needed).")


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


def _write_file_if_changed(path, text, newline=None):
    if path.exists():
        try:
            if _read_text(path) == text and newline is None:
                return
        except OSError:
            pass
    _write_text(path, text, newline=newline)


def _check_mac_app():
    if not MAC_APP.exists():
        return False
    plist = MAC_APP / "Contents/Info.plist"
    if not MAC_APP.is_dir() or not plist.is_file() or MAC_ID not in _read_text(plist):
        raise SystemExit(f"Unrelated launcher at {MAC_APP}. Left unchanged.")
    return True


def _install_macos(remove, dry_run):
    exists = False
    try:
        exists = _check_mac_app()
    except SystemExit:
        if not remove:
            raise
        print(f"Left unrelated launcher at {MAC_APP} unchanged.")
    if remove:
        if dry_run:
            print(f"[dry-run] Would remove {MAC_APP}")
            _remove_mac_launch_agent(dry_run=True)
            return
        if exists:
            shutil.rmtree(MAC_APP)
        _remove_mac_launch_agent(dry_run=False)
        print("Launcher removed.")
        return
    agent_path = _mac_launch_agent_path()
    if agent_path.exists():
        _check_unrelated_owned_file(agent_path, MAC_AGENT_MARKER, "launch agent")
    if dry_run:
        print(f"[dry-run] Would create {MAC_APP}")
        if not SETTINGS.exists():
            print(f"[dry-run] Would create {SETTINGS} with direct proxy default")
        if not agent_path.exists():
            print(f"[dry-run] Would create {agent_path} (global shortcut service)")
        return
    contents = MAC_APP / "Contents"
    executable = contents / "MacOS/TrioTranslate"
    _write_text(contents / "Info.plist", _mac_plist_text())
    _write_text(executable, _mac_script_text())
    executable.chmod(0o755)
    _write_default_settings(platform="darwin")
    _write_mac_launch_agent(dry_run=False)
    print("Installed Trio Translate app at", MAC_APP,
          "with a per-user background shortcut login item.")


def _configure_packaged_paths():
    global PACKAGED, ROOT, ENTRY, MAC_APP
    if not runtime.is_frozen():
        raise SystemExit(
            "Packaged install integration is only available in the packaged app.")
    app_root = runtime.app_root()
    PACKAGED = True
    if is_macos():
        MAC_APP = app_root
    else:
        ROOT = app_root
        if is_linux():
            ENTRY = _desktop_entry_text()
    return app_root


def _install_macos_packaged(remove, dry_run):
    app_root = runtime.app_root()
    if remove:
        try:
            exists = _check_mac_app()
        except SystemExit:
            print(f"Left unrelated launcher at {app_root} unchanged.")
            return False
        if not exists:
            print(f"Left unrelated launcher at {app_root} unchanged.")
            return False
        if dry_run:
            print(f"[dry-run] Would remove {app_root} after Trio exits")
            _remove_mac_launch_agent(dry_run=True)
            return True
        _remove_mac_launch_agent(dry_run=False)
        print("Launcher removed.")
        return True
    agent_path = _mac_launch_agent_path()
    if agent_path.exists():
        _check_unrelated_owned_file(agent_path, MAC_AGENT_MARKER, "launch agent")
    if dry_run:
        if not SETTINGS.exists():
            print(f"[dry-run] Would create {SETTINGS} with direct proxy default")
        if not agent_path.exists():
            print(f"[dry-run] Would create {agent_path} (global shortcut service)")
        return True
    _write_default_settings(platform="darwin")
    _write_mac_launch_agent(dry_run=False)
    print("Configured Trio Translate app at", app_root,
          "with a per-user background shortcut login item.")
    return True


def install_packaged(remove=False, dry_run=False):
    """Install or remove launchers for a packaged Trio build."""
    app_root = _configure_packaged_paths()
    handled = True
    if is_windows():
        if not (app_root / "TrioTranslate.exe").is_file():
            raise SystemExit(
                f"Incomplete Trio package at {app_root}. Reinstall from GitHub Releases.")
        _install_windows(remove, dry_run)
    elif is_macos():
        if not (app_root / "Contents/Info.plist").is_file() or not (
                app_root / "Contents/MacOS/TrioTranslate").is_file():
            raise SystemExit(
                f"Incomplete Trio package at {app_root}. Reinstall from GitHub Releases.")
        handled = _install_macos_packaged(remove, dry_run)
    else:
        if not (app_root / "launch").is_file() or not (
                app_root / "trio.svg").is_file():
            raise SystemExit(
                f"Incomplete Trio package at {app_root}. Reinstall from GitHub Releases.")
        _install_linux(use_niri(), remove, dry_run)
    if remove and dry_run and not is_macos():
        print(f"[dry-run] Would remove {app_root} after Trio exits")
    if remove and not dry_run and handled:
        import updater
        try:
            updater.schedule_uninstall()
        except updater.UpdateError as error:
            raise SystemExit(str(error)) from None
        print("Trio Translate will remove its installed app files after it exits. "
              "Settings, hotkeys, cache, optional tools and other user files are kept.")
    return 0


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
