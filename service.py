"""Background global-shortcut service for Trio Translate.

The service owns the configured global hotkeys and forwards each action to an
existing Trio window (or starts one through launch.py).  It is installed as a
per-user login/autostart item on platforms where global hotkeys can be
registered honestly (Windows, macOS and Linux/X11).  On niri Wayland the
compositor itself handles the bindings; on other Wayland desktops users assign
desktop shortcuts to the CLI actions.
"""

import signal
import os
import sys
import threading

import actions
import hotkeys
import instance
import platforms
from translator import TranslationError, resolved_hotkeys, settings


class ServiceError(Exception):
    """A user-facing background service failure."""


def _pid_path():
    return platforms.service_pid_path()


def _write_pid():
    try:
        path = _pid_path()
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        path.write_text(str(os.getpid()), encoding="utf-8")
    except OSError:
        pass


def _clear_pid():
    try:
        path = _pid_path()
        if path.read_text(encoding="utf-8").strip() == str(os.getpid()):
            path.unlink()
    except OSError:
        pass


def on_action(action):
    """Forward a hotkey action without blocking the hotkey event loop."""
    def worker():
        try:
            actions.forward_or_launch(action)
        except actions.ActionError as error:
            print(f"Trio shortcut action failed: {error}", file=sys.stderr)
        except Exception as error:
            print(f"Trio shortcut action failed: {error}", file=sys.stderr)

    thread = threading.Thread(
        target=worker, name=f"trio-action-{action}", daemon=True)
    thread.start()


def configured_bindings(config=None, platform=None):
    try:
        config = config or settings()
    except TranslationError as error:
        raise ServiceError(str(error)) from None
    bindings = resolved_hotkeys(config, platform=platform)
    try:
        return hotkeys.validate_bindings(bindings, platform=platform)
    except hotkeys.HotkeyError as error:
        raise ServiceError(str(error)) from None


def run_service(platform=None):
    """Own the hotkey backend and block until stopped. Return a process code."""
    role = instance.SingleInstance("service")
    if not role.start(lambda _action: None):
        return 0  # Another background shortcut service is already running.

    backend = None
    try:
        _write_pid()
        try:
            bindings = configured_bindings(platform=platform)
        except ServiceError as error:
            print(f"Trio shortcut service: {error}", file=sys.stderr)
            return 1
        try:
            backend = hotkeys.create_backend(
                bindings, on_action, platform=platform)
            backend.start()
        except hotkeys.HotkeyError as error:
            print(f"Trio shortcut service: {error}", file=sys.stderr)
            return 1
        except Exception as error:
            print(
                f"Trio shortcut service couldn't start global hotkeys: {error}",
                file=sys.stderr)
            return 1

        stop = threading.Event()

        def request_stop(_signum=None, _frame=None):
            stop.set()
            if backend is not None:
                backend.stop()

        for name in ("SIGINT", "SIGTERM"):
            signum = getattr(signal, name, None)
            if signum is not None:
                try:
                    signal.signal(signum, request_stop)
                except (OSError, ValueError):
                    pass
        backend.run()
        return 0
    except KeyboardInterrupt:
        return 0
    finally:
        _clear_pid()
        if backend is not None:
            try:
                backend.close()
            except Exception:
                pass
        role.close()


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if "--service" not in args:
        print("Usage: launch.py --service", file=sys.stderr)
        return 2
    return run_service()
