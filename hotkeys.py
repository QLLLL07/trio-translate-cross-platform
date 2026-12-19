"""Global hotkey configuration and per-platform registration.

Trio uses native, per-user APIs so shortcuts work without administrator or
root privileges:

* Windows: ``RegisterHotKey`` in the background service.
* macOS: Carbon ``RegisterEventHotKey`` in the background service.  Registering
  the shortcut itself does not need Accessibility permission, but copying the
  selected text from another app does.
* Linux/X11: ``XGrabKey`` on the root window in the background service.
* Linux/Wayland: compositors do not let an ordinary application grab global
  keys.  niri bindings are managed in niri's own ``config.kdl``; other Wayland
  desktops should map desktop shortcuts to Trio's CLI actions.  The optional
  xdg-desktop-portal GlobalShortcuts interface is not universally available
  and is not assumed here.

The module only imports the native libraries when a backend is started, so it
can be imported safely on every platform and in tests.
"""

import ctypes
import os
import sys
import threading
import time

from platforms import is_linux, is_macos, is_windows  # noqa: F401


ACTIONS = ("invoke", "selection", "screenshot")
ACTION_LABELS = {
    "invoke": "Open Trio",
    "selection": "Translate selection",
    "screenshot": "Translate screen region",
}
SETTINGS_FIELDS = {
    "invoke": "hotkey_invoke",
    "selection": "hotkey_selection",
    "screenshot": "hotkey_screenshot",
}
CLI_FLAGS = {
    "invoke": "--invoke",
    "selection": "--selection",
    "screenshot": "--screen",
}

# Modifier aliases accepted in settings.toml.  "Super" means the Windows key
# on Windows/Linux and the Command key on macOS.
_MODIFIER_ALIASES = {
    "ctrl": "Ctrl",
    "control": "Ctrl",
    "alt": "Alt",
    "opt": "Alt",
    "option": "Alt",
    "shift": "Shift",
    "super": "Super",
    "meta": "Super",
    "win": "Super",
    "windows": "Super",
    "cmd": "Super",
    "command": "Super",
}

_KEY_ALIASES = {
    "space": "Space",
    "spacebar": "Space",
    "enter": "Enter",
    "return": "Enter",
    "tab": "Tab",
    "backspace": "Backspace",
    "delete": "Delete",
    "del": "Delete",
    "insert": "Insert",
    "ins": "Insert",
    "home": "Home",
    "end": "End",
    "pageup": "PageUp",
    "pgup": "PageUp",
    "pagedown": "PageDown",
    "pgdown": "PageDown",
    "up": "Up",
    "down": "Down",
    "left": "Left",
    "right": "Right",
    "escape": "Escape",
    "esc": "Escape",
    "printscreen": "PrintScreen",
    "prtsc": "PrintScreen",
    "print": "PrintScreen",
}

_NAMED_KEYS = {
    "Space", "Enter", "Tab", "Backspace", "Delete", "Insert", "Home", "End",
    "PageUp", "PageDown", "Up", "Down", "Left", "Right", "Escape",
    "PrintScreen",
} | {f"F{number}" for number in range(1, 25)}


class HotkeyError(Exception):
    """A user-facing explanation for an invalid or unavailable hotkey."""


def normalize_platform(platform=None):
    platform = platform or sys.platform
    if platform.startswith("linux"):
        return "linux"
    if platform in ("win32", "cygwin"):
        return "windows"
    if platform == "darwin":
        return "macos"
    return platform


def linux_session(environ=None):
    """Describe the current Linux display session without opening a display.

    The same rules as capture.py: niri is Wayland even if XWayland sets DISPLAY.
    A session with neither Wayland nor X11 is treated as headless.
    """
    env = os.environ if environ is None else environ
    session_type = (env.get("XDG_SESSION_TYPE") or "").lower()
    desktop = " ".join(filter(None, (
        env.get("XDG_CURRENT_DESKTOP"),
        env.get("XDG_SESSION_DESKTOP"),
        env.get("DESKTOP_SESSION"),
    ))).lower()
    niri = bool(env.get("NIRI_SOCKET")) or "niri" in desktop
    wayland = niri or session_type == "wayland" or bool(env.get("WAYLAND_DISPLAY"))
    x11 = (session_type == "x11" or bool(env.get("DISPLAY"))) and not wayland
    return {
        "wayland": wayland,
        "x11": x11,
        "niri": niri,
        "desktop": desktop,
        "session_type": session_type,
    }


def default_bindings(platform=None, niri=None, environ=None):
    """Return the documented default binding for each action.

    niri keeps the original Super+Shift+T selection and Super+Shift+S region
    shortcuts and adds Super+Shift+I for opening Trio.  Other platforms use
    Ctrl+Alt+Shift+I/T/S (Control+Option+Shift on macOS), which avoids common
    OS and desktop shortcuts such as Cmd+Shift+T, Super+Space or Print.
    """
    kind = normalize_platform(platform)
    if kind == "linux":
        if niri is None:
            niri = linux_session(environ)["niri"]
        if niri:
            return {
                "invoke": "Super+Shift+I",
                "selection": "Super+Shift+T",
                "screenshot": "Super+Shift+S",
            }
    return {
        "invoke": "Ctrl+Alt+Shift+I",
        "selection": "Ctrl+Alt+Shift+T",
        "screenshot": "Ctrl+Alt+Shift+S",
    }


def _canonical_key(part, original):
    lowered = part.lower()
    if lowered in _KEY_ALIASES:
        return _KEY_ALIASES[lowered]
    if len(part) == 1:
        char = part.upper()
        if char.isascii() and char.isalnum():
            return char
    if len(lowered) >= 2 and lowered[0] == "f" and lowered[1:].isdigit():
        number = int(lowered[1:])
        if 1 <= number <= 24:
            return f"F{number}"
    raise HotkeyError(
        f"Unsupported key {part!r} in hotkey {original!r}. Use a letter, digit, "
        "F1-F24 or a key such as Space, Enter or PageUp."
    )


def parse_binding(value, platform=None):
    """Return (modifiers tuple, canonical key) or raise HotkeyError."""
    if not isinstance(value, str) or not value.strip():
        raise HotkeyError("Hotkey must be a combination like Ctrl+Alt+Shift+T.")
    parts = [part.strip() for part in value.split("+")]
    if any(not part for part in parts):
        raise HotkeyError(f"Invalid hotkey {value!r}: empty modifier or key.")
    modifiers = []
    key = None
    for part in parts:
        lowered = part.lower()
        if lowered in _MODIFIER_ALIASES:
            modifier = _MODIFIER_ALIASES[lowered]
            if modifier in modifiers:
                raise HotkeyError(
                    f"Invalid hotkey {value!r}: {part} is listed more than once.")
            modifiers.append(modifier)
        else:
            if key is not None:
                raise HotkeyError(
                    f"Invalid hotkey {value!r}: use only one non-modifier key.")
            key = _canonical_key(part, value)
    if key is None:
        raise HotkeyError(f"Invalid hotkey {value!r}: add a key such as T or Space.")
    if not modifiers:
        raise HotkeyError(
            f"Invalid hotkey {value!r}: include at least one modifier such as "
            "Ctrl, Alt, Shift or Super.")
    return tuple(modifiers), key


def normalize_binding(value, platform=None):
    """Validate and render a binding using canonical modifier/key names."""
    modifiers, key = parse_binding(value, platform)
    return "+".join((*modifiers, key))


def binding_setting_key(action):
    return SETTINGS_FIELDS.get(action, action)


# ---------------------------------------------------------------------------
# Per-platform key and modifier maps

_WINDOWS_SPECIAL_KEYS = {
    "Space": 0x20, "Enter": 0x0D, "Tab": 0x09, "Backspace": 0x08,
    "Delete": 0x2E, "Insert": 0x2D, "Home": 0x24, "End": 0x23,
    "PageUp": 0x21, "PageDown": 0x22, "Up": 0x26, "Down": 0x28,
    "Left": 0x25, "Right": 0x27, "Escape": 0x1B, "PrintScreen": 0x2C,
}
_WINDOWS_MODIFIERS = {
    "Ctrl": 0x0002, "Alt": 0x0001, "Shift": 0x0004, "Super": 0x0008,
}

_MAC_KEYS = {
    "A": 0, "S": 1, "D": 2, "F": 3, "H": 4, "G": 5, "Z": 6, "X": 7,
    "C": 8, "V": 9, "B": 11, "Q": 12, "W": 13, "E": 14, "R": 15, "Y": 16,
    "T": 17, "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23,
    "9": 25, "7": 26, "8": 28, "0": 29, "O": 31, "U": 32, "I": 34,
    "P": 35, "L": 37, "J": 38, "K": 40, "N": 45, "M": 46,
    "Tab": 48, "Space": 49, "Backspace": 51, "Delete": 117,
    "Insert": 114, "Home": 115, "End": 119, "PageUp": 116,
    "PageDown": 121, "Up": 126, "Down": 125, "Left": 123, "Right": 124,
    "Escape": 53, "PrintScreen": None,
    "F1": 122, "F2": 120, "F3": 99, "F4": 118, "F5": 96, "F6": 97,
    "F7": 98, "F8": 100, "F9": 101, "F10": 109, "F11": 103, "F12": 111,
    "F13": 105, "F14": 107, "F15": 113, "F16": 106, "F17": 64,
    "F18": 79, "F19": 80, "F20": 90,
}
_MAC_MODIFIERS = {
    "Ctrl": 0x1000,   # controlKey
    "Alt": 0x0800,    # optionKey
    "Shift": 0x0200,  # shiftKey
    "Super": 0x0100,  # cmdKey
}

_X11_KEYSYMS = {
    "Space": "space", "Enter": "Return", "Tab": "Tab",
    "Backspace": "BackSpace", "Delete": "Delete", "Insert": "Insert",
    "Home": "Home", "End": "End", "PageUp": "Prior", "PageDown": "Next",
    "Up": "Up", "Down": "Down", "Left": "Left", "Right": "Right",
    "Escape": "Escape", "PrintScreen": "Print",
}
_X11_MODIFIERS = {
    "Ctrl": 1 << 2,   # ControlMask
    "Alt": 1 << 3,    # Mod1Mask
    "Shift": 1 << 0,  # ShiftMask
    "Super": 1 << 6,  # Mod4Mask
}
_X11_LOCK_MASKS = (1 << 1, 1 << 4)  # CapsLock and NumLock (Mod2)


def _windows_key(key):
    if key in _WINDOWS_SPECIAL_KEYS:
        return _WINDOWS_SPECIAL_KEYS[key]
    if len(key) == 1 and key.isalnum():
        return ord(key)
    if key.startswith("F") and key[1:].isdigit():
        number = int(key[1:])
        if 1 <= number <= 24:
            return 0x6F + number
    raise HotkeyError(f"The key {key} is not supported on Windows global hotkeys.")


def _mac_key(key):
    if key in _MAC_KEYS and _MAC_KEYS[key] is not None:
        return _MAC_KEYS[key]
    raise HotkeyError(
        f"The key {key} is not supported on macOS global hotkeys on this layout.")


def _x11_keysym(key):
    if key in _X11_KEYSYMS:
        return _X11_KEYSYMS[key]
    if len(key) == 1:
        return key.lower() if key.isalpha() else key
    if key.startswith("F") and key[1:].isdigit():
        number = int(key[1:])
        if 1 <= number <= 24:
            return f"F{number}"
    raise HotkeyError(f"The key {key} is not supported on X11 global hotkeys.")


def validate_bindings(bindings, platform=None):
    """Validate all three actions and reject duplicates.

    Returns a dict with normalized bindings in the canonical action order.
    """
    kind = normalize_platform(platform)
    result = {}
    seen = {}
    for action in ACTIONS:
        if action not in bindings:
            raise HotkeyError(f"Missing hotkey for action {action}.")
        normalized = normalize_binding(bindings[action], platform)
        modifiers, key = parse_binding(normalized)
        if kind == "windows":
            _windows_key(key)
        elif kind == "macos":
            _mac_key(key)
        elif kind == "linux":
            _x11_keysym(key)
        signature = (frozenset(modifiers), key)
        if signature in seen:
            raise HotkeyError(
                f"{seen[signature]} and {action} both use {normalized}. "
                "Give each action a different shortcut.")
        seen[signature] = action
        result[action] = normalized
    return result


class HotkeyBackend:
    """Common interface implemented by the native hotkey backends."""

    def __init__(self, bindings, on_action, platform=None):
        self.platform = normalize_platform(platform)
        self.bindings = validate_bindings(bindings, platform)
        self.on_action = on_action
        self._stop = threading.Event()
        self._started = False

    def start(self):
        raise NotImplementedError

    def run(self):
        raise NotImplementedError

    def stop(self):
        self._stop.set()

    def close(self):
        self.stop()

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *_exc):
        self.close()
        return False


class WindowsHotkeys(HotkeyBackend):
    """Register per-user global hotkeys with Win32 RegisterHotKey."""

    WM_HOTKEY = 0x0312
    WM_QUIT = 0x0012
    MOD_NOREPEAT = 0x4000

    def __init__(self, bindings, on_action, platform=None):
        super().__init__(bindings, on_action, platform)
        self._thread = None
        self._thread_id = None
        self._ready = threading.Event()
        self._error = None
        self._hotkeys = {}

    def start(self):
        if self._started:
            return
        self._ready.clear()
        self._error = None
        self._thread = threading.Thread(
            target=self._thread_main, name="trio-win-hotkeys", daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout=6):
            self.stop()
            if self._thread is not None:
                self._thread.join(timeout=1.5)
            raise HotkeyError("Timed out while registering Windows global hotkeys.")
        if self._error is not None:
            raise self._error
        self._started = True

    def _thread_main(self):
        user32 = None
        try:
            if sys.platform != "win32":
                raise HotkeyError("Windows global hotkeys are only available on Windows.")
            import ctypes.wintypes as wintypes
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            class POINT(ctypes.Structure):
                _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

            class MSG(ctypes.Structure):
                _fields_ = [
                    ("hwnd", wintypes.HWND),
                    ("message", wintypes.UINT),
                    ("wParam", wintypes.WPARAM),
                    ("lParam", wintypes.LPARAM),
                    ("time", wintypes.DWORD),
                    ("pt", POINT),
                    ("lPrivate", wintypes.DWORD),
                ]

            user32.RegisterHotKey.argtypes = [
                wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
            user32.RegisterHotKey.restype = wintypes.BOOL
            user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
            user32.UnregisterHotKey.restype = wintypes.BOOL
            user32.GetMessageW.argtypes = [
                ctypes.POINTER(MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
            user32.GetMessageW.restype = ctypes.c_int
            user32.PeekMessageW.argtypes = [
                ctypes.POINTER(MSG), wintypes.HWND, wintypes.UINT,
                wintypes.UINT, wintypes.UINT]
            user32.PeekMessageW.restype = wintypes.BOOL
            user32.PostThreadMessageW.argtypes = [
                wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
            user32.PostThreadMessageW.restype = wintypes.BOOL
            kernel32.GetCurrentThreadId.restype = wintypes.DWORD
            kernel32.GetLastError.restype = wintypes.DWORD
            self._thread_id = int(kernel32.GetCurrentThreadId())

            peek = MSG()
            user32.PeekMessageW(ctypes.byref(peek), None, 0, 0, 0)
            for index, action in enumerate(ACTIONS, start=1):
                binding = self.bindings[action]
                modifiers, key = parse_binding(binding)
                modifier_flags = 0
                for modifier in modifiers:
                    modifier_flags |= _WINDOWS_MODIFIERS[modifier]
                vk = _windows_key(key)
                try:
                    kernel32.SetLastError(0)
                except Exception:
                    pass
                if not user32.RegisterHotKey(
                        None, index, modifier_flags | self.MOD_NOREPEAT, vk):
                    code = int(kernel32.GetLastError())
                    reason = ("already in use by another application"
                              if code == 1409 else f"Windows error {code}")
                    raise HotkeyError(
                        f"Couldn't register {binding} for {ACTION_LABELS[action]} "
                        f"({reason}). Change [hotkeys] {binding_setting_key(action)} "
                        "in settings.toml and restart the shortcut service.")
                self._hotkeys[index] = action
            self._ready.set()

            msg = MSG()
            while not self._stop.is_set():
                result = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if result <= 0:
                    break
                if msg.message == self.WM_HOTKEY:
                    action = self._hotkeys.get(int(msg.wParam))
                    if action:
                        threading.Thread(
                            target=self.on_action, args=(action,), daemon=True).start()
        except HotkeyError as error:
            self._error = error
        except Exception as error:
            self._error = HotkeyError(
                f"Couldn't start Windows global hotkeys: {error}")
        finally:
            if user32 is not None:
                for hotkey_id in list(self._hotkeys):
                    try:
                        user32.UnregisterHotKey(None, hotkey_id)
                    except Exception:
                        pass
            self._hotkeys.clear()
            self._thread_id = None
            self._ready.set()

    def run(self):
        while not self._stop.wait(0.25):
            if self._thread is not None and not self._thread.is_alive():
                break

    def stop(self):
        super().stop()
        if self._thread_id and sys.platform == "win32":
            try:
                ctypes.windll.user32.PostThreadMessageW(
                    self._thread_id, self.WM_QUIT, 0, 0)
            except Exception:
                pass

    def close(self):
        self.stop()
        if self._thread is not None:
            self._thread.join(timeout=1.5)


class MacHotkeys(HotkeyBackend):
    """Register global hotkeys with Carbon RegisterEventHotKey."""

    _SIGNATURE = 0x5452494F  # 'TRIO'

    class _EventHotKeyID(ctypes.Structure):
        _fields_ = [("signature", ctypes.c_uint32), ("id", ctypes.c_uint32)]

    class _EventTypeSpec(ctypes.Structure):
        _fields_ = [("eventClass", ctypes.c_uint32), ("eventKind", ctypes.c_uint32)]

    def __init__(self, bindings, on_action, platform=None):
        super().__init__(bindings, on_action, platform)
        self._carbon = None
        self._target = None
        self._refs = []
        self._handler_ref = ctypes.c_void_p()
        self._handler = None
        self._actions = {}

    def start(self):
        if self._started:
            return
        self._carbon = None
        self._target = None
        self._refs.clear()
        self._actions.clear()
        self._handler_ref = ctypes.c_void_p()
        try:
            import ctypes.util
            carbon_path = ctypes.util.find_library("Carbon") or (
                "/System/Library/Frameworks/Carbon.framework/Carbon")
            try:
                carbon = ctypes.CDLL(carbon_path)
            except OSError as error:
                raise HotkeyError(
                    f"Couldn't load macOS hotkey support: {error}") from None
            self._carbon = carbon

            handler_type = ctypes.CFUNCTYPE(
                ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
            self._handler = handler_type(self._on_event)
            carbon.GetApplicationEventTarget.argtypes = []
            carbon.GetApplicationEventTarget.restype = ctypes.c_void_p
            carbon.GetEventDispatcherTarget.argtypes = []
            carbon.GetEventDispatcherTarget.restype = ctypes.c_void_p
            target = carbon.GetApplicationEventTarget()
            if not target:
                raise HotkeyError(
                    "Couldn't get the macOS application event target for global hotkeys.")
            self._target = target
            carbon.InstallEventHandler.argtypes = [
                ctypes.c_void_p, handler_type, ctypes.c_uint32,
                ctypes.POINTER(self._EventTypeSpec), ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_void_p),
            ]
            carbon.InstallEventHandler.restype = ctypes.c_int32
            # RegisterEventHotKey takes EventHotKeyID by value, not by pointer.
            carbon.RegisterEventHotKey.argtypes = [
                ctypes.c_uint32, ctypes.c_uint32, self._EventHotKeyID,
                ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p),
            ]
            carbon.RegisterEventHotKey.restype = ctypes.c_int32
            carbon.UnregisterEventHotKey.argtypes = [ctypes.c_void_p]
            carbon.UnregisterEventHotKey.restype = ctypes.c_int32
            carbon.RemoveEventHandler.argtypes = [ctypes.c_void_p]
            carbon.RemoveEventHandler.restype = ctypes.c_int32
            carbon.GetEventParameter.argtypes = [
                ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32,
                ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_void_p,
            ]
            carbon.GetEventParameter.restype = ctypes.c_int32
            carbon.ReceiveNextEvent.argtypes = [
                ctypes.c_uint32, ctypes.POINTER(self._EventTypeSpec),
                ctypes.c_double, ctypes.c_bool, ctypes.POINTER(ctypes.c_void_p),
            ]
            carbon.ReceiveNextEvent.restype = ctypes.c_int32
            carbon.SendEventToEventTarget.argtypes = [
                ctypes.c_void_p, ctypes.c_void_p]
            carbon.SendEventToEventTarget.restype = ctypes.c_int32
            carbon.ReleaseEvent.argtypes = [ctypes.c_void_p]
            carbon.ReleaseEvent.restype = ctypes.c_int32

            spec = self._EventTypeSpec(0x6B657962, 5)  # 'keyb', kEventHotKeyPressed
            status = carbon.InstallEventHandler(
                target, self._handler, 1, ctypes.byref(spec), None,
                ctypes.byref(self._handler_ref))
            if status != 0:
                raise HotkeyError(
                    f"Couldn't install the macOS hotkey handler (error {status}).")

            for index, action in enumerate(ACTIONS, start=1):
                binding = self.bindings[action]
                modifiers, key = parse_binding(binding)
                modifier_flags = 0
                for modifier in modifiers:
                    modifier_flags |= _MAC_MODIFIERS[modifier]
                keycode = _mac_key(key)
                hotkey_id = self._EventHotKeyID(self._SIGNATURE, index)
                reference = ctypes.c_void_p()
                status = carbon.RegisterEventHotKey(
                    keycode, modifier_flags, hotkey_id, target, 0,
                    ctypes.byref(reference))
                if status != 0:
                    reason = ("already in use by another application"
                              if status == -9878 else f"macOS error {status}")
                    raise HotkeyError(
                        f"Couldn't register {binding} for {ACTION_LABELS[action]} "
                        f"({reason}). Change [hotkeys] {binding_setting_key(action)} "
                        "in settings.toml and restart the shortcut service.")
                self._refs.append(reference)
                self._actions[index] = action
            self._started = True
        except HotkeyError:
            self._cleanup()
            raise
        except Exception as error:
            self._cleanup()
            raise HotkeyError(
                f"Couldn't start macOS global hotkeys: {error}") from error

    def _on_event(self, _call_ref, event, _user_data):
        try:
            hotkey_id = self._EventHotKeyID()
            status = self._carbon.GetEventParameter(
                event, 0x2D2D2D2D, 0x686B4944, None,
                ctypes.sizeof(hotkey_id), None,
                ctypes.cast(ctypes.byref(hotkey_id), ctypes.c_void_p))
            if status == 0:
                action = self._actions.get(hotkey_id.id)
                if action:
                    threading.Thread(
                        target=self.on_action, args=(action,), daemon=True).start()
        except Exception:
            pass
        return 0

    def _cleanup(self):
        if self._carbon is None:
            self._refs.clear()
            self._actions.clear()
            self._handler_ref = ctypes.c_void_p()
            self._target = None
            self._started = False
            return
        for reference in self._refs:
            try:
                self._carbon.UnregisterEventHotKey(reference)
            except Exception:
                pass
        self._refs.clear()
        if self._handler_ref:
            try:
                self._carbon.RemoveEventHandler(self._handler_ref)
            except Exception:
                pass
            self._handler_ref = ctypes.c_void_p()
        self._actions.clear()
        self._target = None
        self._started = False

    def run(self):
        carbon = self._carbon
        target = self._target
        if carbon is None or target is None:
            return
        dispatcher = carbon.GetEventDispatcherTarget()
        if not dispatcher:
            return
        event = ctypes.c_void_p()
        while not self._stop.is_set():
            event = ctypes.c_void_p()
            # Carbon Event Manager events are not dispatched by CFRunLoop.
            # Pull with ReceiveNextEvent and send to the event dispatcher;
            # the short timeout keeps stop responsive without a wake event.
            status = carbon.ReceiveNextEvent(
                0, None, 0.2, True, ctypes.byref(event))
            if status != 0 or not event.value:
                continue
            try:
                carbon.SendEventToEventTarget(event, dispatcher)
            finally:
                try:
                    carbon.ReleaseEvent(event)
                except Exception:
                    pass

    def close(self):
        self.stop()
        self._cleanup()


class _X11ErrorEvent(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int),
        ("display", ctypes.c_void_p),
        ("resourceid", ctypes.c_ulong),
        ("serial", ctypes.c_ulong),
        ("error_code", ctypes.c_ubyte),
        ("request_code", ctypes.c_ubyte),
        ("minor_code", ctypes.c_ubyte),
    ]


class _X11KeyEvent(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int),
        ("serial", ctypes.c_ulong),
        ("send_event", ctypes.c_int),
        ("display", ctypes.c_void_p),
        ("window", ctypes.c_ulong),
        ("root", ctypes.c_ulong),
        ("subwindow", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("x", ctypes.c_int),
        ("y", ctypes.c_int),
        ("x_root", ctypes.c_int),
        ("y_root", ctypes.c_int),
        ("state", ctypes.c_uint),
        ("keycode", ctypes.c_uint),
        ("same_screen", ctypes.c_int),
    ]


class _X11Event(ctypes.Union):
    _fields_ = [
        ("type", ctypes.c_int),
        ("xkey", _X11KeyEvent),
        ("pad", ctypes.c_long * 24),
    ]


class X11Hotkeys(HotkeyBackend):
    """Register global hotkeys on X11 with XGrabKey."""

    _XErrorEvent = _X11ErrorEvent
    _XKeyEvent = _X11KeyEvent
    _XEvent = _X11Event

    KEY_PRESS = 2
    KEY_PRESS_MASK = 1 << 0
    GRAB_MODE_ASYNC = 1
    BAD_ACCESS = 10

    def __init__(self, bindings, on_action, platform=None):
        super().__init__(bindings, on_action, platform)
        self._x11 = None
        self._display = None
        self._root = None
        self._grabs = []
        self._map = {}
        self._error = None
        self._handler = None
        self._old_handler = None
        self._error_handler_installed = False

    def start(self):
        if self._started:
            return
        try:
            import ctypes.util
            library = ctypes.util.find_library("X11")
            candidates = [library] if library else []
            candidates += ["libX11.so.6", "libX11.so"]
            x11 = None
            last_error = None
            for candidate in candidates:
                if not candidate:
                    continue
                try:
                    x11 = ctypes.CDLL(candidate)
                    break
                except OSError as error:
                    last_error = error
            if x11 is None:
                raise OSError(last_error or "libX11 not found")
        except OSError as error:
            raise HotkeyError(
                "Couldn't load the X11 library for global hotkeys. Install your "
                "system's libX11 package, or use your desktop's shortcut settings "
                "to run `trio-translate --invoke`, `--selection` and `--screen`."
            ) from error

        x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x11.XOpenDisplay.restype = ctypes.c_void_p
        x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        x11.XDefaultRootWindow.restype = ctypes.c_ulong
        x11.XSelectInput.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_long]
        x11.XSelectInput.restype = ctypes.c_int
        x11.XStringToKeysym.argtypes = [ctypes.c_char_p]
        x11.XStringToKeysym.restype = ctypes.c_ulong
        x11.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        x11.XKeysymToKeycode.restype = ctypes.c_ubyte
        x11.XGrabKey.argtypes = [
            ctypes.c_void_p, ctypes.c_int, ctypes.c_uint, ctypes.c_ulong,
            ctypes.c_int, ctypes.c_int, ctypes.c_int,
        ]
        x11.XGrabKey.restype = ctypes.c_int
        x11.XUngrabKey.argtypes = [
            ctypes.c_void_p, ctypes.c_int, ctypes.c_uint, ctypes.c_ulong]
        x11.XUngrabKey.restype = ctypes.c_int
        x11.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
        x11.XSync.restype = ctypes.c_int
        x11.XFlush.argtypes = [ctypes.c_void_p]
        x11.XFlush.restype = ctypes.c_int
        x11.XPending.argtypes = [ctypes.c_void_p]
        x11.XPending.restype = ctypes.c_int
        x11.XNextEvent.argtypes = [ctypes.c_void_p, ctypes.POINTER(self._XEvent)]
        x11.XNextEvent.restype = ctypes.c_int
        x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        x11.XCloseDisplay.restype = ctypes.c_int
        x11.XSetErrorHandler.restype = ctypes.c_void_p

        display_name = os.getenv("DISPLAY")
        display = x11.XOpenDisplay(display_name.encode() if display_name else None)
        if not display:
            raise HotkeyError(
                "Could not open the X11 display for global hotkeys. Make sure "
                "DISPLAY is set, or use your desktop's shortcut settings on Wayland."
            )
        self._x11 = x11
        self._display = display

        try:
            error_type = ctypes.CFUNCTYPE(
                ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(self._XErrorEvent))
            self._handler = error_type(self._on_x_error)
            x11.XSetErrorHandler.argtypes = [ctypes.c_void_p]
            self._old_handler = x11.XSetErrorHandler(
                ctypes.cast(self._handler, ctypes.c_void_p))
            self._error_handler_installed = True

            root = x11.XDefaultRootWindow(display)
            self._root = root
            x11.XSelectInput(display, root, self.KEY_PRESS_MASK)
            x11.XSync(display, False)

            error_messages = []
            for action in ACTIONS:
                binding = self.bindings[action]
                modifiers, key = parse_binding(binding)
                keysym_name = _x11_keysym(key)
                keysym = x11.XStringToKeysym(keysym_name.encode())
                keycode = int(x11.XKeysymToKeycode(display, keysym)) if keysym else 0
                if not keycode:
                    error_messages.append(
                        f"{key} is not mapped in this X11 keyboard layout for {binding}")
                    continue
                base_mask = 0
                for modifier in modifiers:
                    base_mask |= _X11_MODIFIERS[modifier]
                # Record the grab before trying its lock variants so a partial
                # failure still ungrabs every variant that succeeded.
                self._grabs.append((keycode, base_mask))
                for extra in (0, *_X11_LOCK_MASKS,
                              _X11_LOCK_MASKS[0] | _X11_LOCK_MASKS[1]):
                    mask = base_mask | extra
                    self._error = None
                    x11.XGrabKey(display, keycode, mask, root, False,
                                 self.GRAB_MODE_ASYNC, self.GRAB_MODE_ASYNC)
                    x11.XSync(display, False)
                    if self._error:
                        break
                if self._error:
                    error_messages.append(
                        f"{binding} is already grabbed by another application "
                        f"(X11 error {self._error})")
                    continue
                self._map[(keycode, base_mask)] = action

            if error_messages:
                raise HotkeyError(
                    "Couldn't register X11 global hotkeys: " + "; ".join(error_messages) +
                    ". Change [hotkeys] invoke/selection/screenshot in settings.toml "
                    "(or your desktop's shortcut settings) and restart the service.")
            self._started = True
        except HotkeyError:
            self._release_grabs()
            self._close_display()
            raise
        except Exception as error:
            self._release_grabs()
            self._close_display()
            raise HotkeyError(
                f"Couldn't start X11 global hotkeys: {error}") from error

    def _on_x_error(self, _display, event):
        try:
            if event:
                self._error = int(event.contents.error_code)
            else:
                self._error = self.BAD_ACCESS
        except Exception:
            self._error = self.BAD_ACCESS
        return 0

    def run(self):
        if self._display is None:
            return
        x11 = self._x11
        event = self._XEvent()
        modifier_mask = 1 | (1 << 2) | (1 << 3) | (1 << 6)
        while not self._stop.is_set():
            processed = False
            while x11.XPending(self._display):
                x11.XNextEvent(self._display, ctypes.byref(event))
                processed = True
                if event.type != self.KEY_PRESS:
                    continue
                key = event.xkey
                state = int(key.state) & modifier_mask
                action = self._map.get((int(key.keycode), state))
                if action:
                    threading.Thread(
                        target=self.on_action, args=(action,), daemon=True).start()
            if not processed:
                time.sleep(0.02)

    def _release_grabs(self):
        if (self._x11 is not None and self._display is not None
                and self._root is not None):
            for keycode, base_mask in self._grabs:
                for extra in (0, *_X11_LOCK_MASKS,
                              _X11_LOCK_MASKS[0] | _X11_LOCK_MASKS[1]):
                    try:
                        self._x11.XUngrabKey(
                            self._display, keycode, base_mask | extra, self._root)
                    except Exception:
                        pass
            try:
                self._x11.XSync(self._display, False)
            except Exception:
                pass
        self._grabs.clear()
        self._map.clear()

    def _close_display(self):
        if self._x11 is not None:
            self._root = None
            if self._error_handler_installed:
                try:
                    self._x11.XSetErrorHandler(ctypes.c_void_p(self._old_handler))
                except Exception:
                    pass
                self._old_handler = None
                self._error_handler_installed = False
            if self._display is not None:
                try:
                    self._x11.XCloseDisplay(self._display)
                except Exception:
                    pass
        self._display = None

    def close(self):
        self.stop()
        self._release_grabs()
        self._close_display()
        self._started = False


def create_backend(bindings, on_action, platform=None):
    """Create the native backend for this platform/session or raise HotkeyError."""
    kind = normalize_platform(platform)
    if kind == "windows":
        return WindowsHotkeys(bindings, on_action, platform="win32")
    if kind == "macos":
        return MacHotkeys(bindings, on_action, platform="darwin")
    if kind == "linux":
        session = linux_session()
        if session["wayland"]:
            if session["niri"]:
                raise HotkeyError(
                    "Global shortcuts on niri Wayland are provided by niri's "
                    "config.kdl binds. Run install.py (or add binds for "
                    "`trio-translate --invoke`, `--selection` and `--screen`) "
                    "instead of starting the background hotkey service."
                )
            raise HotkeyError(
                "This Wayland desktop does not let a background application "
                "register global hotkeys. Generic xdg-desktop-portal "
                "GlobalShortcuts support is not universally available. Add "
                "custom shortcuts in your desktop's keyboard settings for "
                "`trio-translate --invoke`, `trio-translate --selection` and "
                "`trio-translate --screen`, or use the niri integration."
            )
        if not session["x11"]:
            raise HotkeyError(
                "No X11 display was found for global hotkeys. On Wayland use "
                "your desktop's shortcut settings or the niri integration; on "
                "X11 make sure DISPLAY is set."
            )
        return X11Hotkeys(bindings, on_action, platform="linux")
    raise HotkeyError(
        f"Global hotkeys are not supported on this platform ({sys.platform}).")
