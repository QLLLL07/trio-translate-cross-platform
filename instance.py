"""Single-instance coordination and action forwarding for Trio Translate.

A running GUI process listens on a user-private local socket.  Later launches
and the background shortcut service send a single action (invoke, selection or
screenshot) to the existing window instead of opening a second window.  On Unix
the channel is a 0600 Unix-domain socket in the per-user state directory.  On
Windows a loopback TCP socket is guarded by a per-user session mutex so the
channel is only created by the first instance.
"""

import errno
import os
import socket
import sys
import threading

import platforms


ACTIONS = ("invoke", "selection", "screenshot")
PROTOCOL = "TRIO1"
MAX_MESSAGE = 128


class InstanceError(Exception):
    """A user-facing single-instance coordination error."""


def _state_dir():
    return platforms.user_dir("state")


def _unix_socket_path(name="app"):
    safe = "".join(char if char.isalnum() or char in "-_" else "_" for char in name)
    return _state_dir() / f"{safe}.sock"


def _windows_port_path(name="app"):
    safe = "".join(char if char.isalnum() or char in "-_" else "_" for char in name)
    return _state_dir() / f"{safe}.port"


def _windows_mutex_name(name="app"):
    safe = "".join(char if char.isalnum() or char in "-_" else "_" for char in name)
    return f"Local\\TrioTranslate-{safe}"


def _encode(action):
    if action not in ACTIONS:
        raise InstanceError(f"Unknown Trio action: {action}")
    return f"{PROTOCOL} {action}\n".encode("ascii")


def _decode(data):
    try:
        line = data.decode("ascii", errors="strict").strip()
    except UnicodeError:
        return None
    parts = line.split()
    if len(parts) != 2 or parts[0] != PROTOCOL:
        return None
    return parts[1] if parts[1] in ACTIONS else None


def _connect_unix(path, timeout):
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect(str(path))
    except OSError:
        sock.close()
        raise
    return sock


def _connect_windows(path, timeout):
    try:
        raw = path.read_text(encoding="utf-8").strip()
        port = int(raw)
    except (OSError, ValueError):
        raise OSError("No Trio instance is listening") from None
    if not 0 < port < 65536:
        raise OSError("Invalid Trio instance port")
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect(("127.0.0.1", port))
    except OSError:
        sock.close()
        raise
    return sock


def send_action(action, name="app", timeout=0.75):
    """Send an action to the running GUI. Return True when it was delivered."""
    payload = _encode(action)
    try:
        if sys.platform == "win32":
            sock = _connect_windows(_windows_port_path(name), timeout)
        else:
            sock = _connect_unix(_unix_socket_path(name), timeout)
    except OSError:
        return False
    try:
        sock.sendall(payload)
        return True
    except OSError:
        return False
    finally:
        try:
            sock.close()
        except OSError:
            pass


class SingleInstance:
    """Own the per-user action channel for one process role (app/service)."""

    def __init__(self, name="app"):
        self.name = name
        self._sock = None
        self._path = None
        self._thread = None
        self._closed = threading.Event()
        self._on_action = None
        self._mutex = None
        self._port_file = None

    def start(self, on_action):
        """Start listening. Return False if another instance already owns it."""
        if self._sock is not None:
            return True
        self._on_action = on_action
        if sys.platform == "win32":
            return self._start_windows()
        return self._start_unix()

    def _start_unix(self):
        path = _unix_socket_path(self.name)
        try:
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        except OSError:
            pass
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.bind(str(path))
        except OSError as error:
            sock.close()
            if error.errno == errno.EADDRINUSE:
                # A just-starting owner may have bound the socket but not called
                # listen() yet.  Give it a moment before treating it as stale.
                for _ in range(4):
                    try:
                        probe = _connect_unix(path, 0.15)
                    except OSError:
                        threading.Event().wait(0.05)
                    else:
                        probe.close()
                        return False
                try:
                    path.unlink()
                except OSError:
                    return False
                sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                try:
                    sock.bind(str(path))
                except OSError:
                    sock.close()
                    return False
            else:
                return False
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        try:
            sock.listen(8)
            sock.settimeout(0.4)
        except OSError:
            sock.close()
            try:
                path.unlink()
            except OSError:
                pass
            return False
        self._sock = sock
        self._path = path
        self._closed.clear()
        self._thread = threading.Thread(
            target=self._serve_unix, name=f"trio-instance-{self.name}", daemon=True)
        self._thread.start()
        return True

    def _serve_unix(self):
        server = self._sock
        while not self._closed.is_set():
            try:
                connection, _address = server.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            self._handle_connection(connection)
        try:
            server.close()
        except OSError:
            pass

    def _handle_connection(self, connection):
        try:
            connection.settimeout(0.5)
            data = connection.recv(MAX_MESSAGE)
            action = _decode(data)
            if action and self._on_action is not None:
                try:
                    self._on_action(action)
                except Exception:
                    pass
        except OSError:
            pass
        finally:
            try:
                connection.close()
            except OSError:
                pass

    def _start_windows(self):
        import ctypes
        import ctypes.wintypes as wintypes
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateMutexW.argtypes = [
            ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        kernel32.GetLastError.restype = wintypes.DWORD
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        kernel32.SetLastError(0)
        handle = kernel32.CreateMutexW(None, False, _windows_mutex_name(self.name))
        if not handle:
            return False
        if int(kernel32.GetLastError()) == 183:  # ERROR_ALREADY_EXISTS
            kernel32.CloseHandle(handle)
            return False
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.bind(("127.0.0.1", 0))
            sock.listen(8)
            sock.settimeout(0.4)
        except OSError:
            sock.close()
            kernel32.CloseHandle(handle)
            return False
        port_file = _windows_port_path(self.name)
        try:
            port_file.parent.mkdir(parents=True, exist_ok=True)
            port_file.write_text(str(sock.getsockname()[1]), encoding="utf-8")
        except OSError:
            sock.close()
            kernel32.CloseHandle(handle)
            return False
        self._mutex = handle
        self._port_file = port_file
        self._sock = sock
        self._closed.clear()
        self._thread = threading.Thread(
            target=self._serve_windows, name=f"trio-instance-{self.name}",
            daemon=True)
        self._thread.start()
        return True

    def _serve_windows(self):
        server = self._sock
        while not self._closed.is_set():
            try:
                connection, _address = server.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            self._handle_connection(connection)
        try:
            server.close()
        except OSError:
            pass

    def close(self):
        self._closed.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None
        if self._path is not None:
            try:
                self._path.unlink()
            except OSError:
                pass
            self._path = None
        if self._port_file is not None:
            try:
                self._port_file.unlink()
            except OSError:
                pass
            self._port_file = None
        if self._mutex is not None:
            try:
                import ctypes
                ctypes.windll.kernel32.CloseHandle(self._mutex)
            except Exception:
                pass
            self._mutex = None
