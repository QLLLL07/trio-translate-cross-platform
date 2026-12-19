"""Cancellable, on-demand pronunciation for GTK and Tk front ends."""

import asyncio
import base64
from dataclasses import dataclass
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

from platforms import tools_dir

VOICES = {
    "en": "en-US-JennyNeural",
    "ja": "ja-JP-NanamiNeural",
    "zh-CN": "zh-CN-XiaoxiaoNeural",
}
PLAYER = ["ffplay", "-nodisp", "-autoexit", "-loglevel", "error", "-f", "mp3", "pipe:0"]
PLAYER_TIMEOUT = 360
TOOLS = tools_dir()
LOCAL_SPEECH = object()
SPEECH_MODES = ("auto", "local", "online", "off")


@dataclass(frozen=True)
class LocalVoice:
    id: str
    label: str
    command: tuple


@dataclass(frozen=True)
class SpeechPlan:
    kind: str
    voice: LocalVoice = None
    message: str = ""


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


def speech_mode(config=None):
    """Return the selected speech mode without crashing on bad settings."""
    if config is not None and config.speech in SPEECH_MODES:
        return config.speech
    try:
        from translator import settings
        mode = settings().speech
    except Exception:
        return "auto"
    return mode if mode in SPEECH_MODES else "auto"


def discover_local_voice(platform=None, which=None):
    """Find a native/system speech command, preferring offline tools."""
    platform = platform or sys.platform
    which = which or shutil.which
    if platform == "darwin":
        found = which("say")
        if not found and Path("/usr/bin/say").is_file():
            found = "/usr/bin/say"
        if found:
            return LocalVoice("say", "macOS say", (str(found),))
    elif platform == "win32":
        found = which("powershell") or which("powershell.exe")
        if not found:
            system_root = os.getenv("SystemRoot", r"C:\Windows")
            candidate = Path(system_root) / "System32/WindowsPowerShell/v1.0/powershell.exe"
            if candidate.is_file():
                found = str(candidate)
        if found:
            return LocalVoice("sapi", "Windows Speech (SAPI)", (str(found),))
    else:
        found = which("espeak-ng") or which("espeak")
        if found:
            name = Path(str(found)).name.lower()
            if "espeak-ng" in name:
                return LocalVoice("espeak-ng", "espeak-ng", (str(found),))
            return LocalVoice("espeak", "espeak", (str(found),))
    return None


def local_speech_hint(platform=None):
    platform = platform or sys.platform
    if platform == "darwin":
        return ("macOS say is not available. Check /usr/bin/say, or choose "
                "Online speech or Off in options.")
    if platform == "win32":
        return ("Windows PowerShell speech (SAPI) is not available. Check that "
                "powershell.exe is installed, or choose Online speech or Off.")
    return ("No local speech command found. Install espeak-ng or espeak "
            "(for example `sudo apt install espeak-ng`), or choose Online speech or Off.")


def _espeak_voice(voice, language):
    override = os.getenv("TRIO_ESPEAK_VOICE")
    if override:
        return override
    if voice.id == "espeak-ng":
        return {"en": "en", "ja": "ja", "zh-CN": "cmn"}.get(language, "en")
    return {"en": "en", "ja": "ja", "zh-CN": "zh"}.get(language, "en")


def local_speech_command(voice, text, language):
    """Return (command, stdin_bytes_or_None) for a native speech command."""
    if voice.id == "say":
        return [*voice.command, "--", text], None
    if voice.id == "sapi":
        encoded = base64.b64encode(text.encode("utf-8")).decode("ascii")
        script = (
            "$ErrorActionPreference='Stop'; "
            "Add-Type -AssemblyName System.Speech; "
            f"$text=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{encoded}')); "
            "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer; $s.Speak($text)"
        )
        return [*voice.command, "-NoProfile", "-NonInteractive", "-Command", script], None
    return [*voice.command, "-v", _espeak_voice(voice, language), "--stdin"], text.encode("utf-8")


def speech_plan(mode=None, platform=None, voice=None, config=None):
    """Choose a local or online speech path for the selected mode."""
    if mode is None:
        mode = speech_mode(config)
    if mode not in SPEECH_MODES:
        mode = "auto"
    if mode == "off":
        return SpeechPlan("off", message="Speech is off. Choose a speech backend in options.")
    if voice is None and mode in ("auto", "local"):
        voice = discover_local_voice(platform)
    if mode == "local":
        if voice is not None:
            return SpeechPlan("local", voice=voice)
        return SpeechPlan("error", message=local_speech_hint(platform))
    if mode == "online":
        return SpeechPlan("online")
    if voice is not None:
        return SpeechPlan("local", voice=voice)
    return SpeechPlan("online")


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
        try:
            plan = speech_plan()
        except Exception:
            self.changed(None, "idle", "Couldn’t choose a speech backend.")
            return
        if plan.kind in ("off", "error"):
            self.changed(None, "idle", plan.message)
            return
        self.active = row
        key = (language, text)
        if plan.kind == "local":
            self.changed(row, "playing", None)
            try:
                command, data = local_speech_command(plan.voice, text, language)
            except Exception:
                self.stop("Couldn’t start local speech. " + local_speech_hint())
                return
            self.run(command, GLib.Bytes.new(data) if data is not None else None,
                     LOCAL_SPEECH)
            return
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
            subprocess_flags = flags.STDOUT_PIPE | flags.STDERR_SILENCE
            if data is not None:
                subprocess_flags |= flags.STDIN_PIPE
            self.process = Gio.Subprocess.new(command, subprocess_flags)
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
        if key is LOCAL_SPEECH:
            self.stop(None if ok else
                      "Couldn’t play local speech. Check the system voice and audio output.")
        elif key is None:
            self.stop(None if ok else "Couldn’t play audio. Check the audio output.")
        elif not ok or not audio.get_size():
            self.stop("Couldn’t load online speech (Edge TTS). Check your connection "
                      "and proxy, or choose Local speech.")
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
                "to the player command. You can also choose Local speech in options.")
    if sys.platform == "darwin":
        return ("Install FFmpeg with ffplay (for example brew install ffmpeg), or set "
                "TRIO_AUDIO_PLAYER to another MP3 player command. You can also choose "
                "Local speech in options.")
    return ("Install FFmpeg and make ffplay available, set TRIO_AUDIO_PLAYER, or "
            "choose Local speech in options.")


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
        try:
            plan = speech_plan()
        except Exception:
            self._notify(None, "idle", "Couldn’t choose a speech backend.")
            return
        if plan.kind in ("off", "error"):
            self._notify(None, "idle", plan.message)
            return
        key = (language, text)
        with self._lock:
            self.active = row
            token = object()
            self._token = token
        if plan.kind == "local":
            self._start_local(plan.voice, token, row, language, text)
            return
        cached = self.cache.get(row)
        if cached and cached[0] == key:
            self._play(cached[1], token)
            return
        self._notify(row, "loading")
        Thread(target=self._load, args=(token, row, language, text, key), daemon=True).start()

    def _start_local(self, voice, token, row, language, text):
        try:
            command, data = local_speech_command(voice, text, language)
        except Exception:
            if self._current(token):
                self.stop("Couldn’t start local speech. " + local_speech_hint())
            return
        if not self._current(token):
            return
        self._notify(row, "playing")
        popen_options = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
        if data is not None:
            popen_options["stdin"] = subprocess.PIPE
        if sys.platform == "win32":
            popen_options["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            process = subprocess.Popen(command, **popen_options)
        except (OSError, subprocess.SubprocessError):
            if self._current(token):
                self.stop("Couldn’t start local speech. " + local_speech_hint())
            return
        with self._lock:
            if self._token is not token:
                try:
                    process.terminate()
                except OSError:
                    pass
                return
            self.process = process
        Thread(target=self._wait_local, args=(process, token, data), daemon=True).start()

    def _wait_local(self, process, token, data=None):
        if data is not None and process.stdin is not None:
            try:
                process.stdin.write(data)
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
        with self._lock:
            if self._token is not token or self.process is not process:
                return
        if timed_out:
            error = "Local speech timed out. Check the system speech command."
        else:
            error = (None if ok == 0 else
                     "Couldn’t play local speech. Check the system voice and audio output.")
        self.stop(error)

    def _current(self, token):
        with self._lock:
            return self._token is token and self.active is not None

    def _load(self, token, row, language, text, key):
        try:
            audio = asyncio.run(synthesize(text, language, tts_proxy()))
        except ImportError:
            if self._current(token):
                self.stop("Online speech needs the optional edge-tts package. "
                          "Install the Online speech feature in Trio's optional-feature "
                          "installer (packaged builds), or run `pip install edge-tts` in "
                          "a source checkout, or choose Local speech.")
            return
        except Exception:
            if self._current(token):
                self.stop("Couldn’t load online speech (Edge TTS). Check your connection "
                          "and proxy, or choose Local speech.")
            return
        if not audio:
            if self._current(token):
                self.stop("Couldn’t load online speech (Edge TTS). Check your connection "
                          "and proxy, or choose Local speech.")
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
