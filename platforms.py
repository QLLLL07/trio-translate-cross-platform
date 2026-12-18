"""Small platform helpers shared by the launcher, settings and installer.

Linux keeps the existing XDG paths.  Windows uses APPDATA for configuration
and data and LOCALAPPDATA for cache and state.  macOS uses Application Support
for configuration/data/state and Caches for cache files.  These helpers only
choose per-user locations; they never modify a desktop configuration.
"""

from pathlib import Path
import os
import sys


APP_NAME = "trio-translate"
PYTHON_MIN = (3, 11)
KINDS = ("config", "cache", "data", "state")


def is_linux():
    return sys.platform.startswith("linux")


def is_macos():
    return sys.platform == "darwin"


def is_windows():
    return sys.platform == "win32"


def _env_path(name, default):
    value = os.getenv(name)
    return Path(value).expanduser() if value else default


def user_dir(kind="config"):
    """Return Trio's per-user directory for config, cache, data or state."""
    if kind not in KINDS:
        raise ValueError(f"Unknown Trio directory kind: {kind}")
    home = Path.home()
    if is_windows():
        if kind in ("cache", "state"):
            root = _env_path("LOCALAPPDATA", home / "AppData/Local")
        else:
            root = _env_path("APPDATA", home / "AppData/Roaming")
    elif is_macos():
        if kind == "cache":
            root = home / "Library/Caches"
        else:
            root = home / "Library/Application Support"
    else:
        if kind == "cache":
            root = _env_path("XDG_CACHE_HOME", home / ".cache")
        elif kind == "data":
            root = _env_path("XDG_DATA_HOME", home / ".local/share")
        elif kind == "state":
            root = _env_path("XDG_STATE_HOME", home / ".local/state")
        else:
            root = _env_path("XDG_CONFIG_HOME", home / ".config")
    return root / APP_NAME


def settings_path():
    return user_dir("config") / "settings.toml"


def cooldown_path():
    return user_dir("cache") / "google-limited"


def tools_dir():
    """Per-user directory for optional local media/capture tools.

    Keeping these files out of the project checkout keeps the source tree
    clean and works when Trio is launched from a read-only installation.
    """
    return user_dir("data") / "tools"


def service_pid_path():
    """Per-user file recording the background shortcut service process."""
    return user_dir("state") / "service.pid"


def updates_dir():
    """Per-user state directory for update helper scripts and status files."""
    return user_dir("state") / "updates"


def python_supported(version=None):
    """True when the running interpreter is Python 3.11 or newer."""
    version = version or sys.version_info
    return tuple(version[:2]) >= PYTHON_MIN
