#!/usr/bin/env python3
"""Platform dispatcher for Trio Translate.

Linux prefers the optional GTK 4 front end and falls back to Tk when GTK/GI
cannot be imported.  Windows and macOS use the Tk front end directly.
"""

from pathlib import Path
import os
import runpy
import sys

ROOT = Path(__file__).resolve().parent
GTK_SCRIPT = ROOT / "trio.py"
TK_SCRIPT = ROOT / "trio_tk.py"
MIN_PYTHON = (3, 11)

try:
    import runtime
except ImportError:  # Keep a minimal source checkout importable.
    runtime = None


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
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    if not python_supported():
        raise SystemExit(
            f"Trio Translate requires Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]} or newer; "
            f"this is {sys.version.split()[0]}."
        )
    # Activate the per-user runtime optional package directory before any
    # application module tries to import optional features.
    try:
        import optional_packages
        optional_packages.activate_dependency_path()
    except Exception:
        pass
    args = list(sys.argv[1:] if argv is None else argv)
    if "--version" in args:
        import build_info
        commit = getattr(build_info, "COMMIT", "")
        label = (f"{build_info.VERSION} ({commit[:7]})" if commit
                 else f"{build_info.VERSION} (source)")
        print(f"Trio Translate {label}")
        return 0
    frozen = runtime is not None and runtime.is_frozen()
    if frozen and ("--install" in args or "--uninstall" in args):
        import install
        return install.install_packaged(
            remove="--uninstall" in args, dry_run="--dry-run" in args)
    if not frozen and ("--install" in args or "--uninstall" in args):
        raise SystemExit(
            "Source checkouts use `python install.py` / `python install.py "
            "--uninstall` for launcher integration. Packaged builds handle "
            "`--install` and `--uninstall` themselves.")
    if not frozen and str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    if "--service" in args:
        import service
        return service.main(args)
    import actions
    import instance
    action = actions.action_from_args(args)
    request = action or "invoke"
    if instance.send_action(request):
        return 0
    if frozen:
        import trio_tk
        sys.argv = [str(TK_SCRIPT), *args]
        return trio_tk.main(args)
    frontend = select_frontend()
    sys.argv = [str(frontend), *args]
    runpy.run_path(str(frontend), run_name="__main__")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
