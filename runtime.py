"""Helpers that describe the running Trio application.

Source checkouts and PyInstaller packages have different paths and process
entry points.  Keeping those checks here avoids scattering ``sys.frozen``
logic through the UI and installer modules.
"""

from pathlib import Path
import sys


def is_frozen():
    """True when running from a PyInstaller-built package."""
    return bool(getattr(sys, "frozen", False))


def resource_dir():
    """Directory containing bundled data files such as ``trio.svg``."""
    if is_frozen():
        base = getattr(sys, "_MEIPASS", None)
        if base:
            return Path(base)
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def executable():
    """Absolute path to the packaged executable, or None in a source checkout."""
    if not is_frozen():
        return None
    return Path(sys.executable).resolve()


def app_root():
    """Directory that an in-app update replaces.

    On Linux and Windows this is the one-directory PyInstaller folder.  On
    macOS it is the enclosing ``.app`` bundle, not ``Contents/MacOS``.
    """
    exe = executable()
    if exe is None:
        return Path(__file__).resolve().parent
    parent = exe.parent
    if (sys.platform == "darwin" and parent.name == "MacOS"
            and parent.parent.name == "Contents"):
        return parent.parent.parent
    return parent


def launch_prefix():
    """Command prefix that starts another Trio process in this runtime."""
    exe = executable()
    if exe is not None:
        return [str(exe)]
    return [sys.executable, str(Path(__file__).resolve().parent / "launch.py")]
