#!/usr/bin/env python3
"""Platform dispatcher for Trio Translate.

Linux defaults to the existing GTK 4 front end and only falls back to Tk when
GTK/GI cannot be imported.  Windows and macOS use the Tk front end directly.
"""

from pathlib import Path
import runpy
import sys

ROOT = Path(__file__).resolve().parent
GTK_SCRIPT = ROOT / "trio.py"
TK_SCRIPT = ROOT / "trio_tk.py"
MIN_PYTHON = (3, 11)


def python_supported(version=None):
    version = version or sys.version_info
    return tuple(version[:2]) >= MIN_PYTHON


def gtk_available():
    """Return True only when GTK 4 and PyGObject can actually be imported."""
    try:
        import gi
        gi.require_version("Gtk", "4.0")
        from gi.repository import Gdk, Gtk  # noqa: F401
        return True
    except Exception:
        return False


def tk_available():
    try:
        import tkinter  # noqa: F401
        return True
    except Exception:
        return False


def select_frontend(platform=None, gtk_ok=None, tk_ok=None):
    """Choose the front-end script and return its Path, or raise SystemExit."""
    platform = platform or sys.platform
    if platform in ("win32", "darwin"):
        if tk_ok is None:
            tk_ok = tk_available()
        if tk_ok:
            return TK_SCRIPT
        raise SystemExit(
            "Trio's Tk front end is unavailable. Install Tk support for Python "
            "(on macOS use the python.org installer or `brew install python-tk`)."
        )

    if gtk_ok is None:
        gtk_ok = gtk_available()
    if gtk_ok:
        return GTK_SCRIPT
    if tk_ok is None:
        tk_ok = tk_available()
    if tk_ok:
        print("GTK 4 / PyGObject is unavailable; using the Tk front end.", file=sys.stderr)
        return TK_SCRIPT
    raise SystemExit(
        "Trio could not load a GUI toolkit. On Linux install GTK 4 / PyGObject "
        "(for example python3-gi and gir1.2-gtk-4.0) or Tk (python3-tk), then retry."
    )


def main(argv=None):
    if not python_supported():
        raise SystemExit(
            f"Trio Translate requires Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]} or newer; "
            f"this is {sys.version.split()[0]}."
        )
    args = list(sys.argv[1:] if argv is None else argv)
    frontend = select_frontend()
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    sys.argv = [str(frontend), *args]
    runpy.run_path(str(frontend), run_name="__main__")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
