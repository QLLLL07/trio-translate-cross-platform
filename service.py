"""Background global-shortcut service for Trio Translate.

The service owns the configured global hotkeys and forwards each action to an
existing Trio window (or starts one through launch.py).  It is installed as a
per-user login/autostart item on platforms where global hotkeys can be
registered honestly (Windows, macOS and Linux/X11).  On niri Wayland the
compositor itself handles the bindings; on other Wayland desktops users assign
desktop shortcuts to the CLI actions.
"""

import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time

import actions
import hotkeys
import instance
import platforms
import runtime
import translator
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


def service_log_path():
    """Per-user log for background service startup and hotkey reload errors."""
    return platforms.user_dir("state") / "service.log"


def service_status_path():
    """Small JSON status file used by the UI to confirm hotkey reloads."""
    return platforms.user_dir("state") / "service-status.json"


def settings_stamp():
    """Return a cheap (mtime_ns, size) stamp for settings.toml changes."""
    try:
        stat = Path(translator.SETTINGS).stat()
    except OSError:
        return (0, 0)
    return (int(stat.st_mtime_ns), int(stat.st_size))


def _log(message):
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}"
    try:
        print(line, file=sys.stderr)
    except Exception:
        pass
    try:
        path = service_log_path()
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except OSError:
        pass


def _write_status(ok, message, bindings=None, stamp=None):
    data = {
        "ok": bool(ok),
        "message": str(message),
        "pid": os.getpid(),
        "time": time.time(),
    }
    if bindings is not None:
        data["bindings"] = dict(bindings)
    if stamp is not None:
        data["settings_stamp"] = [int(stamp[0]), int(stamp[1])]
    path = service_status_path()
    temp = path.with_name(
        f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        temp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(temp, path)
    except OSError:
        try:
            temp.unlink()
        except OSError:
            pass


def read_service_status():
    """Return the last service status mapping, or None if unavailable."""
    try:
        data = json.loads(service_status_path().read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        return None
    return data if isinstance(data, dict) else None


def _bindings_label(bindings):
    return ", ".join(
        f"{hotkeys.ACTION_LABELS[action]} = {bindings[action]}"
        for action in hotkeys.ACTIONS
    )


def _pid_alive(pid):
    if not isinstance(pid, int) or pid <= 0:
        return False
    if sys.platform == "win32":
        try:
            import ctypes
            import ctypes.wintypes as wintypes
            kernel32 = ctypes.windll.kernel32
            kernel32.OpenProcess.argtypes = [
                wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            kernel32.OpenProcess.restype = wintypes.HANDLE
            kernel32.GetExitCodeProcess.argtypes = [
                wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
            kernel32.GetExitCodeProcess.restype = wintypes.BOOL
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL
            handle = kernel32.OpenProcess(0x1000, False, pid)
            if not handle:
                return False
            try:
                code = wintypes.DWORD()
                if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                    return False
                return int(code.value) == 259  # STILL_ACTIVE
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def running_pid():
    """Return the live service PID from service.pid, or None."""
    try:
        raw = _pid_path().read_text(encoding="utf-8").strip()
        pid = int(raw)
    except (OSError, ValueError):
        return None
    return pid if _pid_alive(pid) else None


def launch_service():
    """Start the background service detached; SingleInstance prevents doubles."""
    command = runtime.launch_prefix() + ["--service"]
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
    return subprocess.Popen(command, **options)


def ensure_service_started(timeout=3.0, expected_stamp=None):
    """Ensure the service is running and has applied the saved hotkeys.

    Returns ``(ok, message)``. Safe to call from a background UI worker: it
    only starts a detached process when no live service is found and never
    terminates an existing one.
    """
    stamp = settings_stamp() if expected_stamp is None else expected_stamp
    expected = [int(stamp[0]), int(stamp[1])]
    launched = None
    if running_pid() is None:
        try:
            launched = launch_service()
        except OSError as error:
            message = f"Couldn't start the background shortcut service: {error}"
            _log("Trio shortcut service: " + message)
            return False, message
    deadline = time.time() + max(0.1, float(timeout))
    while True:
        status = read_service_status()
        live_pid = running_pid()
        launched_pid = getattr(launched, "pid", None)
        valid_pids = {pid for pid in (live_pid, launched_pid)
                      if isinstance(pid, int) and pid > 0}
        if (status is not None
                and status.get("pid") in valid_pids
                and status.get("settings_stamp") == expected):
            message = str(status.get("message") or "").strip()
            if status.get("ok"):
                return True, message or "Global shortcuts are active."
            return False, (
                message or "The background shortcut service couldn't apply "
                           "the global hotkeys.")
        if time.time() >= deadline:
            break
        time.sleep(0.1)
    message = (
        "The background shortcut service did not confirm the saved hotkeys. "
        f"Check {service_log_path()} and try saving again.")
    _log("Trio shortcut service: " + message)
    return False, message


def _watch_windows_settings(initial_stamp, stop_event, reload_event,
                            get_backend):
    """Debounced settings.toml change watcher used on Windows only."""
    seen = (int(initial_stamp[0]), int(initial_stamp[1]))
    while not stop_event.wait(0.25):
        current = settings_stamp()
        if current == seen:
            continue
        pending = current
        while not stop_event.wait(0.12):
            newer = settings_stamp()
            if newer == pending:
                break
            pending = newer
        if stop_event.is_set():
            return
        seen = settings_stamp()
        reload_event.set()
        backend = get_backend()
        if backend is not None:
            try:
                backend.stop()
            except Exception:
                pass


def run_service(platform=None):
    """Own the hotkey backend and block until stopped. Return a process code."""
    role = instance.SingleInstance("service")
    if not role.start(lambda _action: None):
        return 0  # Another background shortcut service is already running.

    backend_holder = {"backend": None}
    backend_lock = threading.Lock()

    def current_backend():
        with backend_lock:
            return backend_holder["backend"]

    def set_backend(value):
        with backend_lock:
            backend_holder["backend"] = value

    stop = threading.Event()
    reload_event = threading.Event()
    watcher = None
    try:
        _write_pid()
        kind = hotkeys.normalize_platform(platform)
        stamp = settings_stamp()
        try:
            bindings = configured_bindings(platform=platform)
            backend = hotkeys.create_backend(
                bindings, on_action, platform=platform)
            set_backend(backend)
            backend.start()
        except ServiceError as error:
            message = str(error)
            _log(f"Trio shortcut service: {message}")
            _write_status(False, message, stamp=stamp)
            return 1
        except hotkeys.HotkeyError as error:
            message = str(error)
            _log(f"Trio shortcut service: {message}")
            _write_status(False, message, stamp=stamp)
            return 1
        except Exception as error:
            message = f"Trio shortcut service couldn't start global hotkeys: {error}"
            _log(message)
            _write_status(False, message, stamp=stamp)
            return 1
        message = "Global shortcuts active: " + _bindings_label(bindings)
        _log("Trio shortcut service: " + message)
        _write_status(True, message, bindings=bindings, stamp=stamp)

        if kind == "windows":
            watcher = threading.Thread(
                target=_watch_windows_settings,
                args=(stamp, stop, reload_event, current_backend),
                name="trio-service-settings",
                daemon=True,
            )
            watcher.start()

        def request_stop(_signum=None, _frame=None):
            stop.set()
            active = current_backend()
            if active is not None:
                try:
                    active.stop()
                except Exception:
                    pass

        for name in ("SIGINT", "SIGTERM"):
            signum = getattr(signal, name, None)
            if signum is not None:
                try:
                    signal.signal(signum, request_stop)
                except (OSError, ValueError):
                    pass
        if kind != "windows":
            backend.run()
            return 0

        last_good = bindings
        while not stop.is_set():
            if not reload_event.is_set():
                active = current_backend()
                if active is not None:
                    active.run()
                if stop.is_set():
                    break
                if not reload_event.is_set():
                    message = "The global shortcut backend stopped unexpectedly."
                    _log("Trio shortcut service: " + message)
                    _write_status(False, message, stamp=settings_stamp())
                    return 1
            reload_event.clear()
            old = current_backend()
            set_backend(None)
            if old is not None:
                try:
                    old.close()
                except Exception:
                    pass
            new_stamp = settings_stamp()
            try:
                new_bindings = configured_bindings(platform=platform)
                new_backend = hotkeys.create_backend(
                    new_bindings, on_action, platform=platform)
                new_backend.start()
            except Exception as error:
                if isinstance(error, (ServiceError, hotkeys.HotkeyError)):
                    detail = str(error)
                else:
                    detail = f"Couldn't reload global hotkeys: {error}"
                _log("Trio shortcut service: " + detail)
                restored = None
                try:
                    restored = hotkeys.create_backend(
                        last_good, on_action, platform=platform)
                    restored.start()
                except Exception as restore_error:
                    _log("Trio shortcut service: couldn't restore previous "
                         f"shortcuts: {restore_error}")
                if restored is not None:
                    set_backend(restored)
                    message = (
                        f"Couldn't apply the saved hotkeys: {detail} "
                        "The previous shortcuts were restored.")
                else:
                    message = (
                        f"Couldn't apply the saved hotkeys: {detail} "
                        "No global shortcuts are active; save settings again "
                        "to retry.")
                _write_status(False, message, stamp=new_stamp)
                if restored is None:
                    while not stop.is_set() and not reload_event.is_set():
                        time.sleep(0.2)
            else:
                set_backend(new_backend)
                last_good = new_bindings
                message = "Global shortcuts updated: " + _bindings_label(
                    new_bindings)
                _log("Trio shortcut service: " + message)
                _write_status(
                    True, message, bindings=new_bindings, stamp=new_stamp)
        return 0
    except KeyboardInterrupt:
        return 0
    except Exception as error:
        message = f"Trio shortcut service failed: {error}"
        _log(message)
        _write_status(False, message, stamp=settings_stamp())
        return 1
    finally:
        stop.set()
        reload_event.set()
        _clear_pid()
        active = current_backend()
        if active is not None:
            try:
                active.close()
            except Exception:
                pass
            set_backend(None)
        if watcher is not None and watcher is not threading.current_thread():
            watcher.join(timeout=1.0)
        role.close()


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if "--service" not in args:
        print("Usage: launch.py --service", file=sys.stderr)
        return 2
    return run_service()
