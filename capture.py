"""Select an area on the current desktop and recognize the returned PNG locally.

Screenshot acquisition and OCR are deliberately separate: `grab_region` can run
on the Tk main thread (important on Windows), while `recognize` may run in a
worker thread.
"""

from functools import lru_cache
import io
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from threading import Lock, current_thread, main_thread

from platforms import tools_dir

TOOLS = tools_dir()
_OCR_LOCK = Lock()
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


class CaptureError(Exception):
    """A message that can be displayed without revealing captured content."""


def executable(name):
    system = shutil.which(name)
    if system:
        return system
    local = TOOLS / name
    if local.is_file():
        return str(local)
    raise CaptureError(f"Missing {name}. Run install.py to set up screen capture.")


def _tool(name):
    try:
        return executable(name)
    except CaptureError:
        return None


def _decode(data):
    if not data:
        return ""
    if isinstance(data, bytes):
        return data.decode("utf-8", errors="replace")
    return str(data)


def _linux_session():
    """Describe the current Linux session without requiring a display server."""
    session_type = (os.getenv("XDG_SESSION_TYPE") or "").lower()
    desktop = " ".join(filter(None, (
        os.getenv("XDG_CURRENT_DESKTOP"),
        os.getenv("XDG_SESSION_DESKTOP"),
        os.getenv("DESKTOP_SESSION"),
    ))).lower()
    niri = bool(os.getenv("NIRI_SOCKET")) or "niri" in desktop
    wayland = niri or session_type == "wayland" or bool(os.getenv("WAYLAND_DISPLAY"))
    x11 = (session_type == "x11" or bool(os.getenv("DISPLAY"))) and not wayland
    gnome_kde = any(name in desktop for name in ("gnome", "kde", "plasma", "unity"))
    return {
        "wayland": wayland,
        "x11": x11,
        "niri": niri,
        "gnome_kde": gnome_kde,
        "desktop": desktop,
    }


def _prefer_slurp_grim(session):
    """slurp+grim are reliable on niri/wlroots, not blindly on X11 or GNOME/KDE."""
    if session["niri"]:
        return True
    if session["gnome_kde"] or session["x11"]:
        return False
    if session["wayland"]:
        return True
    # Unknown/headless session: treat it as a first candidate that may fail,
    # then continue with the desktop fallback chain.
    return True


def _slurp_grim():
    """Return (status, data, error) with status ok/cancelled/failed."""
    picker_cmd = _tool("slurp")
    grim_cmd = _tool("grim")
    if not picker_cmd or not grim_cmd:
        return "failed", None, "slurp and grim are not installed"
    try:
        picker = subprocess.run(
            [picker_cmd, "-b", "#10242966", "-c", "#38e8ca", "-w", "2"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            stdin=subprocess.DEVNULL, timeout=120,
        )
    except subprocess.TimeoutExpired:
        return "failed", None, "the region picker timed out"
    except (OSError, subprocess.SubprocessError):
        return "failed", None, "couldn’t open the region picker"

    area = (picker.stdout or "").strip()
    stderr = (picker.stderr or "").strip().lower()
    if picker.returncode:
        if "selection cancelled" in stderr or (not stderr and not area):
            return "cancelled", None, None
        return "failed", None, "couldn’t open the region picker"
    match = re.fullmatch(r"-?\d+,-?\d+ (\d+)x(\d+)", area)
    if not match:
        return "failed", None, "couldn’t open the region picker"
    if min(map(int, match.groups())) < 3:
        return "cancelled", None, None

    try:
        # Pass only the chosen geometry to grim. '-' writes to stdout.
        shot = subprocess.run(
            [grim_cmd, "-g", area, "-t", "png", "-l", "1", "-"],
            capture_output=True, stdin=subprocess.DEVNULL, timeout=8,
        )
    except subprocess.TimeoutExpired:
        return "failed", None, "grim timed out"
    except (OSError, subprocess.SubprocessError):
        return "failed", None, "couldn’t run grim"
    if shot.returncode:
        detail = _decode(shot.stderr).strip().lower()
        return "failed", None, detail or "grim failed"
    if not shot.stdout.startswith(PNG_SIGNATURE):
        return "failed", None, "no screenshot received"
    return "ok", shot.stdout, None


def _desktop_candidates():
    """Return (name, option_builder) pairs for common desktop screenshot tools."""
    return (
        ("gnome-screenshot", lambda path: ["-a", "-f", path]),
        ("maim", lambda path: ["-s", path]),
        ("xfce4-screenshooter", lambda path: ["-r", "-s", path]),
        ("spectacle", lambda path: ["-r", "-b", "-n", "-o", path]),
    )


def _desktop_tool(name):
    """Run one desktop screenshot tool; return (status, data, error)."""
    command = _tool(name)
    if not command:
        return "missing", None, None
    path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as output:
            path = output.name
        # Find the builder for this candidate.
        options = next(build for candidate, build in _desktop_candidates()
                       if candidate == name)
        try:
            result = subprocess.run(
                [command, *options(path)],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, timeout=120,
            )
        except subprocess.TimeoutExpired:
            return "failed", None, f"{name} timed out"
        except FileNotFoundError:
            return "failed", None, f"{name} is unavailable"
        except (OSError, subprocess.SubprocessError):
            return "failed", None, f"couldn’t run {name}"

        output_path = Path(path)
        has_file = output_path.is_file() and output_path.stat().st_size > 0
        detail = (_decode(result.stderr) + " " + _decode(result.stdout)).strip().lower()
        if result.returncode:
            if "cancel" in detail or "abort" in detail:
                return "cancelled", None, None
            # maim exits 1 without output when its region picker is cancelled.
            if name == "maim" and result.returncode == 1 and not detail and not has_file:
                return "cancelled", None, None
            snippet = detail.splitlines()[0] if detail else f"exit {result.returncode}"
            return "failed", None, f"{name}: {snippet}"
        if not has_file:
            # A successful exit without a file means the picker was dismissed.
            return "cancelled", None, None
        data = output_path.read_bytes()
        if not data.startswith(PNG_SIGNATURE):
            return "failed", None, f"{name} did not return a PNG image"
        return "ok", data, None
    finally:
        if path:
            try:
                Path(path).unlink(missing_ok=True)
            except OSError:
                pass


def _grab_linux():
    """Select a region using the best available tool for this session."""
    session = _linux_session()
    errors = []
    if _prefer_slurp_grim(session) and _tool("slurp") and _tool("grim"):
        status, data, error = _slurp_grim()
        if status == "ok":
            return data
        if status == "cancelled":
            return None
        if error:
            errors.append(error)

    for name, _options in _desktop_candidates():
        status, data, error = _desktop_tool(name)
        if status == "ok":
            return data
        if status == "cancelled":
            return None
        if status == "failed" and error:
            errors.append(error)

    if errors:
        raise CaptureError("Couldn’t capture the region. " + "; ".join(errors[:3]))
    if session["niri"]:
        raise CaptureError("Install slurp and grim, or a desktop screenshot tool, "
                           "to capture regions on niri.")
    raise CaptureError("Install slurp and grim on Wayland, or a desktop screenshot tool "
                       "(gnome-screenshot, maim, xfce4-screenshooter, spectacle), "
                       "to capture regions.")


def _grab_macos():
    """Use the built-in interactive screencapture picker on macOS."""
    path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as output:
            path = output.name
        try:
            result = subprocess.run(
                ["screencapture", "-i", "-x", "-t", "png", path],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                timeout=120,
            )
        except FileNotFoundError:
            raise CaptureError("macOS screencapture is unavailable on this system.") from None
        except subprocess.TimeoutExpired:
            raise CaptureError("The screenshot picker timed out. Try again.") from None
        except (OSError, subprocess.SubprocessError):
            raise CaptureError("Couldn’t capture the region. Check Screen Recording "
                               "permission in System Settings > Privacy & Security.") from None
        output_path = Path(path)
        has_file = output_path.is_file() and output_path.stat().st_size > 0
        detail = (_decode(result.stderr) + " " + _decode(result.stdout)).strip().lower()
        if result.returncode:
            if "cancel" in detail or (not detail and not has_file):
                return None
            snippet = detail.splitlines()[0] if detail else f"exit {result.returncode}"
            raise CaptureError("Couldn’t capture the region. Check Screen Recording "
                               f"permission in System Settings > Privacy & Security ({snippet}).")
        if not has_file:
            return None
        data = output_path.read_bytes()
        if not data.startswith(PNG_SIGNATURE):
            raise CaptureError("No screenshot received. Try selecting the text again.")
        return data
    finally:
        if path:
            try:
                Path(path).unlink(missing_ok=True)
            except OSError:
                pass


def enable_windows_dpi_awareness():
    """Make Tk coordinates match physical screen pixels on HiDPI Windows."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass
    except Exception:
        pass


def _windows_virtual_screen():
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        user32 = ctypes.windll.user32
        return (int(user32.GetSystemMetrics(76)), int(user32.GetSystemMetrics(77)),
                int(user32.GetSystemMetrics(78)), int(user32.GetSystemMetrics(79)))
    except Exception:
        return None


def _place_windows_overlay(overlay, vx, vy, vw, vh):
    """Cover the entire virtual desktop, including monitors left/above primary."""
    overlay.geometry(f"{vw}x{vh}+0+0")
    if sys.platform != "win32":
        return
    try:
        import ctypes
        overlay.update_idletasks()
        user32 = ctypes.windll.user32
        hwnd = user32.GetParent(overlay.winfo_id()) or overlay.winfo_id()
        SWP_SHOWWINDOW = 0x0040
        user32.SetWindowPos(hwnd, -1, vx, vy, vw, vh, SWP_SHOWWINDOW)
    except Exception:
        pass


def _windows_grab_image(ImageGrab):
    try:
        return ImageGrab.grab(all_screens=True)
    except TypeError:
        return ImageGrab.grab()


def _grab_windows(root=None):
    """Show a Tk overlay and crop a Pillow screen grab on Windows.

    Call this from the Tk main thread (pass the existing root when available).
    OCR runs separately in a worker thread after PNG bytes are returned.
    """
    if sys.platform == "win32" and current_thread() is not main_thread():
        raise CaptureError("Screen capture on Windows must run on the Tk main thread.")
    try:
        import tkinter as tk
    except ImportError:
        raise CaptureError("Tk is required for screen capture on Windows.") from None
    try:
        from PIL import ImageGrab
    except ImportError:
        raise CaptureError("Install Pillow to capture a screen region on Windows "
                           "(pip install Pillow).") from None

    enable_windows_dpi_awareness()
    owned = root is None
    overlay = None
    try:
        if owned:
            try:
                root = tk.Tk()
                root.withdraw()
            except tk.TclError as error:
                raise CaptureError(f"Couldn’t open the screen capture window: {error}") from None
        try:
            image = _windows_grab_image(ImageGrab)
        except Exception as error:
            raise CaptureError(f"Couldn’t grab the screen: {error}") from None

        screen = _windows_virtual_screen()
        if screen and screen[2] > 0 and screen[3] > 0:
            vx, vy, vw, vh = screen
        else:
            vx, vy = 0, 0
            vw, vh = root.winfo_screenwidth(), root.winfo_screenheight()
        overlay = tk.Toplevel(root)
        overlay.overrideredirect(True)
        overlay.attributes("-topmost", True)
        overlay.attributes("-alpha", 0.25)
        overlay.configure(background="black")
        canvas = tk.Canvas(overlay, cursor="cross", highlightthickness=0,
                           background="black")
        canvas.pack(fill="both", expand=True)
        state = {"start": None, "rect": None, "cancelled": False}

        def press(event):
            state["start"] = (event.x, event.y)
            state["rect"] = canvas.create_rectangle(event.x, event.y, event.x, event.y,
                                                     outline="#38e8ca", width=2)

        def move(event):
            if state["start"] and state["rect"]:
                x, y = state["start"]
                canvas.coords(state["rect"], x, y, event.x, event.y)

        def release(event):
            if state["start"]:
                x, y = state["start"]
                state["start"] = None
                state["rect"] = (min(x, event.x), min(y, event.y),
                                 max(x, event.x), max(y, event.y))
                overlay.destroy()

        def cancel(_event=None):
            state["cancelled"] = True
            if overlay is not None and overlay.winfo_exists():
                overlay.destroy()

        canvas.bind("<ButtonPress-1>", press)
        canvas.bind("<B1-Motion>", move)
        canvas.bind("<ButtonRelease-1>", release)
        canvas.bind("<ButtonPress-3>", cancel)
        overlay.bind("<Escape>", cancel)
        _place_windows_overlay(overlay, vx, vy, vw, vh)
        overlay.focus_force()
        root.wait_window(overlay)
        overlay = None
        rect = state["rect"]
        if state["cancelled"] or not rect:
            return None
        x1, y1, x2, y2 = rect
        if x2 - x1 < 3 or y2 - y1 < 3:
            return None
        # Coordinates are relative to the virtual desktop; scale defensively if
        # Windows and Pillow disagree about DPI.
        sx = image.width / vw if vw else 1
        sy = image.height / vh if vh else 1
        crop = (max(0, int(x1 * sx)), max(0, int(y1 * sy)),
                min(image.width, int(x2 * sx)), min(image.height, int(y2 * sy)))
        if crop[2] - crop[0] < 3 or crop[3] - crop[1] < 3:
            return None
        return _png_bytes(image.crop(crop))
    except CaptureError:
        raise
    except Exception as error:
        raise CaptureError(f"Couldn’t capture the region: {error}") from error
    finally:
        if overlay is not None:
            try:
                overlay.destroy()
            except Exception:
                pass
        if owned and root is not None:
            try:
                root.destroy()
            except Exception:
                pass


def _png_bytes(image):
    output = io.BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def grab_region(root=None):
    """Return PNG bytes, or None on cancellation, on the current desktop.

    On Windows pass the existing Tk root and call from the main thread.
    """
    if sys.platform == "win32":
        return _grab_windows(root=root)
    if sys.platform == "darwin":
        return _grab_macos()
    return _grab_linux()


@lru_cache(maxsize=1)
def _engine():
    # Import the neural network runtime only for a screenshot, never for a normal launch.
    from rapidocr import RapidOCR

    return RapidOCR(params={
        "Global.log_level": "error",
        "Global.use_cls": False,
        "EngineConfig.onnxruntime.intra_op_num_threads": 3,
        "EngineConfig.onnxruntime.inter_op_num_threads": 1,
        "Det.limit_type": "max",
        "Det.limit_side_len": 1600,
    })


def recognize(png):
    """Run the bundled multilingual models. Preserve editable line breaks."""
    try:
        with _OCR_LOCK:
            result = _engine()(png)
            lines = [line.strip() for line in (result.txts or ()) if line.strip()]
    except ImportError:
        raise CaptureError(
            "Local text recognition needs the optional OCR packages. Install the "
            "Local OCR feature in Trio's optional-feature installer (packaged builds), "
            "or run `pip install rapidocr onnxruntime` in a source checkout, then try again."
        ) from None
    except Exception as error:
        raise CaptureError("Local text recognition failed. Try another region.") from error
    if not lines:
        raise CaptureError("No text found. Drag a box closer to the words.")
    return "\n".join(lines)
