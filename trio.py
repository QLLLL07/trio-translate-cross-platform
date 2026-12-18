#!/usr/bin/python3
"""Keyboard-driven GTK 4 front end for Linux desktops."""

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import sys
import threading

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, Gdk, GLib, Gio, Pango  # noqa: E402

try:
    gi.require_version("GdkWayland", "4.0")
    from gi.repository import GdkWayland  # noqa: E402
except (ImportError, ValueError):
    # X11, other Wayland desktops and GTK builds without GdkWayland still run.
    GdkWayland = None

import actions
import instance
import runtime
import updater
from capture import CaptureError, grab_region, recognize
from speech import Speaker
from translator import (BACKEND_CHOICES, LANGUAGES, LIMIT, SPEECH_CHOICES,
                        Settings, TranslationError, backend_status, han_hint,
                        request_source, settings, source_hint, targets, translate,
                        update_setting)

ROOT = Path(__file__).resolve().parent
APP_ID = "local.trio.Translate"
SYMBOLS = {"en": "A", "ja": "あ", "zh-CN": "汉"}
NAMES = {**LANGUAGES, "zh-CN": "Simplified Chinese"}
BACKEND_LABEL_BY_CODE = dict(BACKEND_CHOICES)
SPEECH_LABEL_BY_CODE = dict(SPEECH_CHOICES)
KEY_ENTER = (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_ISO_Enter)
SPEAK_KEYS = (Gdk.KEY_F1, Gdk.KEY_F2, Gdk.KEY_F3)


def column(spacing=0, style=None):
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing,
                   css_classes=[style] if style else [])


def label(text="", style=None, *, multiline=False):
    widget = Gtk.Label(label=text, xalign=0, hexpand=True)
    if style:
        widget.add_css_class(style)
    if multiline:
        widget.set_wrap(True)
        widget.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        widget.set_max_width_chars(1)  # Natural width must not grow with a long paste.
        widget.set_selectable(True)
        widget.set_focusable(False)
    return widget


def icon_button(icon, hint, callback):
    button = Gtk.Button(icon_name=icon + "-symbolic", tooltip_text=hint, focus_on_click=False)
    button.connect("clicked", lambda _button: callback())
    return button


def speaker_button(window, index):
    target = "input" if index == 0 else f"result {index}"
    button = icon_button("audio-volume-high", f"Listen to {target} (F{index + 1})",
                         lambda: window.listen(index))
    button.add_css_class("speaker")
    return button


def scroll(child, minimum, maximum):
    pane = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                              vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
                              min_content_height=minimum, max_content_height=maximum,
                              propagate_natural_height=True)
    pane.set_child(child)
    return pane


def fit_lines(pane, lines):
    """Give wrapped text its measured height up to the scroll limit."""
    width = pane.get_width() or 516
    height = lines.measure(Gtk.Orientation.VERTICAL, width)[1]
    maximum = pane.get_max_content_height()
    policy = Gtk.PolicyType.AUTOMATIC if height > maximum else Gtk.PolicyType.EXTERNAL
    pane.set_policy(Gtk.PolicyType.NEVER, policy)
    pane.set_min_content_height(min(height, maximum))
    pane.get_vadjustment().set_value(0)


def set_script(widget, code):
    for language in LANGUAGES:
        widget.remove_css_class(language)
    if code in LANGUAGES:
        widget.add_css_class(code)


class Result:
    def __init__(self, window, index):
        self.window = window
        self.widget = column(4, "result")
        heading = Gtk.Box(spacing=8)
        self.symbol = Gtk.Label(css_classes=["symbol"], valign=Gtk.Align.CENTER)
        self.name = label(style="name")
        self.listen = speaker_button(window, index)
        self.reverse = icon_button("go-up", f"Use as input (Alt+{index})", self.use)
        self.copy = icon_button("edit-copy", f"Copy translation (Ctrl+{index})", self.copy_text)
        for item in self.symbol, self.name, self.listen, self.reverse, self.copy:
            heading.append(item)
        self.widget.append(heading)
        lines = self.lines = column(4)
        self.text = label(style="translation", multiline=True)
        self.reading = label(style="reading", multiline=True)
        lines.append(self.text)
        lines.append(self.reading)
        self.scroll = scroll(lines, 34, 156)
        self.widget.append(self.scroll)
        self.value = None

    def prepare(self, code):
        self.value = None
        self.name.set_label(NAMES.get(code, "Translation"))
        self.symbol.set_label(SYMBOLS.get(code, "…"))
        set_script(self.symbol, code)
        set_script(self.text, code)
        set_script(self.reading, code)
        self.text.set_label("Translating…")
        self.text.add_css_class("quiet")
        self.reading.set_label("")
        self.reading.set_visible(False)
        self.copy.set_sensitive(False)
        self.listen.set_sensitive(False)
        self.reverse.set_sensitive(False)
        self.scroll.set_min_content_height(55)

    def show(self, result):
        self.value = result
        self.text.remove_css_class("quiet")
        self.text.set_label(result.text)
        self.reading.set_label(result.reading)
        self.reading.set_visible(bool(result.reading and result.reading != result.text))
        fit_lines(self.scroll, self.lines)
        self.copy.set_sensitive(True)
        self.listen.set_sensitive(True)
        self.reverse.set_sensitive(True)

    def copy_text(self):
        if self.value:
            self.window.get_clipboard().set(self.value.text)
            self.window.notice(f"Copied {LANGUAGES[self.value.target]} translation")

    def use(self):
        if self.value:
            self.window.source = self.value.target
            self.window.fill(self.value.text, submit=True)


class UpdateWindow(Gtk.Window):
    """GTK update window sharing the same verified update flow as Tk."""

    def __init__(self, parent):
        super().__init__(title="Trio Translate updates", transient_for=parent,
                         modal=False, resizable=False, default_width=540,
                         css_classes=["trio"])
        self.parent = parent
        self.closed = False
        self.checking = False
        self.installing = False
        self.info = None
        self._last_percent = -1
        self.connect("close-request", self.on_close)
        layout = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        layout.set_margin_top(16)
        layout.set_margin_bottom(16)
        layout.set_margin_start(16)
        layout.set_margin_end(16)
        self.set_child(layout)
        layout.append(label("Trio Translate updates", "title"))
        layout.append(label("Channel: latest (GitHub main builds)", "quiet"))
        layout.append(label(f"Current version: {updater.current_label()}", "quiet"))
        self.target_label = label("Latest version: checking…", "quiet")
        layout.append(self.target_label)
        self.status_label = label("", "quiet")
        self.status_label.set_wrap(True)
        self.status_label.set_max_width_chars(62)
        layout.append(self.status_label)
        buttons = Gtk.Box(spacing=8)
        buttons.set_halign(Gtk.Align.END)
        self.check_button = Gtk.Button(label="Check again", focus_on_click=False)
        self.check_button.connect("clicked", lambda *_: self.check())
        buttons.append(self.check_button)
        self.install_button = Gtk.Button(label="Download and install update",
                                         focus_on_click=False)
        self.install_button.set_sensitive(False)
        self.install_button.connect("clicked", lambda *_: self.install())
        buttons.append(self.install_button)
        self.close_button = Gtk.Button(label="Close", focus_on_click=False)
        self.close_button.connect("clicked", lambda *_: self.close())
        buttons.append(self.close_button)
        layout.append(buttons)
        self.present()
        GLib.timeout_add(50, self._first_check)

    def _first_check(self):
        if not self.closed:
            self.check()
        return GLib.SOURCE_REMOVE

    def _status(self, text, style="quiet"):
        if self.closed:
            return
        self.status_label.set_label(text)
        self.status_label.set_css_classes([style])

    def check(self, *_args):
        if self.closed or self.checking or self.installing:
            return
        self.checking = True
        self.info = None
        self.install_button.set_sensitive(False)
        self.check_button.set_sensitive(False)
        self.target_label.set_label("Latest version: checking…")
        self._status("Checking the latest channel…")
        proxy = getattr(self.parent.config, "proxy", "")

        def work():
            try:
                info = updater.check_latest(proxy=proxy)
                error = ""
            except Exception as exc:
                info, error = None, str(exc)
            GLib.idle_add(self._checked, info, error)

        threading.Thread(target=work, name="trio-update-check", daemon=True).start()

    def _checked(self, info, error):
        if self.closed:
            return GLib.SOURCE_REMOVE
        self.checking = False
        self.check_button.set_sensitive(True)
        if error:
            self.target_label.set_label("Latest version: unavailable")
            self._status(error, "alert")
            return GLib.SOURCE_REMOVE
        self.info = info
        self.target_label.set_label(f"Latest version: {info.target_label()}")
        if not info.available:
            self._status("You have the latest build from the latest channel.")
            return GLib.SOURCE_REMOVE
        if not runtime.is_frozen():
            self._status(
                "An update is available, but one-click installation replaces an "
                "installed package. Download the installer from GitHub Releases "
                "to update this source checkout.")
            return GLib.SOURCE_REMOVE
        self._status(
            "Update available. The download is verified before it is installed. "
            "Your settings, hotkeys and user data are kept.")
        self.install_button.set_sensitive(True)
        return GLib.SOURCE_REMOVE

    def install(self, *_args):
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
        self.check_button.set_sensitive(False)
        self.install_button.set_sensitive(False)
        self.close_button.set_sensitive(False)
        self._status(f"Downloading and verifying {self.info.asset.name}…")
        proxy = getattr(self.parent.config, "proxy", "")
        info = self.info

        def progress(done, total):
            if not total or self.closed:
                return
            percent = min(100, int(done * 100 / total))
            if percent == self._last_percent:
                return
            self._last_percent = percent
            GLib.idle_add(self._progress, percent)

        def work():
            try:
                staged = updater.stage_update(info, proxy=proxy, progress=progress)
                updater.schedule_install(staged, app_pid=os.getpid())
                error = ""
            except Exception as exc:
                error = str(exc)
            GLib.idle_add(self._install_done, error)

        threading.Thread(target=work, name="trio-update-install", daemon=True).start()

    def _progress(self, percent):
        if self.closed or not self.installing:
            return GLib.SOURCE_REMOVE
        self._status(
            f"Downloading and verifying {self.info.asset.name}… {percent}%")
        return GLib.SOURCE_REMOVE

    def _install_done(self, error):
        if self.closed:
            return GLib.SOURCE_REMOVE
        if not error:
            self._status("Update verified. Restarting Trio to finish the update…",
                         "success")
            GLib.timeout_add(400, self._restart)
            return GLib.SOURCE_REMOVE
        self.installing = False
        self.check_button.set_sensitive(True)
        self.close_button.set_sensitive(True)
        if self.info and self.info.available:
            self.install_button.set_sensitive(True)
        self._status(error, "alert")
        if self.parent is not None:
            self.parent.notice(error, "alert")
        return GLib.SOURCE_REMOVE

    def _restart(self):
        if self.closed:
            return GLib.SOURCE_REMOVE
        self.closed = True
        if (self.parent is not None
                and getattr(self.parent, "update_window", None) is self):
            self.parent.update_window = None
        self.destroy()
        application = self.parent.get_application() if self.parent is not None else None
        if application is not None:
            application.quit()
        return GLib.SOURCE_REMOVE

    def on_close(self, *_args):
        if self.installing:
            return True
        self.closed = True
        if (self.parent is not None
                and getattr(self.parent, "update_window", None) is self):
            self.parent.update_window = None
        return False


class Window(Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Trio Translate", decorated=False,
                         default_width=580, resizable=False, css_classes=["trio"])
        self.source = "auto"
        self.detected = "auto"
        self.picking = False
        self.config = Settings()
        self.config_error = ""
        try:
            self.config = settings()
        except TranslationError as error:
            self.config_error = str(error)
        self.backend_buttons = {}
        self.speech_buttons = {}
        self.update_window = None
        self.speaker = Speaker(self.voice_changed)
        self.revision = 0
        self.read_id = 0
        self.preedit = ""
        self.waiting = False
        self.pending = []
        self.notice_id = 0
        self.workers = ThreadPoolExecutor(max_workers=3, thread_name_prefix="translator")
        layout = column()
        self.set_child(layout)

        handle = Gtk.WindowHandle()
        header = Gtk.Box(spacing=10, css_classes=["header"])
        logo = Gtk.Image.new_from_file(str(ROOT / "trio.svg"))
        logo.set_pixel_size(29)
        header.append(logo)
        header.append(label("Trio Translate", "title"))
        self.spinner = Gtk.Spinner()
        header.append(self.spinner)
        self.provider = Gtk.Label(label=backend_status(Settings()), css_classes=["quiet"],
                                  tooltip_text="Current translation backend and online service.")
        header.append(self.provider)
        self.update_button = Gtk.Button(
            label="Update",
            tooltip_text="Check for updates from the latest channel",
            focus_on_click=False, css_classes=["update"])
        self.update_button.connect("clicked", lambda *_: self.open_update_dialog())
        header.append(self.update_button)
        self.options = Gtk.MenuButton(tooltip_text="Translation and speech options",
                                      focus_on_click=False)
        self.options.add_css_class("options")
        self.options.set_child(Gtk.Image.new_from_icon_name("emblem-system-symbolic"))
        menu = column(6, "options-menu")
        menu.append(label("Translation", "name"))
        for code, text in BACKEND_CHOICES:
            button = Gtk.Button(label=text)
            button.add_css_class("option")
            button.connect("clicked", lambda _button, value=code: self.choose_backend(value))
            self.backend_buttons[code] = button
            menu.append(button)
        menu.append(Gtk.Separator(css_classes=["divider"]))
        menu.append(label("Speech", "name"))
        for code, text in SPEECH_CHOICES:
            button = Gtk.Button(label=text)
            button.add_css_class("option")
            button.connect("clicked", lambda _button, value=code: self.choose_speech(value))
            self.speech_buttons[code] = button
            menu.append(button)
        self.options.set_popover(Gtk.Popover(child=menu, has_arrow=False))
        header.append(self.options)
        close = icon_button("window-close", "Close (Esc)", self.close)
        close.add_css_class("close")
        header.append(close)
        handle.set_child(header)
        layout.append(handle)

        body = column(12, "body")
        layout.append(body)
        hero = column(9, "hero")
        body.append(hero)
        tools = Gtk.Box(spacing=4)
        self.language = Gtk.MenuButton(always_show_arrow=True, css_classes=["language"],
                                      tooltip_text="Choose the source language (Alt+L)")
        choices = column(2)
        for code, name in [("auto", "Detect automatically"), ("en", "English"),
                           ("ja", "Japanese  日本語"), ("zh-CN", "Chinese  简体中文")]:
            choice = Gtk.Button(child=label(name))
            choice.connect("clicked", lambda _button, lang=code: self.choose(lang))
            choices.append(choice)
        self.language.set_popover(Gtk.Popover(child=choices, has_arrow=False))
        self.language.get_popover().connect("closed", lambda *_: GLib.idle_add(self.focus_editor))
        tools.append(self.language)
        tools.append(Gtk.Box(hexpand=True))
        self.input_speaker = speaker_button(self, 0)
        tools.append(self.input_speaker)
        tools.append(icon_button("camera-photo", "Translate a screen region (Super+Shift+S)",
                                 self.capture))
        tools.append(icon_button("edit-paste", "Replace input with clipboard text", self.paste))
        self.clear_button = icon_button("edit-clear", "Clear input (Ctrl+L)", self.clear)
        tools.append(self.clear_button)
        hero.append(tools)

        self.editor = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, accepts_tab=False,
                                   css_classes=["editor"], pixels_below_lines=2)
        self.buffer = self.editor.get_buffer()
        self.editor.connect("preedit-changed", self.on_preedit)
        self.input_pane = scroll(self.editor, 50, 105)
        overlay = Gtk.Overlay(child=self.input_pane)
        self.placeholder = label("Type or paste text here…", "placeholder")
        self.placeholder.set_can_target(False)
        self.placeholder.set_valign(Gtk.Align.START)
        overlay.add_overlay(self.placeholder)
        hero.append(overlay)
        self.pronunciation = label(style="reading", multiline=True)
        self.pronunciation_box = scroll(self.pronunciation, 22, 62)
        hero.append(self.pronunciation_box)
        actions = Gtk.Box(spacing=8)
        self.note = label(style="quiet")
        self.note.set_wrap(True)
        self.note.set_max_width_chars(38)
        actions.append(self.note)
        self.submit = Gtk.Button(label="Translate  ↵", css_classes=["action"], focus_on_click=False)
        self.submit.connect("clicked", lambda *_: self.start())
        actions.append(self.submit)
        hero.append(actions)

        self.results = column(0, "results")
        self.rows = [Result(self, 1), Result(self, 2)]
        self.speakers = [self.input_speaker, *(row.listen for row in self.rows)]
        self.results.append(self.rows[0].widget)
        self.results.append(Gtk.Separator(css_classes=["divider"]))
        self.results.append(self.rows[1].widget)
        body.append(self.results)

        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self.on_key)
        self.add_controller(keys)
        self.buffer.connect("changed", self.edited)
        self.connect("close-request", self.dismiss)
        self.connect_after("map", self.identify_surface)
        self.connect("notify::is-active", self.activated)
        self.get_clipboard().connect("changed", self.ownership_changed)
        self.apply_config_ui()
        self.edited()
        startup_errors = [error for error in (
            self.config_error, updater.consume_update_failure()) if error]
        self._pending_startup_error = " ".join(startup_errors)
        if startup_errors:
            self.notice(self._pending_startup_error, "alert")

    def identify_surface(self, *_):
        surface = self.get_surface()
        if GdkWayland is not None and isinstance(surface, GdkWayland.WaylandToplevel):
            surface.set_application_id(APP_ID)

    def text(self):
        return self.buffer.get_text(*self.buffer.get_bounds(), False).strip()

    def invoke(self):
        """Show the existing translator without clearing the current input."""
        if self.picking:
            return
        self.waiting = False
        self.read_id += 1
        self.present()
        self.editor.grab_focus()

    def open_update_dialog(self):
        if self.update_window is not None and not self.update_window.closed:
            self.update_window.present()
            return
        self.update_window = UpdateWindow(self)

    def open(self, selection):
        if self.picking:
            return
        self.clear()
        try:
            self.config = settings()
            self.config_error = ""
        except TranslationError as error:
            self.config_error = str(error)
            self.notice(str(error), "alert")
        self.apply_config_ui()
        if self._pending_startup_error:
            self.notice(self._pending_startup_error, "alert")
            self._pending_startup_error = ""
        self.waiting = selection
        self.present()
        self.editor.grab_focus()
        self.activated()

    def activated(self, *_):
        # Wayland delivers the primary selection only to the focused surface.
        if self.waiting and self.is_active():
            self.waiting = False
            GLib.timeout_add(65, self.read_selection, self.read_id)

    def primary_clipboard(self):
        getter = getattr(self.get_display(), "get_primary_clipboard", None)
        return getter() if getter else None

    def read_selection(self, read_id):
        if read_id == self.read_id and self.is_active():
            clipboard = self.primary_clipboard()
            if clipboard is None:
                if not self.get_clipboard().is_local():
                    self.notice("Primary selection is only available on Linux Wayland. "
                                "Press Ctrl+V to paste.", "alert")
            else:
                self.read_from(clipboard, True)
        return GLib.SOURCE_REMOVE

    def paste(self):
        self.read_from(self.get_clipboard(), False)

    def capture(self):
        if self.picking:
            return
        self.picking = True
        self.speaker.stop()
        self.waiting = False
        self.read_id += 1
        restore = self.get_visible()
        self.set_visible(False)
        # Keep the current input intact until the user completes the selection.
        job = self.workers.submit(grab_region)
        job.add_done_callback(lambda done: GLib.idle_add(self.grabbed, restore, done))

    def grabbed(self, restore, job):
        self.picking = False
        try:
            png = job.result()
        except CaptureError as error:
            self.present()
            self.notice(str(error), "alert")
            return GLib.SOURCE_REMOVE
        if png is None:
            if restore:
                self.present()
                self.editor.grab_focus()
            elif not self.get_clipboard().is_local():
                self.get_application().quit()
            return GLib.SOURCE_REMOVE
        self.open(False)
        self.spinner.start()
        self.notice("Reading text on this device…", "quiet")
        request = self.read_id
        work = self.workers.submit(recognize, png)
        work.add_done_callback(lambda done: GLib.idle_add(self.recognized, request, done))
        return GLib.SOURCE_REMOVE

    def recognized(self, request, job):
        if request != self.read_id or not self.get_visible():
            return GLib.SOURCE_REMOVE
        self.spinner.stop()
        try:
            self.fill(job.result(), submit=True)
        except CaptureError as error:
            self.notice(str(error), "alert")
        return GLib.SOURCE_REMOVE

    def listen(self, index):
        if not self.speakers[index].get_sensitive():
            return
        if index == 0:
            bounds = self.buffer.get_selection_bounds() or self.buffer.get_bounds()
            text = self.buffer.get_text(*bounds, False).strip()
            language = self.detected
            if language == "auto":
                language = source_hint(self.text())
                if language == "auto":
                    language = han_hint(self.text())
        else:
            row = self.rows[index - 1]
            language = row.value.target
            text = row.value.text
            selected, start, end = row.text.get_selection_bounds()
            if selected:
                text = text[start:end].strip()
        self.speaker.toggle(index, language, text)

    def voice_changed(self, active, state, error):
        for i, button in enumerate(self.speakers):
            button.remove_css_class("loading")
            button.remove_css_class("playing")
            if active == i:
                button.add_css_class(state)
                button.set_icon_name("media-playback-stop-symbolic")
                button.set_tooltip_text(f"Stop pronunciation (F{i + 1})")
            else:
                button.set_icon_name("audio-volume-high-symbolic")
                target = "input" if i == 0 else f"result {i}"
                button.set_tooltip_text(f"Listen to {target} (F{i + 1})")
        if error:
            self.notice(error, "alert")

    def read_from(self, clipboard, automatic):
        self.read_id += 1
        request = self.read_id

        def ready(clip, task):
            try:
                raw = clip.read_text_finish(task)
            except GLib.Error:
                raw = None
            if request != self.read_id or not self.get_visible():
                return  # The user already started typing or dismissed the window.
            if raw and raw.strip():
                self.fill(raw.strip(), submit=automatic)
            elif not automatic:
                self.notice("No text on the clipboard.", "alert")
            elif automatic:
                self.notice("No selected text found. Select text in another app, "
                            "or press Ctrl+V to paste.", "alert")

        clipboard.read_text_async(None, ready)

    def dismiss(self, *_):
        if (self.update_window is not None
                and self.update_window.installing):
            self.notice("Update in progress. Wait for the update to finish.",
                        "alert")
            return True
        self.set_visible(False)
        self.clear()
        # On Wayland the owner has to remain alive to serve a subsequent paste.
        if not self.get_clipboard().is_local():
            self.get_application().quit()
        return True

    def ownership_changed(self, clipboard):
        if not self.picking and not self.get_visible() and not clipboard.is_local():
            self.get_application().quit()

    def on_preedit(self, _view, text):
        self.preedit = text
        if text:
            self.waiting = False
            self.read_id += 1
        self.placeholder.set_visible(not text and self.buffer.get_char_count() == 0)

    def on_key(self, _keys, key, _keycode, state):
        if self.preedit or self.language.get_active():
            return False
        mods = state & Gtk.accelerator_get_default_mod_mask()
        if key == Gdk.KEY_Escape:
            self.close()
        elif not mods and key in SPEAK_KEYS:
            self.listen(SPEAK_KEYS.index(key))
        elif key in KEY_ENTER and (mods == Gdk.ModifierType.CONTROL_MASK or
                                    (not mods and self.editor.has_focus())):
            self.start()
        elif mods == Gdk.ModifierType.ALT_MASK and key == Gdk.KEY_l:
            self.language.popup()
        elif mods == Gdk.ModifierType.CONTROL_MASK and key == Gdk.KEY_l:
            self.clear()
        elif mods in (Gdk.ModifierType.CONTROL_MASK, Gdk.ModifierType.ALT_MASK) and key in (Gdk.KEY_1, Gdk.KEY_2):
            row = self.rows[key - Gdk.KEY_1]
            if mods == Gdk.ModifierType.CONTROL_MASK:
                row.copy_text()
            else:
                row.use()
        else:
            return False
        return True

    def focus_editor(self):
        if self.get_visible():
            self.editor.grab_focus()
        return GLib.SOURCE_REMOVE

    def choose(self, code):
        self.language.popdown()
        self.source = code
        self.edited()
        self.editor.grab_focus()
        if self.text():
            self.start()

    def clear(self):
        self.source = "auto"
        self.fill("")

    def fill(self, text, submit=False):
        self.buffer.set_text(text)
        self.buffer.place_cursor(self.buffer.get_end_iter())
        self.input_pane.get_vadjustment().set_value(0)
        self.editor.grab_focus()
        if not text:
            self.edited()
        if submit:
            self.start()

    def update_source(self, code):
        self.detected = code
        auto = self.source == "auto"
        name = "Detect language" if code == "auto" else ("Auto · " if auto else "") + LANGUAGES[code]
        self.language.set_label(name)
        set_script(self.editor, code)
        set_script(self.pronunciation, code)

    def notice(self, text, style="success"):
        if self.notice_id:
            GLib.source_remove(self.notice_id)
            self.notice_id = 0
        self.note.set_css_classes([style])
        self.note.set_label(text)
        if style == "success":
            def reset():
                self.notice_id = 0
                self.hint()
                return GLib.SOURCE_REMOVE
            self.notice_id = GLib.timeout_add(1800, reset)

    def apply_config_ui(self):
        self.provider.set_label(backend_status(self.config))
        self.provider.set_tooltip_text(
            "Translation backend: " +
            BACKEND_LABEL_BY_CODE.get(self.config.backend, self.config.backend))
        for code, text in BACKEND_CHOICES:
            self.backend_buttons[code].set_label(
                ("✓ " if self.config.backend == code else "   ") + text)
        for code, text in SPEECH_CHOICES:
            self.speech_buttons[code].set_label(
                ("✓ " if self.config.speech == code else "   ") + text)

    def choose_backend(self, code):
        self.options.popdown()
        try:
            self.config = update_setting("backend", code)
        except TranslationError as error:
            self.notice(str(error), "alert")
            return
        self.apply_config_ui()
        self.notice(f"Translation backend: {BACKEND_LABEL_BY_CODE[code]}", "quiet")
        self.focus_editor()
        if self.text():
            self.start()

    def choose_speech(self, code):
        self.options.popdown()
        try:
            self.config = update_setting("speech", code)
        except TranslationError as error:
            self.notice(str(error), "alert")
            return
        self.apply_config_ui()
        self.notice(f"Speech: {SPEECH_LABEL_BY_CODE[code]}", "quiet")
        self.focus_editor()

    def hint(self):
        if self.source == "auto" and source_hint(self.text()) == "auto":
            self.notice("Shared characters? Choose the source above.", "quiet")
        elif self.results.get_visible() and all(row.value for row in self.rows):
            self.notice("Alt+1 or Alt+2 to translate a result", "quiet")
        else:
            self.notice("Shift+Enter for a new line", "quiet")

    def cancel(self):
        self.speaker.reset()
        self.revision += 1
        for job in self.pending:
            job.cancel()
        self.pending = []
        self.spinner.stop()
        self.results.set_visible(False)
        for row in self.rows:
            row.prepare(None)
        self.pronunciation.set_label("")
        self.pronunciation_box.set_visible(False)

    def edited(self, *_):
        self.waiting = False
        self.read_id += 1
        self.cancel()
        text = self.text()
        self.update_source(self.source)
        self.placeholder.set_visible(self.buffer.get_char_count() == 0 and not self.preedit)
        self.clear_button.set_sensitive(bool(self.buffer.get_char_count()))
        self.submit.set_sensitive(0 < len(text) <= LIMIT)
        self.input_speaker.set_sensitive(bool(text))
        if len(text) > LIMIT:
            self.notice(f"{len(text):,} characters. Shorten to {LIMIT:,} or fewer.", "alert")
        else:
            self.hint()

    def start(self):
        if not self.submit.get_sensitive():
            return
        self.cancel()
        self.hint()
        try:
            self.config = settings()
            self.apply_config_ui()
        except TranslationError as error:
            self.notice(str(error), "alert")
            return
        text = self.text()
        source = source_hint(text) if self.source == "auto" else self.source
        source = request_source(text, source, self.config)
        self.update_source(source)
        self.submit.set_sensitive(False)
        self.spinner.start()
        self.results.set_visible(True)
        if source == "auto":
            # Both possible sources need English. Use its response to decide
            # whether the second target should be Japanese or Chinese.
            self.request(0, source, "en")
        else:
            for index, target in enumerate(targets(source)):
                self.request(index, source, target)

    def request(self, index, source, target):
        self.rows[index].prepare(target)
        revision = self.revision
        job = self.workers.submit(translate, self.text(), source, target, self.config)
        self.pending.append(job)
        job.add_done_callback(
            lambda future: GLib.idle_add(self.finish, revision, index, source, future)
        )

    def finish(self, revision, index, source, job):
        if revision != self.revision:
            return GLib.SOURCE_REMOVE
        self.pending.remove(job)
        try:
            result = job.result()
        except TranslationError as error:
            self.rows[index].text.set_label("Unavailable")
            self.notice(str(error), "alert")
            if source == "auto":
                self.results.set_visible(False)
        else:
            self.rows[index].show(result)
            services = dict.fromkeys(row.value.provider for row in self.rows if row.value)
            self.provider.set_label(" + ".join(services))
            if result.source_reading and result.source_reading != self.text():
                self.pronunciation.set_label(result.source_reading)
                self.pronunciation_box.set_visible(True)
                fit_lines(self.pronunciation_box, self.pronunciation)
            if source == "auto":
                self.update_source(result.source)
                self.request(1, result.source, targets(result.source)[1])
        if not self.pending:
            self.spinner.stop()
            self.submit.set_sensitive(True)
            if all(row.value for row in self.rows):
                if any(getattr(row.value, "fallback", False) for row in self.rows):
                    used = dict.fromkeys(row.value.provider for row in self.rows if row.value)
                    self.notice("Online translation failed; using local " +
                                " + ".join(used) + ".", "quiet")
                else:
                    self.hint()
            elif not any(row.value for row in self.rows):
                self.results.set_visible(False)
        return GLib.SOURCE_REMOVE


class Application(Gtk.Application):
    def __init__(self):
        # An older hidden instance may still be serving a copy to the clipboard.
        # Keep the Wayland app ID stable while versioning the command channel.
        super().__init__(application_id=APP_ID + ".v2", flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.window = None
        self.instance = None

    def do_startup(self):
        Gtk.Application.do_startup(self)
        css = Gtk.CssProvider()
        css.load_from_path(str(ROOT / "style.css"))
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

    def do_shutdown(self):
        if self.window is not None and self.window.update_window is not None:
            self.window.update_window.closed = True
        if self.instance is not None:
            try:
                self.instance.close()
            except Exception:
                pass
            self.instance = None
        Gtk.Application.do_shutdown(self)

    def start_instance(self):
        if self.instance is not None:
            return True
        server = instance.SingleInstance("app")
        if not server.start(
                lambda action: GLib.idle_add(self.forwarded_action, action)):
            return False
        self.instance = server
        return True

    def forwarded_action(self, action):
        if self.window is None:
            self.window = Window(self)
        if action == "invoke":
            self.window.invoke()
        elif action == "selection":
            self.window.open(True)
        elif action == "screenshot":
            self.window.capture()
        return GLib.SOURCE_REMOVE

    def do_command_line(self, command):
        args = command.get_arguments()
        explicit = actions.action_from_args(args)
        action = explicit or "invoke"
        if not self.start_instance():
            instance.send_action(action)
            GLib.idle_add(self.quit)
            return 0
        fresh = self.window is None
        if fresh:
            self.window = Window(self)
        if "--screen" in args:
            self.window.capture()
        elif "--selection" in args:
            self.window.open(True)
        elif explicit == "invoke" or not fresh:
            self.window.invoke()
        else:
            self.window.open(False)
        return 0


if __name__ == "__main__":
    GLib.set_application_name("Trio Translate")
    argv = sys.argv[1:]
    requested_action = actions.action_from_args(argv) or "invoke"
    if instance.send_action(requested_action):
        raise SystemExit(0)
    raise SystemExit(Application().run(sys.argv))
