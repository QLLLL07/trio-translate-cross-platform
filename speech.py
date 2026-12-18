"""Cancellable, on-demand pronunciation for GTK and Tk front ends."""

import asyncio
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
from threading import Lock, Thread

try:
    from gi.repository import Gio, GLib
except ImportError:  # PyGObject is optional for the Windows/macOS front end.
    Gio = None
    GLib = None

VOICES = {
    "en": "en-US-JennyNeural",
    "ja": "ja-JP-NanamiNeural",
    "zh-CN": "zh-CN-XiaoxiaoNeural",
}
PLAYER = ["ffplay", "-nodisp", "-autoexit", "-loglevel", "error", "-f", "mp3", "pipe:0"]
PLAYER_TIMEOUT = 360
TOOLS = Path(__file__).resolve().parent / ".tools"


async def synthesize(text, language, proxy):
    import edge_tts

    request = edge_tts.Communicate(text, VOICES[language], proxy=proxy or None,
                                   connect_timeout=8, receive_timeout=15, max_retries=1)
    return b"".join([part["data"] async for part in request.stream() if part["type"] == "audio"])


def tts_proxy():
    """Return the TTS proxy, with TRIO_TTS_PROXY as an explicit override."""
    override = os.getenv("TRIO_TTS_PROXY")
    if override is not None:
        return override
    try:
        from translator import settings
        return settings().proxy
    except Exception:
        # Translation settings are validated separately; do not crash a voice
        # request because of a malformed optional settings file.
        return ""


class Speaker:
    """One active request or player. Retain at most one recording per visible row."""

    def __init__(self, changed):
        self.changed = changed
        self.process = None
        self.active = None
        self.cache = {}

    def stop(self, error=None):
        if self.process is not None:
            self.process.force_exit()
            self.process = None
        if self.active is not None:
            self.active = None
            self.changed(None, "idle", error)

    def reset(self):
        self.stop()
        self.cache.clear()

    def toggle(self, row, language, text):
        same = self.active == row
        self.stop()
        if same or not text.strip():
            return
        self.active = row
        key = (language, text)
        cached = self.cache.get(row)
        if cached and cached[0] == key:
            self.play(cached[1])
        else:
            self.changed(row, "loading", None)
            cmd = [sys.executable, str(Path(__file__).resolve()), language]
            self.run(cmd, GLib.Bytes.new(text.encode()), key)

    def play(self, audio):
        self.changed(self.active, "playing", None)
        self.run(PLAYER, audio, None)

    def run(self, command, data, key):
        if Gio is None or GLib is None:
            self.stop("GTK speech playback is unavailable on this system.")
            return
        flags = Gio.SubprocessFlags
        try:
            self.process = Gio.Subprocess.new(command, flags.STDIN_PIPE | flags.STDOUT_PIPE |
                                              flags.STDERR_SILENCE)
            self.process.communicate_async(data, None, self.finished, key)
        except GLib.Error:
            self.stop("Couldn’t start the speech helper or audio player.")

    def finished(self, process, task, key):
        try:
            ok, audio, _ = process.communicate_finish(task)
            ok = ok and process.get_successful()
        except GLib.Error:
            ok = False
        if self.process is not process:
            return  # Cancelled, or another button has already started.
        self.process = None
        if key is None:
            self.stop(None if ok else "Couldn’t play audio. Check the audio output.")
        elif not ok or not audio.get_size():
            self.stop("Couldn’t load pronunciation. Check your connection and proxy.")
        else:
            self.cache[self.active] = (key, audio)
            self.play(audio)


def _split_command(configured):
    """Split a user-configured player command without mangling Windows paths."""
    if sys.platform == "win32":
        parts = shlex.split(configured, posix=False)
        cleaned = []
        for part in parts:
            if len(part) >= 2 and part[0] == part[-1] and part[0] in "\"'":
                part = part[1:-1]
            cleaned.append(part)
        return cleaned
    return shlex.split(configured)


def _player_path(name):
    found = shutil.which(name)
    if found:
        return found
    suffix = ".exe" if sys.platform == "win32" else ""
    local = TOOLS / (name + suffix)
    if local.is_file() and os.access(local, os.X_OK):
        return str(local)
    return None


def _player_hint():
    if sys.platform == "win32":
        return ("Install FFmpeg and put ffplay.exe on PATH, or set TRIO_AUDIO_PLAYER "
                "to the player command.")
    if sys.platform == "darwin":
        return ("Install FFmpeg with ffplay (for example brew install ffmpeg), or set "
                "TRIO_AUDIO_PLAYER to another MP3 player command.")
    return "Install FFmpeg and make ffplay available, or set TRIO_AUDIO_PLAYER."


def _player_command(platform=None):
    """Return (command, needs_filename) for an MP3 player, if one is installed.

    ffplay reads MP3 data from stdin.  afplay and other file-based players need
    a temporary filename.  TRIO_AUDIO_PLAYER overrides automatic selection.
    """
    platform = platform or sys.platform
    configured = os.getenv("TRIO_AUDIO_PLAYER")
    if configured:
        command = _split_command(configured)
        if not command:
            return None, False
        name = Path(command[0]).name.lower()
        return command, name.startswith("afplay")
    if platform == "darwin":
        afplay = _player_path("afplay")
        if afplay:
            return [afplay], True
    ffplay = _player_path("ffplay")
    if ffplay:
        return [ffplay, "-nodisp", "-autoexit", "-loglevel", "error",
                "-f", "mp3", "pipe:0"], False
    if platform != "darwin":
        afplay = _player_path("afplay")
        if afplay:
            return [afplay], True
    return None, False


class TkSpeaker:
    """Cancellable speech helper that does not require PyGObject."""

    def __init__(self, changed, dispatch=None):
        self.changed = changed
        self.dispatch = dispatch or (lambda callback: callback())
        self.process = None
        self.active = None
        self.cache = {}
        self._token = None
        self._lock = Lock()

    def _notify(self, active, state, error=None):
        self.dispatch(lambda: self.changed(active, state, error))

    def stop(self, error=None):
        with self._lock:
            token, process = self._token, self.process
            self._token = None
            self.process = None
            active = self.active
            self.active = None
        if process is not None:
            try:
                process.terminate()
            except OSError:
                pass
        if active is not None:
            self._notify(None, "idle", error)
        return token

    def reset(self):
        self.stop()
        self.cache.clear()

    def toggle(self, row, language, text):
        same = self.active == row
        self.stop()
        if same or not text.strip():
            return
        key = (language, text)
        with self._lock:
            self.active = row
            token = object()
            self._token = token
        cached = self.cache.get(row)
        if cached and cached[0] == key:
            self._play(cached[1], token)
            return
        self._notify(row, "loading")
        Thread(target=self._load, args=(token, row, language, text, key), daemon=True).start()

    def _current(self, token):
        with self._lock:
            return self._token is token and self.active is not None

    def _load(self, token, row, language, text, key):
        try:
            audio = asyncio.run(synthesize(text, language, tts_proxy()))
        except Exception:
            if self._current(token):
                self.stop("Couldn’t load pronunciation. Check your connection and proxy.")
            return
        if not audio:
            if self._current(token):
                self.stop("Couldn’t load pronunciation. Check your connection and proxy.")
            return
        if self._current(token):
            self.cache[row] = (key, audio)
            self._play(audio, token)

    def _play(self, audio, token):
        command, filename_mode = _player_command()
        if not command:
            self.stop(_player_hint())
            return
        with self._lock:
            active = self.active
        if not self._current(token):
            return
        self._notify(active, "playing")
        path = None
        process = None
        popen_options = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
        if sys.platform == "win32":
            popen_options["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            if filename_mode:
                with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as output:
                    path = output.name
                    output.write(audio)
                process = subprocess.Popen([*command, path], **popen_options)
                stdin_data = None
            else:
                process = subprocess.Popen(command, stdin=subprocess.PIPE, **popen_options)
                stdin_data = audio
        except (OSError, subprocess.SubprocessError):
            if process is not None:
                try:
                    process.kill()
                except OSError:
                    pass
            if path:
                Path(path).unlink(missing_ok=True)
            self.stop("Couldn’t start the audio player. " + _player_hint())
            return
        with self._lock:
            if self._token is not token:
                try:
                    process.terminate()
                except OSError:
                    pass
                if path:
                    Path(path).unlink(missing_ok=True)
                return
            self.process = process
        Thread(target=self._wait_player, args=(process, token, path, stdin_data),
               daemon=True).start()

    def _wait_player(self, process, token, path, audio=None):
        if audio is not None and process.stdin is not None:
            try:
                process.stdin.write(audio)
                process.stdin.close()
            except (BrokenPipeError, OSError, ValueError):
                pass
        timed_out = False
        try:
            ok = process.wait(timeout=PLAYER_TIMEOUT)
        except subprocess.TimeoutExpired:
            timed_out = True
            ok = 1
            try:
                process.kill()
                process.wait(timeout=5)
            except (OSError, subprocess.SubprocessError):
                pass
        except (OSError, subprocess.SubprocessError):
            ok = 1
        if path:
            Path(path).unlink(missing_ok=True)
        with self._lock:
            if self._token is not token or self.process is not process:
                return
        if timed_out:
            error = "Audio playback timed out. Check the audio player."
        else:
            error = None if ok == 0 else "Couldn’t play audio. Check the audio output."
        self.stop(error)


if __name__ == "__main__":
    import asyncio

    # This process can be stopped immediately while the network is still busy.
    phrase = sys.stdin.buffer.read().decode("utf-8")
    if not phrase.strip():
        raise SystemExit(1)
    sys.stdout.buffer.write(asyncio.run(synthesize(phrase, sys.argv[1], tts_proxy())))
