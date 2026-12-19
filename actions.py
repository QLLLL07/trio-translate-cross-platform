"""Shared CLI actions, selection capture and background launch helpers.

Actions are shared by launch.py, the Tk and GTK windows, the background
shortcut service and the installer.  Selection capture uses the platform's
real mechanism:

* Linux: the X11/Wayland PRIMARY selection (no clipboard overwrite).
* Windows: simulate Ctrl+C in the focused application and restore the previous
  text clipboard contents afterwards.
* macOS: check Accessibility permission, simulate Command+C and restore the
  previous text clipboard contents afterwards.
"""

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import instance
import runtime


ACTIONS = instance.ACTIONS
ACTION_FLAGS = {
    "--invoke": "invoke",
    "--selection": "selection",
    "--screen": "screenshot",
}
FLAG_BY_ACTION = {action: flag for flag, action in ACTION_FLAGS.items()}
ROOT = Path(__file__).resolve().parent


class ActionError(Exception):
    """A user-facing action failure with no captured text."""


def action_from_args(argv):
    """Return the action named by CLI flags, or None when no flag is given."""
    for argument in argv:
        if argument in ACTION_FLAGS:
            return ACTION_FLAGS[argument]
    return None


def flag_for(action):
    try:
        return FLAG_BY_ACTION[action]
    except KeyError:
        raise ActionError(f"Unknown Trio action: {action}") from None


def forward_action(action, name="app"):
    if action not in ACTIONS:
        raise ActionError(f"Unknown Trio action: {action}")
    return instance.send_action(action, name=name)


def launch_detached(action):
    """Start launch.py with an action, detached from the caller."""
    flag = flag_for(action)
    if runtime.is_frozen():
        command = [sys.executable, flag]
    else:
        command = [sys.executable, str(ROOT / "launch.py"), flag]
    options = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if sys.platform == "win32":
        options["creationflags"] = (
            getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        )
    else:
        options["start_new_session"] = True
    try:
        subprocess.Popen(command, **options)
    except OSError as error:
        raise ActionError(f"Couldn't start Trio: {error}") from None
    return True


def forward_or_launch(action, root=None):
    """Bring up an existing window with action, or start a new GUI process."""
    if action not in ACTIONS:
        raise ActionError(f"Unknown Trio action: {action}")
    if forward_action(action):
        return True
    return launch_detached(action)


# ---------------------------------------------------------------------------
# Linux primary selection

def linux_session(environ=None):
    env = os.environ if environ is None else environ
    session_type = (env.get("XDG_SESSION_TYPE") or "").lower()
    desktop = " ".join(filter(None, (
        env.get("XDG_CURRENT_DESKTOP"), env.get("XDG_SESSION_DESKTOP"),
        env.get("DESKTOP_SESSION"),
    ))).lower()
    niri = bool(env.get("NIRI_SOCKET")) or "niri" in desktop
    wayland = niri or session_type == "wayland" or bool(env.get("WAYLAND_DISPLAY"))
    x11 = (session_type == "x11" or bool(env.get("DISPLAY"))) and not wayland
    return {"wayland": wayland, "x11": x11, "niri": niri}


def _run_text(command, timeout=2.0, input_bytes=None):
    try:
        result = subprocess.run(
            command, input=input_bytes, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    return result.stdout.decode("utf-8", errors="replace")


def read_linux_primary(environ=None):
    """Read the Linux PRIMARY selection with wl-clipboard or xclip/xsel.

    Returns None when no tool or no selected text is available; front ends can
    still try their native Tk/GTK primary selection reader.
    """
    session = linux_session(environ)
    if session["wayland"] and shutil.which("wl-paste"):
        wl_paste = shutil.which("wl-paste")
        for options in (["--primary", "--no-newline"], ["--primary"]):
            text = _run_text([wl_paste, *options])
            if text is not None:
                return text
    for name, options in (
        ("xclip", ["-selection", "primary", "-o"]),
        ("xsel", ["--primary", "--output"]),
    ):
        command = shutil.which(name)
        if command:
            text = _run_text([command, *options])
            if text is not None:
                return text
    return None


def linux_selection_hint():
    return (
        "Select text in another app first. On Linux Wayland the primary "
        "selection needs a focused window and wl-clipboard (`wl-paste`); on "
        "X11 install xclip or xsel if Tk cannot read PRIMARY. You can always "
        "copy the text and press Ctrl+V in Trio."
    )


# ---------------------------------------------------------------------------
# Windows clipboard and synthetic copy

_CF_UNICODETEXT = 13
_CF_TEXT = 1
_GMEM_MOVEABLE = 0x0002
_KEYEVENTF_KEYUP = 0x0002
# Virtual keys for every modifier that can contaminate a synthetic Ctrl+C.
# Include both left/right keys and the generic aliases.
_WINDOWS_MODIFIER_KEYS = (
    0x10, 0x11, 0x12,  # VK_SHIFT, VK_CONTROL, VK_MENU (Alt)
    0x5B, 0x5C,        # VK_LWIN, VK_RWIN
    0xA0, 0xA1,        # VK_LSHIFT, VK_RSHIFT
    0xA2, 0xA3,        # VK_LCONTROL, VK_RCONTROL
    0xA4, 0xA5,        # VK_LMENU, VK_RMENU
)
_WINDOWS_RELEASE_TIMEOUT = 1.5
_WINDOWS_RELEASE_POLL = 0.01
_WINDOWS_RELEASE_SETTLE = 0.05


def _windows_open_clipboard(user32, kernel32, attempts=15):
    import time as _time
    for _ in range(attempts):
        if user32.OpenClipboard(None):
            return True
        _time.sleep(0.02)
    raise OSError("the clipboard is busy")


def _windows_module():
    import ctypes
    import ctypes.wintypes as wintypes
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.argtypes = []
    user32.EmptyClipboard.restype = wintypes.BOOL
    user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
    user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.GetClipboardData.restype = wintypes.HANDLE
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE
    user32.GetClipboardSequenceNumber.argtypes = []
    user32.GetClipboardSequenceNumber.restype = wintypes.DWORD
    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = wintypes.LPVOID
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.restype = wintypes.BOOL
    kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalFree.restype = wintypes.HGLOBAL
    return user32, kernel32


def _windows_clipboard_snapshot():
    """Return (had_text, text) from the Windows clipboard."""
    import ctypes
    user32, kernel32 = _windows_module()
    _windows_open_clipboard(user32, kernel32)
    try:
        if user32.IsClipboardFormatAvailable(_CF_UNICODETEXT):
            handle = user32.GetClipboardData(_CF_UNICODETEXT)
            if not handle:
                return False, None
            pointer = kernel32.GlobalLock(handle)
            if not pointer:
                return False, None
            try:
                text = ctypes.wstring_at(pointer)
            finally:
                kernel32.GlobalUnlock(handle)
            return True, text
        if user32.IsClipboardFormatAvailable(_CF_TEXT):
            handle = user32.GetClipboardData(_CF_TEXT)
            if not handle:
                return False, None
            pointer = kernel32.GlobalLock(handle)
            if not pointer:
                return False, None
            try:
                raw = ctypes.string_at(pointer)
            finally:
                kernel32.GlobalUnlock(handle)
            try:
                text = raw.decode("mbcs", errors="replace")
            except Exception:
                text = raw.decode("latin-1", errors="replace")
            return True, text
        return False, None
    finally:
        user32.CloseClipboard()


def _windows_clipboard_set(had_text, text):
    import ctypes
    user32, kernel32 = _windows_module()
    _windows_open_clipboard(user32, kernel32)
    try:
        user32.EmptyClipboard()
        if not had_text or text is None:
            return
        data = text.encode("utf-16-le") + b"\x00\x00"
        handle = kernel32.GlobalAlloc(_GMEM_MOVEABLE, len(data))
        if not handle:
            return
        pointer = kernel32.GlobalLock(handle)
        if not pointer:
            kernel32.GlobalFree(handle)
            return
        try:
            ctypes.memmove(pointer, data, len(data))
        finally:
            kernel32.GlobalUnlock(handle)
        if not user32.SetClipboardData(_CF_UNICODETEXT, handle):
            kernel32.GlobalFree(handle)
    finally:
        user32.CloseClipboard()


def _windows_clipboard_sequence():
    try:
        user32, _kernel32 = _windows_module()
        return int(user32.GetClipboardSequenceNumber())
    except Exception:
        return None


def _windows_modifier_keys_down():
    """Return True when Ctrl, Alt, Shift or Win is currently held down.

    GetAsyncKeyState returns a 16-bit SHORT whose high bit (0x8000) reports
    whether the key is down.  Declaring argtypes/restype explicitly keeps the
    signed result intact and avoids misreading the high bit on 64-bit Python.
    """
    import ctypes
    try:
        user32 = ctypes.windll.user32
    except AttributeError:
        return False  # Non-Windows test hosts mock these helpers.
    get_async_key_state = user32.GetAsyncKeyState
    get_async_key_state.argtypes = [ctypes.c_int]
    get_async_key_state.restype = ctypes.c_short
    return any(
        get_async_key_state(vk) & 0x8000
        for vk in _WINDOWS_MODIFIER_KEYS
    )


def _windows_wait_for_modifier_release():
    """Wait, with a strict timeout, until shortcut modifiers are released.

    A hotkey event fires while the user is still holding its modifiers, so an
    immediate synthetic Ctrl+C would be delivered as Ctrl+Alt+Shift+C.  Direct
    --selection calls have no modifiers down and return immediately.  On
    timeout no copy is attempted and the clipboard is left untouched.
    """
    if not _windows_modifier_keys_down():
        return
    deadline = time.time() + _WINDOWS_RELEASE_TIMEOUT
    while _windows_modifier_keys_down():
        if time.time() >= deadline:
            raise ActionError(
                "The Ctrl, Alt, Shift or Windows key is still held down. "
                "Release the shortcut keys and try again.")
        time.sleep(_WINDOWS_RELEASE_POLL)
    # Give the foreground app a moment to process the key-up messages before
    # injecting Ctrl+C.
    time.sleep(_WINDOWS_RELEASE_SETTLE)


def _windows_send_copy():
    import ctypes
    import ctypes.wintypes as wintypes
    user32 = ctypes.windll.user32
    user32.keybd_event.argtypes = [
        wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_void_p]
    user32.keybd_event.restype = None
    vk_control = 0x11
    vk_c = 0x43
    user32.keybd_event(vk_control, 0, 0, None)
    time.sleep(0.01)
    user32.keybd_event(vk_c, 0, 0, None)
    time.sleep(0.01)
    user32.keybd_event(vk_c, 0, _KEYEVENTF_KEYUP, None)
    user32.keybd_event(vk_control, 0, _KEYEVENTF_KEYUP, None)


def _capture_windows_selection():
    _windows_wait_for_modifier_release()
    try:
        had_text, old_text = _windows_clipboard_snapshot()
    except Exception as error:
        raise ActionError(
            f"Couldn't read the Windows clipboard to preserve it: {error}") from None
    before_sequence = _windows_clipboard_sequence()
    try:
        try:
            _windows_send_copy()
        except Exception as error:
            raise ActionError(
                "Couldn't send Ctrl+C to the active application. If it is "
                "running as administrator, Windows blocks simulated input "
                "from a non-elevated app; copy the text and press Ctrl+V in Trio."
            ) from error
        deadline = time.time() + 0.9
        changed = False
        new_text = None
        while time.time() < deadline:
            time.sleep(0.03)
            if before_sequence is not None:
                current_sequence = _windows_clipboard_sequence()
                if current_sequence is not None and current_sequence != before_sequence:
                    changed = True
                    break
            else:
                try:
                    had_new, candidate = _windows_clipboard_snapshot()
                except Exception:
                    candidate = None
                    had_new = False
                if had_new and candidate != old_text:
                    changed = True
                    new_text = candidate
                    break
        if changed:
            try:
                had_new, new_text = _windows_clipboard_snapshot()
            except Exception:
                new_text = None
            if not had_new:
                new_text = None
        if not new_text or not new_text.strip():
            raise ActionError(
                "No selected text detected. Select text in another app and try "
                "again, or copy it and press Ctrl+V in Trio.")
        return new_text.strip()
    finally:
        try:
            _windows_clipboard_set(had_text, old_text)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# macOS clipboard, Accessibility check and synthetic copy

def _mac_clipboard_get():
    try:
        result = subprocess.run(
            ["pbpaste"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=2)
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    return result.stdout.decode("utf-8", errors="replace")


def _mac_clipboard_set(text):
    try:
        subprocess.run(
            ["pbcopy"], input=(text or "").encode("utf-8"),
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2)
    except (OSError, subprocess.SubprocessError):
        pass


def _mac_framework(name):
    import ctypes
    import ctypes.util
    path = ctypes.util.find_library(name) or (
        f"/System/Library/Frameworks/{name}.framework/{name}")
    return ctypes.CDLL(path)


def _mac_accessibility_trusted():
    try:
        import ctypes
        app_services = _mac_framework("ApplicationServices")
        trusted = app_services.AXIsProcessTrusted
        trusted.argtypes = []
        trusted.restype = ctypes.c_bool
        return bool(trusted())
    except Exception:
        return False


def _mac_send_copy():
    import ctypes
    try:
        app_services = _mac_framework("ApplicationServices")
        core_foundation = _mac_framework("CoreFoundation")
        create = app_services.CGEventCreateKeyboardEvent
        create.argtypes = [ctypes.c_void_p, ctypes.c_uint16, ctypes.c_bool]
        create.restype = ctypes.c_void_p
        set_flags = app_services.CGEventSetFlags
        set_flags.argtypes = [ctypes.c_void_p, ctypes.c_uint64]
        set_flags.restype = None
        post = app_services.CGEventPost
        post.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
        post.restype = None
        release = core_foundation.CFRelease
        release.argtypes = [ctypes.c_void_p]
        release.restype = None
        for down in (True, False):
            event = create(None, 8, down)  # ANSI C key code
            if not event:
                raise OSError("could not create the keyboard event")
            set_flags(event, 1 << 20)  # kCGEventFlagMaskCommand
            post(0, event)  # kCGHIDEventTap
            release(event)
            if down:
                time.sleep(0.01)
    except ActionError:
        raise
    except Exception as error:
        raise ActionError(
            "Couldn't send Command+C to the active application. Grant "
            "Accessibility permission in System Settings > Privacy & Security > "
            "Accessibility and try again."
        ) from error


def _mac_pasteboard_change_count():
    try:
        import ctypes
        objc = ctypes.CDLL("/usr/lib/libobjc.A.dylib")
        objc.objc_getClass.argtypes = [ctypes.c_char_p]
        objc.objc_getClass.restype = ctypes.c_void_p
        objc.sel_registerName.argtypes = [ctypes.c_char_p]
        objc.sel_registerName.restype = ctypes.c_void_p
        msg_send = objc.objc_msgSend
        msg_send.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        msg_send.restype = ctypes.c_void_p
        pasteboard_class = objc.objc_getClass(b"NSPasteboard")
        pasteboard = msg_send(
            pasteboard_class, objc.sel_registerName(b"generalPasteboard"))
        if not pasteboard:
            return None
        msg_send.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        msg_send.restype = ctypes.c_long
        return int(msg_send(
            pasteboard, objc.sel_registerName(b"changeCount")))
    except Exception:
        return None


def _capture_macos_selection():
    if not _mac_accessibility_trusted():
        raise ActionError(
            "macOS Accessibility permission is needed to copy selected text "
            "from another app. Open System Settings > Privacy & Security > "
            "Accessibility, enable Trio (or the Python/Terminal app that "
            "launched it), then try again. You can also copy and press "
            "Command+V in Trio."
        )
    old_text = _mac_clipboard_get()
    before = _mac_pasteboard_change_count()
    try:
        _mac_send_copy()
        deadline = time.time() + 0.9
        changed = False
        if before is None:
            time.sleep(0.16)
            changed = True
        else:
            while time.time() < deadline:
                time.sleep(0.04)
                current = _mac_pasteboard_change_count()
                if current is not None and current != before:
                    changed = True
                    break
        text = _mac_clipboard_get()
        if before is None and old_text is not None and text == old_text:
            # Without NSPasteboard changeCount we can't prove the copy worked.
            changed = False
        if not changed or not text or not text.strip():
            raise ActionError(
                "No selected text detected. Select text in another app, allow "
                "Accessibility access for Trio/Python, and try again, or copy "
                "the text and press Command+V in Trio.")
        return text.strip()
    finally:
        _mac_clipboard_set(old_text if old_text is not None else "")


def capture_selected_text(platform=None):
    """Return the currently selected text from another application."""
    kind = sys.platform if platform is None else platform
    if kind == "win32" or kind == "windows":
        return _capture_windows_selection()
    if kind == "darwin" or kind == "macos":
        return _capture_macos_selection()
    if str(kind).startswith("linux") or kind == "linux":
        text = read_linux_primary()
        if text and text.strip():
            return text.strip()
        raise ActionError(
            "No primary selection found. " + linux_selection_hint())
    raise ActionError(f"Selection capture is not supported on {kind}.")
