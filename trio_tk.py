#!/usr/bin/env python3
"""Minimal cross-platform Tk front end for Trio Translate. No PyGObject needed."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import os
import queue
import sys
import threading
from pathlib import Path

import actions
import hotkeys
import instance
import optional_packages
import runtime
import service as shortcut_service
import updater
from capture import CaptureError, enable_windows_dpi_awareness, grab_region, recognize
from speech import TkSpeaker
from translator import (BACKEND_CHOICES, LANGUAGES, LIMIT, SPEECH_CHOICES,
                        Settings, TranslationError, backend_status,
                        configured_proxy, han_hint, request_source,
                        resolved_hotkeys, save_settings, settings, source_hint,
                        targets, translate, update_setting)

try:
    import tkinter as tk
    from tkinter import ttk
except ImportError:  # Reported clearly by main() when Tk is missing.
    tk = None
    ttk = None

ROOT = Path(__file__).resolve().parent
APP_TITLE = "Trio Translate"
SYMBOLS = {"en": "A", "ja": "あ", "zh-CN": "汉"}
NAMES = {**LANGUAGES, "zh-CN": "Simplified Chinese"}
LANGUAGE_CHOICES = [
    ("auto", "Detect automatically"),
    ("en", "English"),
    ("ja", "Japanese  日本語"),
    ("zh-CN", "Chinese  简体中文"),
]
CHOICE_BY_LABEL = dict(LANGUAGE_CHOICES)
LABEL_BY_CODE = {code: label for code, label in LANGUAGE_CHOICES}
BACKEND_LABEL_BY_CODE = dict(BACKEND_CHOICES)
BACKEND_CODE_BY_LABEL = {label: code for code, label in BACKEND_CHOICES}
SPEECH_LABEL_BY_CODE = dict(SPEECH_CHOICES)
SPEECH_CODE_BY_LABEL = {label: code for code, label in SPEECH_CHOICES}


def _clipboard_failure_message():
    return "No text on the clipboard."


_TK_KEY_ALIASES = {
    "space": "Space",
    "return": "Enter",
    "kp_enter": "Enter",
    "tab": "Tab",
    "backspace": "Backspace",
    "delete": "Delete",
    "insert": "Insert",
    "home": "Home",
    "end": "End",
    "prior": "PageUp",
    "next": "PageDown",
    "pgup": "PageUp",
    "pgdown": "PageDown",
    "up": "Up",
    "down": "Down",
    "left": "Left",
    "right": "Right",
    "print": "PrintScreen",
    "printscreen": "PrintScreen",
    "escape": "Escape",
}


def _tk_modifier_name(keysym):
    lower = (keysym or "").lower()
    if lower in ("control_l", "control_r", "ctrl_l", "ctrl_r",
                 "control", "ctrl"):
        return "Ctrl"
    if lower in ("shift_l", "shift_r", "shift"):
        return "Shift"
    if lower in ("alt_l", "alt_r", "option_l", "option_r", "alt", "option"):
        return "Alt"
    if lower in (
            "super_l", "super_r", "win_l", "win_r", "windows_l", "windows_r",
            "command", "command_l", "command_r", "cmd_l", "cmd_r",
            "meta_l", "meta_r", "meta"):
        return "Super"
    return None


def _is_tk_lock_key(keysym):
    return (keysym or "").lower() in ("caps_lock", "num_lock", "scroll_lock")


def _tk_key_name(keysym):
    lower = keysym.lower()
    if lower in _TK_KEY_ALIASES:
        return _TK_KEY_ALIASES[lower]
    if len(keysym) == 1 and keysym.isascii() and keysym.isalnum():
        return keysym.upper()
    if len(lower) >= 2 and lower[0] == "f" and lower[1:].isdigit():
        number = int(lower[1:])
        if 1 <= number <= 24:
            return f"F{number}"
    raise hotkeys.HotkeyError(
        f"Unsupported key {keysym!r}. Use a letter, digit, F1-F24, Space, "
        "Enter, Tab, PageUp, Home or another named key.")


def _tk_state_modifiers(state, platform=None):
    try:
        state = int(state)
    except (TypeError, ValueError):
        state = 0
    modifiers = set()
    if state & 0x0001:
        modifiers.add("Shift")
    if state & 0x0004:
        modifiers.add("Ctrl")
    kind = hotkeys.normalize_platform(platform)
    if kind == "macos":
        # Tk exposes Command/Option through the Mod bits; held-modifier key
        # events also feed the recorder so either convention is recognised.
        if state & 0x0008:
            modifiers.add("Alt")
        if state & 0x0010:
            modifiers.add("Super")
        if state & 0x0040:
            modifiers.add("Super")
        if state & 0x0100:
            modifiers.add("Super")
        if state & 0x0200:
            modifiers.add("Shift")
        if state & 0x0800:
            modifiers.add("Alt")
        if state & 0x1000:
            modifiers.add("Ctrl")
    else:
        if state & 0x0008 or state & 0x20000:
            modifiers.add("Alt")
        if state & 0x0040:
            modifiers.add("Super")
    return modifiers


def hotkey_from_tk_event(keysym, state=0, held_modifiers=(), platform=None):
    """Format a Tk key event as a hotkeys.py binding, or None for modifiers."""
    if not keysym:
        return None
    if _tk_modifier_name(keysym) is not None or _is_tk_lock_key(keysym):
        return None
    key = _tk_key_name(keysym)
    modifiers = _tk_state_modifiers(state, platform)
    for modifier in held_modifiers or ():
        if modifier in ("Ctrl", "Alt", "Shift", "Super"):
            modifiers.add(modifier)
    if not modifiers:
        raise hotkeys.HotkeyError(
            "Include at least one modifier: Ctrl, Alt, Shift or Super.")
    ordered = [name for name in ("Ctrl", "Alt", "Shift", "Super")
               if name in modifiers]
    return hotkeys.normalize_binding("+".join((*ordered, key)))


def platform_hotkey_hint():
    kind = hotkeys.normalize_platform(sys.platform)
    if kind == "windows":
        return ("Saving applies global hotkeys immediately by safely reloading "
                "Trio's background shortcut service without forcing any "
                "process to exit.")
    if kind == "macos":
        return ("Saving writes settings.toml only. Restart the background "
                "shortcut service (or log out and back in) to apply new "
                "hotkeys; this dialog does not change installer files.")
    if kind == "linux":
        session = hotkeys.linux_session()
        if session["niri"]:
            return ("Linux/niri: saving writes settings.toml only and does not "
                    "update niri's config.kdl. Run install.py again to "
                    "regenerate the Trio binds there.")
        if session["wayland"]:
            return ("This Wayland desktop does not let Trio register global "
                    "hotkeys. Saving writes settings.toml only; assign desktop "
                    "shortcuts to trio-translate --invoke, --selection and "
                    "--screen.")
        return ("Saving writes settings.toml only. Restart the background "
                "shortcut service (or log out and back in) to apply new "
                "hotkeys; this dialog does not change installer files.")
    return ("Saving writes settings.toml only. Restart the background "
            "shortcut service to apply new hotkeys.")


def platform_save_note():
    kind = hotkeys.normalize_platform(sys.platform)
    if kind == "windows":
        return "Applying global hotkeys through the background service…"
    if kind == "macos":
        return ("Restart the background shortcut service (or log out and back "
                "in) to apply new hotkeys.")
    if kind == "linux":
        session = hotkeys.linux_session()
        if session["niri"]:
            return "Run install.py again to update niri's config.kdl."
        if session["wayland"]:
            return ("Assign desktop shortcuts to trio-translate; Wayland does "
                    "not allow Trio to register global hotkeys.")
        return ("Restart the background shortcut service (or log out and back "
                "in) to apply new hotkeys.")
    return "Restart the background shortcut service to apply new hotkeys."


class SettingsDialog:
    """Compact Tk settings dialog: hotkey recording and optional features."""

    FEATURE_INFO = (
        "Optional features are downloaded only when you select them and click "
        "Install selected. Offline installs only the Argos Translate runtime; "
        "language models are a separate explicit step and are not downloaded "
        "here. OCR recognition runs locally on this device. Edge TTS contacts "
        "the online service only when you click Speak, and playback may still "
        "need an audio player (ffplay, afplay or TRIO_AUDIO_PLAYER)."
    )

    def __init__(self, app):
        self.app = app
        self.closed = False
        self.recording = None
        self._held_modifiers = set()
        self.installing = False
        self._install_job = None
        self.hotkey_vars = {}
        self.hotkey_entries = {}
        self.record_buttons = {}
        self.feature_vars = {}
        self.feature_status_vars = {}
        self.feature_status_labels = {}
        self.feature_names = []

        self.window = tk.Toplevel(app.root)
        self.window.title("Trio Translate settings")
        self.window.transient(app.root)
        self.window.resizable(True, True)
        self.window.geometry("700x700")
        self.window.minsize(600, 520)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.window.bind("<KeyPress>", self._on_key_press)
        self.window.bind("<KeyRelease>", self._on_key_release)

        frame = ttk.Frame(self.window, padding=14)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="Trio Translate settings",
                  font=("TkDefaultFont", 13, "bold")).pack(anchor="w")

        ttk.Label(frame, text="Global hotkeys",
                  font=("TkDefaultFont", 11, "bold")).pack(anchor="w", pady=(12, 4))
        hotkey_frame = ttk.Frame(frame)
        hotkey_frame.pack(fill="x")
        hotkey_frame.columnconfigure(1, weight=1)
        current = resolved_hotkeys(app.config)
        for row, action in enumerate(hotkeys.ACTIONS):
            label = ttk.Label(
                hotkey_frame,
                text=f"{hotkeys.ACTION_LABELS[action]} ({action})",
                width=33,
            )
            label.grid(row=row, column=0, sticky="w", pady=3)
            var = tk.StringVar(value=current.get(action, ""))
            entry = ttk.Entry(hotkey_frame, textvariable=var, width=22)
            entry.grid(row=row, column=1, sticky="ew", padx=(6, 6), pady=3)
            button = ttk.Button(
                hotkey_frame, text="Record", width=10,
                command=lambda name=action: self.start_recording(name))
            button.grid(row=row, column=2, sticky="e", pady=3)
            self.hotkey_vars[action] = var
            self.hotkey_entries[action] = entry
            self.record_buttons[action] = button
        ttk.Label(
            frame,
            text=("Click Record, then press a combination (Ctrl/Alt/Shift/Super "
                  "+ key). Esc cancels recording. You can also edit a binding "
                  "directly."),
            foreground="#5b6670", wraplength=640, justify="left",
            anchor="w").pack(fill="x", pady=(4, 0))
        ttk.Label(
            frame, text=platform_hotkey_hint(), foreground="#5b6670",
            wraplength=640, justify="left", anchor="w").pack(fill="x", pady=(4, 0))

        ttk.Separator(frame).pack(fill="x", pady=(10, 8))
        ttk.Label(frame, text="Optional features",
                  font=("TkDefaultFont", 11, "bold")).pack(anchor="w")
        ttk.Label(
            frame, text=self.FEATURE_INFO, foreground="#5b6670",
            wraplength=640, justify="left", anchor="w").pack(fill="x", pady=(2, 4))
        self.progress_var = tk.StringVar(value="")
        self.progress_label = tk.Label(
            frame, textvariable=self.progress_var, justify="left", anchor="w",
            wraplength=640, fg="#5b6670")
        self.status_var = tk.StringVar(value="")
        self.status_label = tk.Label(
            frame, textvariable=self.status_var, justify="left", anchor="w",
            wraplength=640, fg="#5b6670")
        self.features_frame = ttk.Frame(frame)
        self.features_frame.pack(fill="both", expand=True)
        self._refresh_features()

        self.progress_label.pack(fill="x", pady=(4, 0))
        self.status_label.pack(fill="x", pady=(2, 6))
        buttons = ttk.Frame(frame)
        buttons.pack(fill="x", side="bottom")
        self.close_button = ttk.Button(buttons, text="Close", command=self.close)
        self.close_button.pack(side="right")
        self.save_button = ttk.Button(buttons, text="Save settings", command=self.save)
        self.save_button.pack(side="right", padx=(0, 8))
        self.install_button = ttk.Button(
            buttons, text="Install selected", command=self.install_selected)
        self.install_button.pack(side="left")

    # ---- small status helpers -------------------------------------------------
    def _set_status(self, text, style="quiet"):
        if self.closed:
            return
        colors = {"success": "#087443", "quiet": "#5b6670",
                  "alert": "#b42318", "info": "#5b6670"}
        try:
            self.status_var.set(text)
            self.status_label.configure(fg=colors.get(style, "#5b6670"))
        except tk.TclError:
            pass

    def _set_progress(self, text, style="quiet"):
        if self.closed:
            return
        colors = {"success": "#087443", "quiet": "#5b6670",
                  "alert": "#b42318", "info": "#5b6670"}
        try:
            self.progress_var.set(text)
            self.progress_label.configure(fg=colors.get(style, "#5b6670"))
        except tk.TclError:
            pass

    # ---- global hotkeys -------------------------------------------------------
    def start_recording(self, action):
        if self.closed or self.recording is not None or action not in self.hotkey_vars:
            return
        self.recording = action
        self._held_modifiers = set()
        for entry in self.hotkey_entries.values():
            entry.configure(state="disabled")
        for name, button in self.record_buttons.items():
            button.configure(
                state="disabled", text="Press keys…" if name == action else "Record")
        try:
            self.window.focus_set()
            self.window.focus_force()
        except tk.TclError:
            pass
        self._set_status(
            f"Recording {hotkeys.ACTION_LABELS[action]}. Press a combination; "
            "Esc cancels.", "info")

    def _stop_recording(self):
        self.recording = None
        self._held_modifiers = set()
        if self.closed:
            return
        for entry in self.hotkey_entries.values():
            try:
                entry.configure(state="normal")
            except tk.TclError:
                pass
        for button in self.record_buttons.values():
            try:
                button.configure(state="normal", text="Record")
            except tk.TclError:
                pass

    def cancel_recording(self):
        if self.recording is None:
            return
        self._stop_recording()
        self._set_status("Recording cancelled.", "quiet")

    def _on_key_release(self, event):
        if self.closed or self.recording is None:
            return None
        modifier = _tk_modifier_name(getattr(event, "keysym", ""))
        if modifier is not None:
            self._held_modifiers.discard(modifier)
        return None

    def _on_key_press(self, event):
        if self.closed:
            return None
        keysym = getattr(event, "keysym", "")
        if (keysym or "").lower() == "escape":
            if self.recording is not None:
                self.cancel_recording()
            else:
                self.close()
            return "break"
        if self.recording is None:
            return None
        modifier = _tk_modifier_name(keysym)
        if modifier is not None:
            self._held_modifiers.add(modifier)
            self._set_status(
                f"{modifier} held. Press a main key, or Esc to cancel.", "info")
            return "break"
        if _is_tk_lock_key(keysym):
            return "break"
        try:
            binding = hotkey_from_tk_event(
                keysym, getattr(event, "state", 0),
                self._held_modifiers, sys.platform)
        except hotkeys.HotkeyError as error:
            self._set_status(str(error), "alert")
            return "break"
        action = self.recording
        self.hotkey_vars[action].set(binding)
        self._stop_recording()
        self._set_status(
            f"Recorded {hotkeys.ACTION_LABELS[action]}: {binding}", "success")
        return "break"

    # ---- save -----------------------------------------------------------------
    def _save_failed(self, message):
        self._set_status(message, "alert")
        self.app.notice(message, "alert")

    def save(self):
        if self.closed:
            return False
        if self.recording is not None:
            self._stop_recording()
        raw = {
            action: self.hotkey_vars[action].get().strip()
            for action in hotkeys.ACTIONS
        }
        try:
            validated = hotkeys.validate_bindings(raw, platform=sys.platform)
        except hotkeys.HotkeyError as error:
            self._save_failed(str(error))
            return False
        try:
            config = replace(
                self.app.config,
                proxy=configured_proxy(),
                hotkey_invoke=validated["invoke"],
                hotkey_selection=validated["selection"],
                hotkey_screenshot=validated["screenshot"],
            )
            saved_config = save_settings(config)
        except TranslationError as error:
            self._save_failed(str(error))
            return False
        except Exception as error:
            self._save_failed(f"Couldn’t save settings: {error}")
            return False
        if not self.app.reload_config():
            self.app.config = saved_config
            self.app._apply_config_ui()
        self.app.notice("Settings saved.", "success")
        self._set_status("Settings saved.", "success")
        if sys.platform == "win32":
            self._set_status(
                "Settings saved. Applying global hotkeys through the background "
                "shortcut service…", "info")
            self._apply_windows_hotkeys()
        else:
            self._set_status(
                "Settings saved. " + platform_save_note(), "success")
        return True

    def _apply_windows_hotkeys(self):
        stamp = shortcut_service.settings_stamp()
        try:
            job = self.app.workers.submit(
                shortcut_service.ensure_service_started, 3.0, stamp)
        except Exception as error:
            self._service_finished(
                False, f"Couldn’t start the background shortcut service: {error}")
            return

        def done(future):
            try:
                ok, message = future.result()
            except Exception as error:
                ok, message = False, f"Couldn’t apply global hotkeys: {error}"
            self.app.dispatch(lambda: self._service_finished(ok, message))

        job.add_done_callback(done)

    def _service_finished(self, ok, message):
        if self.closed or not self.app.alive:
            return
        if ok:
            self._set_status("Settings saved. Global hotkeys applied.", "success")
            self.app.notice("Global hotkeys applied.", "success")
        else:
            text = f"Settings saved, but global hotkeys couldn’t be applied: {message}"
            self._set_status(text, "alert")
            self.app.notice(text, "alert")

    # ---- optional features ----------------------------------------------------
    def _refresh_features(self):
        try:
            features = optional_packages.list_features()
        except Exception as error:
            features = []
            self._set_progress(
                f"Couldn’t read optional feature status: {error}", "alert")
        for child in self.features_frame.winfo_children():
            child.destroy()
        self.feature_names = []
        self.feature_status_labels = {}
        for feature in features:
            name = feature.get("name")
            if not name:
                continue
            self.feature_names.append(name)
            var = self.feature_vars.get(name)
            if var is None:
                var = tk.BooleanVar(value=False)
                self.feature_vars[name] = var
            status_var = self.feature_status_vars.get(name)
            if status_var is None:
                status_var = tk.StringVar(value="")
                self.feature_status_vars[name] = status_var
            installed = bool(feature.get("installed"))
            status_var.set("Installed" if installed else "Not installed")
            row = ttk.Frame(self.features_frame, padding=(0, 4))
            row.pack(fill="x")
            header = ttk.Frame(row)
            header.pack(fill="x")
            ttk.Checkbutton(
                header, text=feature.get("title") or name,
                variable=var).pack(side="left")
            status_label = ttk.Label(
                header, textvariable=status_var,
                foreground="#087443" if installed else "#b42318")
            status_label.pack(side="right")
            self.feature_status_labels[name] = status_label
            description = feature.get("description") or ""
            if description:
                ttk.Label(
                    row, text=description, wraplength=620, justify="left",
                    anchor="w").pack(fill="x", padx=(22, 0))
            packages = feature.get("packages") or feature.get("requirements") or ()
            if packages:
                ttk.Label(
                    row,
                    text="Packages: " + ", ".join(str(item) for item in packages),
                    foreground="#5b6670", wraplength=620, justify="left",
                    anchor="w").pack(fill="x", padx=(22, 0))
            note = feature.get("note") or ""
            if note:
                ttk.Label(
                    row, text=note, foreground="#5b6670", wraplength=620,
                    justify="left", anchor="w").pack(fill="x", padx=(22, 0))

    def install_selected(self):
        if self.closed or self.installing:
            return
        selected = tuple(
            name for name in self.feature_names
            if self.feature_vars.get(name) is not None
            and self.feature_vars[name].get()
        )
        if not selected:
            message = "Select at least one optional feature to install."
            self._set_status(message, "alert")
            self.app.notice(message, "alert")
            return
        self.installing = True
        try:
            self.install_button.configure(state="disabled")
        except tk.TclError:
            return
        self._set_progress("Preparing optional feature installation…", "info")
        self._set_status("", "quiet")

        def progress(message):
            text = str(message)
            self.app.dispatch(lambda: self._install_progress(text))

        try:
            job = self.app.workers.submit(
                optional_packages.install_features, selected, progress=progress)
        except Exception as error:
            self.installing = False
            try:
                self.install_button.configure(state="normal")
            except tk.TclError:
                pass
            message = f"Couldn’t start optional feature installation: {error}"
            self._set_progress(message, "alert")
            self.app.notice(message, "alert")
            return
        self._install_job = job

        def done(future):
            try:
                result = future.result()
                error = ""
            except Exception as exc:
                result, error = None, str(exc)
            self.app.dispatch(lambda: self._install_done(result, error))

        job.add_done_callback(done)

    def _install_progress(self, message):
        if self.closed or not self.app.alive or not self.installing:
            return
        self._set_progress(message, "info")

    def _install_done(self, result, error):
        if self.closed or not self.app.alive:
            return
        self.installing = False
        try:
            self.install_button.configure(state="normal")
        except tk.TclError:
            return
        if error or result is None:
            message = error or "Optional feature installation failed without a result."
            self._set_progress(message, "alert")
            self._set_status("Optional feature installation failed.", "alert")
            self.app.notice(message, "alert")
            return
        message = getattr(result, "message", "") or str(result)
        success = bool(getattr(result, "success", getattr(result, "ok", False)))
        self._set_progress(message, "success" if success else "alert")
        if success:
            self._set_status("Optional features installed. Statuses refreshed.", "success")
            self.app.notice(message, "success")
            self._refresh_features()
            self.app.reload_config()
        else:
            self._set_status("Optional feature installation failed.", "alert")
            self.app.notice(message, "alert")
            self._refresh_features()

    # ---- lifecycle ------------------------------------------------------------
    def close(self):
        if self.closed:
            return
        self.closed = True
        self.recording = None
        self._held_modifiers.clear()
        try:
            self.window.destroy()
        except tk.TclError:
            pass
        if self.app.settings_dialog is self:
            self.app.settings_dialog = None


class ResultPanel:
    def __init__(self, app, index):
        self.app = app
        self.index = index
        self.value = None
        self.target = None
        self.frame = ttk.Frame(app.results)
        heading = ttk.Frame(self.frame)
        heading.pack(fill="x")
        self.symbol_var = tk.StringVar(value="…")
        self.name_var = tk.StringVar(value="Translation")
        ttk.Label(heading, textvariable=self.symbol_var, width=2).pack(side="left")
        ttk.Label(heading, textvariable=self.name_var).pack(side="left", padx=(4, 0))
        self.use_button = ttk.Button(heading, text="Use as input", width=12,
                                     command=self.use, state="disabled")
        self.use_button.pack(side="right", padx=(4, 0))
        self.copy_button = ttk.Button(heading, text="Copy", width=6,
                                      command=self.copy_text, state="disabled")
        self.copy_button.pack(side="right", padx=(4, 0))
        self.speak_button = ttk.Button(heading, text="Speak", width=6,
                                       command=self.listen, state="disabled")
        self.speak_button.pack(side="right", padx=(4, 0))
        body = ttk.Frame(self.frame)
        body.pack(fill="both", expand=True, pady=(4, 0))
        self.text = tk.Text(body, height=4, wrap="word", state="disabled",
                            relief="solid", borderwidth=1)
        scroll = ttk.Scrollbar(body, orient="vertical", command=self.text.yview)
        self.text.configure(yscrollcommand=scroll.set)
        self.text.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.reading_var = tk.StringVar(value="")
        self.reading_label = ttk.Label(self.frame, textvariable=self.reading_var,
                                       foreground="#5b6670", wraplength=580,
                                       justify="left", anchor="w")
        self.reading_label.pack(fill="x", pady=(2, 0))

    def _set_text(self, text):
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.insert("1.0", text)
        self.text.configure(state="disabled")

    def selected_text(self):
        try:
            if self.text.tag_ranges("sel"):
                return self.text.get("sel.first", "sel.last").strip()
        except tk.TclError:
            pass
        return ""

    def prepare(self, code):
        self.value = None
        self.target = code
        self.name_var.set(NAMES.get(code, "Translation"))
        self.symbol_var.set(SYMBOLS.get(code, "…"))
        self._set_text("Translating…")
        self.reading_var.set("")
        for button in (self.copy_button, self.speak_button, self.use_button):
            button.configure(state="disabled")

    def show(self, result):
        self.value = result
        self.target = result.target
        self._set_text(result.text)
        reading = result.reading if result.reading and result.reading != result.text else ""
        self.reading_var.set(reading)
        for button in (self.copy_button, self.speak_button, self.use_button):
            button.configure(state="normal")

    def show_error(self):
        self.value = None
        self._set_text("Unavailable")
        self.reading_var.set("")
        for button in (self.copy_button, self.speak_button, self.use_button):
            button.configure(state="disabled")

    def clear(self):
        self.value = None
        self.target = None
        self.name_var.set("Translation")
        self.symbol_var.set("…")
        self._set_text("")
        self.reading_var.set("")
        for button in (self.copy_button, self.speak_button, self.use_button):
            button.configure(state="disabled")

    def copy_text(self):
        if self.value:
            self.app.copy_to_clipboard(self.value.text)
            self.app.notice(f"Copied {LANGUAGES[self.value.target]} translation")

    def use(self):
        if self.value:
            self.app.source = self.value.target
            self.app.update_source(self.value.target)
            self.app.fill(self.value.text, submit=True)

    def listen(self):
        self.app.listen(self.index)

    def current_text(self):
        selected = self.selected_text()
        return selected if selected else (self.value.text if self.value else "")

    def current_language(self):
        return self.value.target if self.value else None


class UpdateDialog:
    """Tk update window: check latest, then download, verify and restart."""

    def __init__(self, app):
        self.app = app
        self.closed = False
        self.checking = False
        self.installing = False
        self.info = None
        self._last_percent = -1
        self.window = tk.Toplevel(app.root)
        self.window.title("Trio Translate updates")
        self.window.transient(app.root)
        self.window.resizable(False, False)
        self.window.geometry("540x300")
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        frame = ttk.Frame(self.window, padding=16)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="Trio Translate updates",
                  font=("TkDefaultFont", 13, "bold")).pack(anchor="w")
        ttk.Label(frame, text="Channel: latest (GitHub main builds)",
                  foreground="#5b6670").pack(anchor="w", pady=(4, 10))
        self.current_var = tk.StringVar(
            value=f"Current version: {updater.current_label()}")
        ttk.Label(frame, textvariable=self.current_var).pack(anchor="w")
        self.target_var = tk.StringVar(value="Latest version: checking…")
        ttk.Label(frame, textvariable=self.target_var).pack(anchor="w", pady=(3, 10))
        self.status_var = tk.StringVar(value="")
        self.status_label = tk.Label(
            frame, textvariable=self.status_var, justify="left",
            wraplength=490, anchor="w", fg="#5b6670")
        self.status_label.pack(fill="x", pady=(0, 12))
        buttons = ttk.Frame(frame)
        buttons.pack(fill="x", side="bottom")
        self.close_button = ttk.Button(buttons, text="Close", command=self.close)
        self.close_button.pack(side="right")
        self.install_button = ttk.Button(
            buttons, text="Download and install update",
            command=self.install, state="disabled")
        self.install_button.pack(side="right", padx=(0, 8))
        self.check_button = ttk.Button(buttons, text="Check again", command=self.check)
        self.check_button.pack(side="right", padx=(0, 8))
        self.window.after(10, self.check)

    def _status(self, text, style="quiet"):
        colors = {"success": "#087443", "quiet": "#5b6670",
                  "alert": "#b42318", "info": "#5b6670"}
        self.status_var.set(text)
        try:
            self.status_label.configure(fg=colors.get(style, "#5b6670"))
        except tk.TclError:
            pass

    def check(self):
        if self.closed or self.checking or self.installing:
            return
        self.checking = True
        self.info = None
        self.install_button.configure(state="disabled")
        self.check_button.configure(state="disabled")
        self.target_var.set("Latest version: checking…")
        self._status("Checking the latest channel…")
        proxy = getattr(self.app.config, "proxy", "")

        def work():
            try:
                info = updater.check_latest(proxy=proxy)
                error = ""
            except Exception as exc:
                info, error = None, str(exc)
            self.app.dispatch(lambda: self._checked(info, error))

        threading.Thread(target=work, name="trio-update-check", daemon=True).start()

    def _checked(self, info, error):
        if self.closed or not self.app.alive:
            return
        self.checking = False
        self.check_button.configure(state="normal")
        if error:
            self.target_var.set("Latest version: unavailable")
            self._status(error, "alert")
            return
        self.info = info
        self.target_var.set(f"Latest version: {info.target_label()}")
        if not info.available:
            self._status("You have the latest build from the latest channel.")
            return
        if not runtime.is_frozen():
            self._status(
                "An update is available, but one-click installation replaces an "
                "installed package. Download the installer from GitHub Releases "
                "to update this source checkout.")
            return
        self._status(
            "Update available. The download is verified before it is installed. "
            "Your settings, hotkeys and user data are kept.")
        self.install_button.configure(state="normal")

    def install(self):
        if (self.closed or self.installing or not self.info
                or not self.info.available):
            return
        if not runtime.is_frozen():
            self._status(
                "One-click installation is only available in the installed "
                "packaged app. Use the installer from GitHub Releases.",
                "alert")
            return
        self.installing = True
        self._last_percent = -1
        self.check_button.configure(state="disabled")
        self.install_button.configure(state="disabled")
        self.close_button.configure(state="disabled")
        self._status(f"Downloading and verifying {self.info.asset.name}…")
        proxy = getattr(self.app.config, "proxy", "")
        info = self.info

        def progress(done, total):
            if not total or self.closed:
                return
            percent = min(100, int(done * 100 / total))
            if percent == self._last_percent:
                return
            self._last_percent = percent
            self.app.dispatch(lambda: self._progress(percent))

        def work():
            try:
                staged = updater.stage_update(info, proxy=proxy, progress=progress)
                updater.schedule_install(staged, app_pid=os.getpid())
                error = ""
            except Exception as exc:
                error = str(exc)
            self.app.dispatch(lambda: self._install_done(error))

        threading.Thread(target=work, name="trio-update-install", daemon=True).start()

    def _progress(self, percent):
        if self.closed or not self.installing:
            return
        self._status(
            f"Downloading and verifying {self.info.asset.name}… {percent}%")

    def _install_done(self, error):
        if self.closed or not self.app.alive:
            return
        if not error:
            self._status("Update verified. Restarting Trio to finish the update…",
                         "success")
            self.window.after(350, self._restart)
            return
        self.installing = False
        self.check_button.configure(state="normal")
        self.close_button.configure(state="normal")
        if self.info and self.info.available:
            self.install_button.configure(state="normal")
        self._status(error, "alert")
        self.app.notice(error, "alert")

    def _restart(self):
        if self.closed:
            return
        self.closed = True
        self.installing = False
        try:
            self.window.destroy()
        except tk.TclError:
            pass
        if self.app.update_dialog is self:
            self.app.update_dialog = None
        self.app.close(force=True)

    def close(self):
        if self.installing:
            return
        if self.closed:
            return
        self.closed = True
        try:
            self.window.destroy()
        except tk.TclError:
            pass
        if self.app.update_dialog is self:
            self.app.update_dialog = None


class TranslatorApp:
    def __init__(self, root):
        self.root = root
        self.root.title(APP_TITLE)
        self.root.geometry("680x760")
        self.root.minsize(520, 480)
        self.source = "auto"
        self.detected = "auto"
        self.config = Settings()
        self.config_error = ""
        try:
            self.config = settings()
        except TranslationError as error:
            self.config_error = str(error)
        self.revision = 0
        self.read_id = 0
        self.picking = False
        self.waiting = False
        self._filling = False
        self.alive = True
        self.server = None
        self.settings_dialog = None
        self.update_dialog = None
        self.events = queue.Queue()
        self.workers = ThreadPoolExecutor(max_workers=3, thread_name_prefix="trio-tk")
        self.pending = []
        self.speaker = TkSpeaker(self.voice_changed, dispatch=self.dispatch)
        self.speakers = []
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.bind("<Escape>", self._on_escape)
        self._build_ui()
        self._apply_config_ui()
        self.root.after(40, self._drain)
        self.update_source("auto")
        self.edited()
        startup_errors = [error for error in (
            self.config_error, updater.consume_update_failure()) if error]
        if startup_errors:
            self.notice(" ".join(startup_errors), "alert")

    def _build_ui(self):
        header = ttk.Frame(self.root, padding=(12, 10, 12, 4))
        header.pack(fill="x")
        ttk.Label(header, text=APP_TITLE, font=("TkDefaultFont", 14, "bold")).pack(side="left")
        self.provider_var = tk.StringVar(value=backend_status(Settings()))
        self.update_button = ttk.Button(
            header, text="Check for updates", command=self.open_update_dialog)
        self.update_button.pack(side="right")
        self.settings_button = ttk.Button(
            header, text="Settings", command=self.open_settings_dialog)
        self.settings_button.pack(side="right", padx=(0, 6))
        ttk.Label(header, textvariable=self.provider_var,
                  foreground="#5b6670").pack(side="right", padx=(0, 10))

        options = ttk.Frame(self.root, padding=(12, 0, 12, 4))
        options.pack(fill="x")
        ttk.Label(options, text="Translation:").pack(side="left")
        self.backend_var = tk.StringVar()
        self.backend_box = ttk.Combobox(
            options, textvariable=self.backend_var, state="readonly", width=28,
            values=[label for _code, label in BACKEND_CHOICES],
        )
        self.backend_box.pack(side="left", padx=(6, 12))
        self.backend_box.bind("<<ComboboxSelected>>", self._on_backend_selected)
        ttk.Label(options, text="Speech:").pack(side="left")
        self.speech_var = tk.StringVar()
        self.speech_box = ttk.Combobox(
            options, textvariable=self.speech_var, state="readonly", width=28,
            values=[label for _code, label in SPEECH_CHOICES],
        )
        self.speech_box.pack(side="left", padx=(6, 0))
        self.speech_box.bind("<<ComboboxSelected>>", self._on_speech_selected)

        toolbar = ttk.Frame(self.root, padding=(12, 4))
        toolbar.pack(fill="x")
        ttk.Label(toolbar, text="Language:").pack(side="left")
        self.language_var = tk.StringVar(value="Detect automatically")
        self.language_box = ttk.Combobox(
            toolbar, textvariable=self.language_var, state="readonly", width=22,
            values=[label for _code, label in LANGUAGE_CHOICES],
        )
        self.language_box.pack(side="left", padx=(6, 12))
        self.language_box.bind("<<ComboboxSelected>>", self._on_language_selected)
        self.input_speak_button = ttk.Button(toolbar, text="Speak", width=6,
                                             command=lambda: self.listen(0),
                                             state="disabled")
        self.input_speak_button.pack(side="right", padx=(4, 0))
        ttk.Button(toolbar, text="Screenshot", command=self.capture).pack(side="right", padx=(4, 0))
        ttk.Button(toolbar, text="Clear", command=self.clear).pack(side="right", padx=(4, 0))
        self.paste_button = ttk.Button(toolbar, text="Paste", command=self.paste)
        self.paste_button.pack(side="right", padx=(4, 0))
        self.speakers = [self.input_speak_button]

        input_frame = ttk.Frame(self.root, padding=(12, 4))
        input_frame.pack(fill="x")
        body = ttk.Frame(input_frame)
        body.pack(fill="x")
        self.input = tk.Text(body, height=5, wrap="word", undo=True,
                             relief="solid", borderwidth=1)
        input_scroll = ttk.Scrollbar(body, orient="vertical", command=self.input.yview)
        self.input.configure(yscrollcommand=input_scroll.set)
        self.input.pack(side="left", fill="x", expand=True)
        input_scroll.pack(side="right", fill="y")
        self.input.bind("<<Modified>>", self._on_modified)
        self.input.bind("<Return>", self._on_enter)
        self.input.bind("<KP_Enter>", self._on_enter)
        self.input.bind("<Control-v>", self._paste_at_cursor)
        self.input.bind("<Command-v>", self._paste_at_cursor)
        self.input.bind("<Control-V>", self._paste_at_cursor)
        self.input.bind("<Command-V>", self._paste_at_cursor)
        for modifier in ("Control", "Command"):
            for number in (1, 2):
                self.root.bind(f"<{modifier}-Key-{number}>",
                               lambda _event, n=number: self._copy_shortcut(n))
        for number in (1, 2):
            self.root.bind(f"<Alt-Key-{number}>",
                           lambda _event, n=number: self._use_shortcut(n))
        for index, key in enumerate(("F1", "F2", "F3")):
            self.root.bind(f"<{key}>", lambda _event, i=index: self._on_speak_key(i))
        self.root.bind("<Control-l>", lambda _event: self._on_clear_key())
        self.root.bind("<Command-l>", lambda _event: self._on_clear_key())

        self.pronunciation_var = tk.StringVar(value="")
        ttk.Label(self.root, textvariable=self.pronunciation_var, foreground="#5b6670",
                  wraplength=640, justify="left", anchor="w").pack(fill="x", padx=12)

        actions = ttk.Frame(self.root, padding=(12, 6))
        actions.pack(fill="x")
        self.notice_var = tk.StringVar(value="")
        self.notice_label = tk.Label(actions, textvariable=self.notice_var, anchor="w",
                                     justify="left", wraplength=430)
        self.notice_label.pack(side="left", fill="x", expand=True)
        self.submit_button = ttk.Button(actions, text="Translate  ↵", command=self.start)
        self.submit_button.pack(side="right")

        results_holder = ttk.Frame(self.root, padding=(12, 4, 12, 10))
        results_holder.pack(fill="both", expand=True)
        self.results = ttk.Frame(results_holder)
        self.results.pack(fill="both", expand=True)
        self.rows = [ResultPanel(self, 1), ResultPanel(self, 2)]
        self.rows[0].frame.pack(fill="both", expand=True)
        ttk.Separator(self.results).pack(fill="x", pady=6)
        self.rows[1].frame.pack(fill="both", expand=True)
        self.speakers.extend(row.speak_button for row in self.rows)

    # ---- main-thread dispatch -------------------------------------------------
    def dispatch(self, callback):
        self.events.put(callback)

    def _drain(self):
        while True:
            try:
                callback = self.events.get_nowait()
            except queue.Empty:
                break
            try:
                callback()
            except Exception as error:  # Keep the UI alive after a late callback.
                if self.alive:
                    self.notice(f"Unexpected error: {error}", "alert")
            if not self.alive:
                return
        if self.alive:
            self.root.after(40, self._drain)

    def _on_escape(self, _event=None):
        self.close()
        return "break"

    def close(self, force=False):
        if not self.alive:
            return
        if (not force and self.update_dialog is not None
                and self.update_dialog.installing):
            self.notice("Update in progress. Wait for the update to finish.", "alert")
            return
        self.alive = False
        self.picking = False
        if self.settings_dialog is not None:
            self.settings_dialog.close()
            self.settings_dialog = None
        if self.update_dialog is not None:
            self.update_dialog.closed = True
            self.update_dialog = None
        if self.server is not None:
            try:
                self.server.close()
            except Exception:
                pass
            self.server = None
        try:
            self.speaker.reset()
        except Exception:
            pass
        for job in self.pending:
            job.cancel()
        self.pending = []
        try:
            self.workers.shutdown(wait=False, cancel_futures=True)
        except TypeError:
            self.workers.shutdown(wait=False)
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    # ---- notices and state ----------------------------------------------------
    def notice(self, text, style="success"):
        colors = {"success": "#087443", "quiet": "#5b6670", "alert": "#b42318",
                  "info": "#5b6670"}
        self.notice_var.set(text)
        self.notice_label.configure(fg=colors.get(style, "#5b6670"))

    def hint(self):
        text = self.text()
        if self.source == "auto" and source_hint(text) == "auto":
            self.notice("Shared characters? Choose the source above.", "quiet")
        elif all(row.value for row in self.rows):
            self.notice("Ctrl/⌘+1 or Ctrl/⌘+2 copies a result; Use as input reverses it.",
                        "quiet")
        else:
            self.notice("Shift+Enter for a new line; Ctrl/⌘+V pastes.", "quiet")

    def _apply_config_ui(self):
        self.backend_var.set(BACKEND_LABEL_BY_CODE.get(self.config.backend, ""))
        self.speech_var.set(SPEECH_LABEL_BY_CODE.get(self.config.speech, ""))
        self.provider_var.set(backend_status(self.config))

    def reload_config(self):
        """Reload settings after a save/install and refresh status widgets."""
        try:
            self.config = settings()
            self.config_error = ""
            ok = True
        except TranslationError as error:
            self.config_error = str(error)
            ok = False
        self._apply_config_ui()
        return ok

    def _on_backend_selected(self, _event=None):
        code = BACKEND_CODE_BY_LABEL.get(self.backend_var.get())
        if code:
            self._change_option("backend", code)

    def _on_speech_selected(self, _event=None):
        code = SPEECH_CODE_BY_LABEL.get(self.speech_var.get())
        if code:
            self._change_option("speech", code)

    def _change_option(self, key, value):
        try:
            self.config = update_setting(key, value)
        except TranslationError as error:
            self.notice(str(error), "alert")
            self._apply_config_ui()
            return False
        self._apply_config_ui()
        if key == "backend":
            self.notice(f"Translation backend: {BACKEND_LABEL_BY_CODE[value]}", "quiet")
            if self.text():
                self.start()
        else:
            self.notice(f"Speech: {SPEECH_LABEL_BY_CODE[value]}", "quiet")
        return True

    def text(self):
        return self.input.get("1.0", "end-1c").strip()

    def copy_to_clipboard(self, text):
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        try:
            self.root.update_idletasks()
        except tk.TclError:
            pass

    def clipboard_text(self):
        try:
            raw = self.root.clipboard_get()
        except tk.TclError:
            return None
        return raw if isinstance(raw, str) and raw.strip() else None

    # ---- editing --------------------------------------------------------------
    def _on_modified(self, _event=None):
        if self.input.edit_modified():
            self.input.edit_modified(False)
            if not self._filling:
                self.edited()

    def edited(self):
        self.waiting = False
        self.read_id += 1
        self.cancel()
        text = self.text()
        self.update_source(self.source)
        self.submit_button.configure(
            state="normal" if 0 < len(text) <= LIMIT else "disabled")
        self.input_speak_button.configure(state="normal" if text else "disabled")
        if len(text) > LIMIT:
            self.notice(f"{len(text):,} characters. Shorten to {LIMIT:,} or fewer.", "alert")
        else:
            self.hint()

    def fill(self, text, submit=False):
        self._filling = True
        try:
            self.input.delete("1.0", "end")
            self.input.insert("1.0", text)
            self.input.edit_modified(False)
            self.input.mark_set("insert", "end-1c")
        finally:
            self._filling = False
        self.pronunciation_var.set("")
        self.edited()
        self.input.focus_set()
        if submit and text.strip():
            self.start()

    def cancel(self):
        self.speaker.reset()
        self.revision += 1
        for job in self.pending:
            job.cancel()
        self.pending = []
        for row in self.rows:
            row.clear()
        self.pronunciation_var.set("")
        self.submit_button.configure(
            state="normal" if 0 < len(self.text()) <= LIMIT else "disabled")

    def clear(self):
        self.source = "auto"
        self.language_var.set(LABEL_BY_CODE["auto"])
        self.fill("")

    def paste(self):
        raw = self.clipboard_text()
        if raw is None:
            self.notice(_clipboard_failure_message(), "alert")
            return
        self.fill(raw.strip(), submit=False)

    def _paste_at_cursor(self, _event=None):
        raw = self.clipboard_text()
        if raw is None:
            self.notice(_clipboard_failure_message(), "alert")
            return "break"
        try:
            self.input.delete("sel.first", "sel.last")
        except tk.TclError:
            pass
        self.input.insert("insert", raw)
        self.input.see("insert")
        return "break"

    # ---- language selection ---------------------------------------------------
    def update_source(self, code):
        self.detected = code
        if self.source == "auto":
            if code == "auto":
                name = "Detect automatically"
            else:
                name = "Auto · " + LANGUAGES.get(code, code)
        else:
            name = LANGUAGES.get(self.source, self.source)
        self.language_var.set(name)

    def _on_language_selected(self, _event=None):
        label = self.language_var.get()
        code = CHOICE_BY_LABEL.get(label)
        if code:
            self.choose(code)

    def choose(self, code):
        self.source = code
        self.edited()
        if self.text():
            self.start()

    # ---- translation ----------------------------------------------------------
    def start(self):
        text = self.text()
        if not text or len(text) > LIMIT:
            if len(text) > LIMIT:
                self.notice(f"{len(text):,} characters. Shorten to {LIMIT:,} or fewer.",
                            "alert")
            return
        self.cancel()
        try:
            self.config = settings()
            self._apply_config_ui()
        except TranslationError as error:
            self.notice(str(error), "alert")
            return
        source = source_hint(text) if self.source == "auto" else self.source
        source = request_source(text, source, self.config)
        self.update_source(source)
        self.submit_button.configure(state="disabled")
        self.hint()
        if source == "auto":
            self.request(0, source, "en")
        else:
            for index, target in enumerate(targets(source)):
                self.request(index, source, target)

    def request(self, index, source, target):
        self.rows[index].prepare(target)
        revision = self.revision
        job = self.workers.submit(translate, self.text(), source, target, self.config)
        self.pending.append(job)

        def done(future, revision=revision, index=index, source=source):
            self.dispatch(lambda: self.finish(revision, index, source, future))

        job.add_done_callback(done)

    def finish(self, revision, index, source, job):
        if not self.alive or revision != self.revision:
            return
        if job in self.pending:
            self.pending.remove(job)
        try:
            result = job.result()
        except TranslationError as error:
            self.rows[index].show_error()
            self.notice(str(error), "alert")
        else:
            self.rows[index].show(result)
            services = dict.fromkeys(row.value.provider for row in self.rows if row.value)
            self.provider_var.set(" + ".join(services))
            if result.source_reading and result.source_reading != self.text():
                self.pronunciation_var.set(result.source_reading)
            if source == "auto":
                self.update_source(result.source)
                self.request(1, result.source, targets(result.source)[1])
        if not self.pending:
            text = self.text()
            self.submit_button.configure(
                state="normal" if 0 < len(text) <= LIMIT else "disabled")
            if all(row.value for row in self.rows):
                if any(getattr(row.value, "fallback", False) for row in self.rows):
                    used = dict.fromkeys(row.value.provider for row in self.rows if row.value)
                    self.notice("Online translation failed; using local " +
                                " + ".join(used) + ".", "quiet")
                else:
                    self.hint()

    # ---- speech ---------------------------------------------------------------
    def listen(self, index):
        if self.picking or index >= len(self.speakers):
            return
        if str(self.speakers[index].cget("state")) == "disabled":
            return
        if index == 0:
            selected = ""
            try:
                if self.input.tag_ranges("sel"):
                    selected = self.input.get("sel.first", "sel.last").strip()
            except tk.TclError:
                pass
            text = selected or self.text()
            language = self.detected
            if language == "auto":
                language = source_hint(text)
                if language == "auto":
                    language = han_hint(text)
        else:
            row = self.rows[index - 1]
            if not row.value:
                return
            language = row.value.target
            text = row.current_text()
        if not text.strip():
            return
        self.speaker.toggle(index, language, text)

    def _on_speak_key(self, index):
        self.listen(index)
        return "break"

    def voice_changed(self, active, state, error):
        for index, button in enumerate(self.speakers):
            if active == index:
                button.configure(text="Stop")
            else:
                button.configure(text="Speak")
        if error:
            self.notice(error, "alert")

    # ---- keyboard shortcuts ---------------------------------------------------
    def _on_enter(self, event):
        if event.state & 0x0001:  # Shift+Enter inserts a newline.
            return None
        self.start()
        return "break"

    def _copy_shortcut(self, number):
        if self.alive and number in (1, 2):
            self.rows[number - 1].copy_text()
        return "break"

    def _use_shortcut(self, number):
        if self.alive and number in (1, 2):
            self.rows[number - 1].use()
        return "break"

    def _on_clear_key(self):
        self.clear()
        return "break"

    # ---- screenshots and selection -------------------------------------------
    def present(self):
        """Bring the window to the front without clearing the current input."""
        if not self.alive:
            return
        try:
            self.root.deiconify()
        except tk.TclError:
            pass
        try:
            self.root.lift()
        except tk.TclError:
            pass
        try:
            self.root.attributes("-topmost", True)
            self.root.after(80, self._clear_topmost)
        except tk.TclError:
            pass
        try:
            self.root.focus_force()
        except tk.TclError:
            pass
        self.input.focus_set()

    def _clear_topmost(self):
        if not self.alive:
            return
        try:
            self.root.attributes("-topmost", False)
        except tk.TclError:
            pass

    def open_update_dialog(self):
        if not self.alive:
            return
        if self.update_dialog is not None and not self.update_dialog.closed:
            try:
                self.update_dialog.window.deiconify()
                self.update_dialog.window.lift()
            except tk.TclError:
                self.update_dialog = None
            if self.update_dialog is not None:
                return
        self.update_dialog = UpdateDialog(self)

    def open_settings_dialog(self):
        if not self.alive:
            return
        if self.settings_dialog is not None and not self.settings_dialog.closed:
            try:
                self.settings_dialog.window.deiconify()
                self.settings_dialog.window.lift()
            except tk.TclError:
                self.settings_dialog = None
            if self.settings_dialog is not None:
                return
        self.settings_dialog = SettingsDialog(self)

    def handle_action(self, action, startup=False):
        if not self.alive:
            return
        if action == "invoke":
            self.present()
        elif action == "screenshot":
            self.capture(startup=startup)
        elif action == "selection":
            self.selection_action(startup=startup)
        else:
            self.notice(f"Unknown Trio action: {action}", "alert")

    def selection_action(self, startup=False):
        if self.picking:
            return
        if sys.platform in ("win32", "darwin"):
            # Capture before showing Trio so the shortcut copy reaches the app
            # that currently owns focus, then restore the old clipboard.
            try:
                text = actions.capture_selected_text()
            except actions.ActionError as error:
                self.present()
                self.notice(str(error), "alert")
                return
            self.present()
            self.fill(text.strip(), submit=True)
            return
        self.present()
        token = self.read_id
        self.root.after(90, lambda: self._apply_linux_selection(token))

    def _apply_linux_selection(self, token):
        if not self.alive or token != self.read_id:
            return
        raw = None
        try:
            raw = self.root.selection_get(selection="PRIMARY")
        except tk.TclError:
            raw = None
        if not raw or not str(raw).strip():
            raw = actions.read_linux_primary()
        if raw and str(raw).strip():
            self.fill(str(raw).strip(), submit=True)
        else:
            self.notice("No selected text found. " + actions.linux_selection_hint(),
                        "alert")
            self.input.focus_set()

    def apply_selection(self):
        self.selection_action()

    def capture(self, startup=False):
        if self.picking:
            return
        self.picking = True
        self.speaker.stop()
        self.waiting = False
        self.read_id += 1
        was_visible = bool(self.root.winfo_viewable())
        if was_visible:
            self.root.withdraw()
            self.root.update_idletasks()
        try:
            png = grab_region(root=self.root)
        except CaptureError as error:
            self.picking = False
            self.root.deiconify()
            self.notice(str(error), "alert")
            self.input.focus_set()
            return
        except Exception as error:
            self.picking = False
            self.root.deiconify()
            self.notice(f"Couldn’t capture the region: {error}", "alert")
            self.input.focus_set()
            return
        self.picking = False
        if png is None:
            if was_visible or not startup:
                self.root.deiconify()
                self.input.focus_set()
            else:
                self.close()
            return
        self.root.deiconify()
        self.fill("", submit=False)
        try:
            self.config = settings()
            self._apply_config_ui()
        except TranslationError as error:
            self.notice(str(error), "alert")
        self.notice("Reading text on this device…", "quiet")
        request = self.read_id
        work = self.workers.submit(recognize, png)
        work.add_done_callback(
            lambda future, request=request: self.dispatch(
                lambda: self._recognized(request, future))
        )

    def _recognized(self, request, job):
        if not self.alive or request != self.read_id:
            return
        try:
            text = job.result()
        except CaptureError as error:
            self.notice(str(error), "alert")
            return
        except Exception as error:
            self.notice(f"Local text recognition failed: {error}", "alert")
            return
        self.fill(text, submit=True)


def _parse_args(argv):
    args = list(argv)
    return "--selection" in args, "--screen" in args


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    action = actions.action_from_args(args)
    request = action or "invoke"
    if instance.send_action(request):
        return 0
    if tk is None or ttk is None:
        raise SystemExit(
            "Tk is not available in this Python installation. On Linux install "
            "python3-tk; on Windows/macOS reinstall Python with Tcl/Tk support."
        )

    # Creating a Tk root can briefly become the foreground window on Windows.
    # When a selection action starts a fresh process, capture the selected text
    # before Tk is initialized so the synthetic copy still reaches the app that
    # currently owns focus.  Existing instances keep using selection_action(),
    # which already captures before presenting the window.
    startup_selection = None
    startup_selection_error = None
    if action == "selection" and sys.platform in ("win32", "darwin"):
        try:
            startup_selection = actions.capture_selected_text()
        except actions.ActionError as error:
            startup_selection_error = str(error)
        except Exception as error:
            startup_selection_error = f"Couldn't capture selected text: {error}"

    enable_windows_dpi_awareness()
    try:
        root = tk.Tk()
    except tk.TclError as error:
        raise SystemExit(f"Could not open a Tk window (check the display server): {error}")
    hidden_start = (
        action == "screenshot"
        or (action == "selection" and sys.platform in ("win32", "darwin"))
    )
    if hidden_start:
        root.withdraw()
    app = TranslatorApp(root)
    server = instance.SingleInstance("app")
    if not server.start(
            lambda received: app.dispatch(
                lambda: app.handle_action(received))):
        # Another window won a startup race; forward this action to it.
        instance.send_action(request)
        app.close()
        return 0
    app.server = server
    try:
        if action == "screenshot":
            root.withdraw()
            root.after(120, lambda: app.capture(startup=True))
        elif action == "selection":
            if startup_selection is not None:
                def apply_startup_selection():
                    app.present()
                    app.fill(startup_selection.strip(), submit=True)

                root.after(0, apply_startup_selection)
            elif startup_selection_error is not None:
                def show_startup_selection_error():
                    app.present()
                    app.notice(startup_selection_error, "alert")

                root.after(0, show_startup_selection_error)
            else:
                root.after(120, lambda: app.handle_action("selection", startup=True))
        else:
            app.input.focus_set()
        root.mainloop()
    finally:
        try:
            server.close()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
