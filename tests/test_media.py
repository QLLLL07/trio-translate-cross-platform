"""Offline media tests: synthetic PNG data, mocked capture tools and mocked audio.

Real OCR model tests are opt-in with TRIO_RUN_OCR_TESTS=1 so the regular suite
does not require Linux fonts, model files, GI, a display server, network or
real audio.
"""

import asyncio
from io import BytesIO
import os
from pathlib import Path
import subprocess
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import capture
import install
import speech
import translator

PNG = b"\x89PNG\r\n\x1a\n" + b"fake-png-body"
NIRI_ENV = {
    "NIRI_SOCKET": "/run/user/1000/niri.sock",
    "XDG_SESSION_TYPE": "wayland",
    "XDG_CURRENT_DESKTOP": "niri",
    "WAYLAND_DISPLAY": "wayland-1",
    "DISPLAY": ":1",
}


class FakeBytes:
    def __init__(self, data):
        self.data = data

    def get_size(self):
        return len(self.data)


class FakeGLib:
    class Bytes:
        @staticmethod
        def new(data):
            return FakeBytes(data)

    @staticmethod
    def source_remove(_source_id):
        return False


def fake_run_writes_png(calls, exit_code=0, stderr=b""):
    """Build a subprocess.run side effect that writes PNG to the last argument."""
    def run(command, *args, **kwargs):
        calls.append(command)
        if exit_code == 0:
            Path(command[-1]).write_bytes(PNG)
        return subprocess.CompletedProcess(command, exit_code, b"", stderr)
    return run


class CaptureTests(unittest.TestCase):
    def test_niri_prefers_slurp_and_grim(self):
        run_calls = []

        def fake_run(command, *args, **kwargs):
            run_calls.append(command)
            if Path(command[0]).name == "slurp":
                return subprocess.CompletedProcess(command, 0, "-10,50 450x74\n", "")
            return subprocess.CompletedProcess(command, 0, PNG, b"")

        def fake_tool(name):
            return f"/usr/bin/{name}" if name in ("slurp", "grim") else None

        with patch.dict(os.environ, NIRI_ENV, clear=True), \
                patch("capture._tool", side_effect=fake_tool), \
                patch("capture.subprocess.run", side_effect=fake_run):
            self.assertEqual(capture.grab_region(), PNG)
        self.assertEqual([Path(cmd[0]).name for cmd in run_calls], ["slurp", "grim"])
        self.assertEqual(run_calls[1][run_calls[1].index("-g") + 1], "-10,50 450x74")
        self.assertEqual(run_calls[1][-1], "-")

    def test_niri_cancel_never_grabs_an_image(self):
        with patch.dict(os.environ, NIRI_ENV, clear=True), \
                patch("capture._tool", side_effect=lambda name: f"/usr/bin/{name}"), \
                patch("capture.subprocess.run",
                      return_value=subprocess.CompletedProcess([], 1, "", "selection cancelled\n")) as run:
            self.assertIsNone(capture.grab_region())
        run.assert_called_once()

    def test_niri_picker_failure_is_an_error_without_fallback_tools(self):
        with patch.dict(os.environ, NIRI_ENV, clear=True), \
                patch("capture._tool",
                      side_effect=lambda name: f"/usr/bin/{name}" if name in ("slurp", "grim") else None), \
                patch("capture.subprocess.run",
                      return_value=subprocess.CompletedProcess([], 1, "", "failed to create display")) as run:
            with self.assertRaises(capture.CaptureError):
                capture.grab_region()
        run.assert_called_once()

    def test_x11_does_not_blindly_use_slurp_grim(self):
        env = {"XDG_SESSION_TYPE": "x11", "DISPLAY": ":0"}
        calls = []
        tools = {"slurp": "/usr/bin/slurp", "grim": "/usr/bin/grim", "maim": "/usr/bin/maim"}
        with patch.dict(os.environ, env, clear=True), \
                patch("capture._tool", side_effect=lambda name: tools.get(name)), \
                patch("capture.subprocess.run", side_effect=fake_run_writes_png(calls)):
            self.assertEqual(capture.grab_region(), PNG)
        self.assertEqual(len(calls), 1)
        self.assertEqual(Path(calls[0][0]).name, "maim")

    def test_gnome_wayland_prefers_desktop_tool(self):
        env = {"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0",
               "XDG_CURRENT_DESKTOP": "GNOME"}
        calls = []
        tools = {"slurp": "/usr/bin/slurp", "grim": "/usr/bin/grim",
                 "gnome-screenshot": "/usr/bin/gnome-screenshot"}
        with patch.dict(os.environ, env, clear=True), \
                patch("capture._tool", side_effect=lambda name: tools.get(name)), \
                patch("capture.subprocess.run", side_effect=fake_run_writes_png(calls)):
            self.assertEqual(capture.grab_region(), PNG)
        self.assertEqual(len(calls), 1)
        self.assertEqual(Path(calls[0][0]).name, "gnome-screenshot")

    def test_failed_desktop_candidate_continues_and_cleans_temp_files(self):
        env = {"XDG_SESSION_TYPE": "x11", "DISPLAY": ":0"}
        tools = {"gnome-screenshot": "/usr/bin/gnome-screenshot", "maim": "/usr/bin/maim"}
        calls = []
        paths = []

        def fake_run(command, *args, **kwargs):
            calls.append(command)
            paths.append(command[-1])
            if len(calls) == 1:
                return subprocess.CompletedProcess(command, 1, b"", b"failed to grab")
            Path(command[-1]).write_bytes(PNG)
            return subprocess.CompletedProcess(command, 0, b"", b"")

        with patch.dict(os.environ, env, clear=True), \
                patch("capture._tool", side_effect=lambda name: tools.get(name)), \
                patch("capture.subprocess.run", side_effect=fake_run):
            self.assertEqual(capture.grab_region(), PNG)
        self.assertEqual([Path(cmd[0]).name for cmd in calls], ["gnome-screenshot", "maim"])
        for path in paths:
            self.assertFalse(Path(path).exists())

    def test_cancelled_desktop_candidate_stops_chain(self):
        env = {"XDG_SESSION_TYPE": "x11", "DISPLAY": ":0"}
        tools = {"gnome-screenshot": "/usr/bin/gnome-screenshot", "maim": "/usr/bin/maim"}

        def fake_run(command, *args, **kwargs):
            if Path(command[0]).name == "maim":
                return subprocess.CompletedProcess(command, 1, b"", b"")
            Path(command[-1]).write_bytes(PNG)
            return subprocess.CompletedProcess(command, 0, b"", b"")

        with patch.dict(os.environ, env, clear=True), \
                patch("capture._tool", side_effect=lambda name: tools.get(name)), \
                patch("capture.subprocess.run", side_effect=fake_run) as run:
            # Remove gnome-screenshot so maim's silent cancel is the first candidate.
            with patch("capture._tool",
                       side_effect=lambda name: tools.get(name) if name == "maim" else None):
                self.assertIsNone(capture.grab_region())
        run.assert_called_once()

    def test_missing_all_linux_tools_has_install_hint(self):
        env = {"XDG_SESSION_TYPE": "x11", "DISPLAY": ":0"}
        with patch.dict(os.environ, env, clear=True), \
                patch("capture._tool", return_value=None):
            with self.assertRaisesRegex(capture.CaptureError, "Install"):
                capture.grab_region()

    def test_macos_cancel_and_temp_cleanup(self):
        paths = []

        def fake_run(command, *args, **kwargs):
            paths.append(command[-1])
            return subprocess.CompletedProcess(command, 1, b"", b"")

        with patch("capture.subprocess.run", side_effect=fake_run):
            self.assertIsNone(capture._grab_macos())
        self.assertEqual(len(paths), 1)
        self.assertFalse(Path(paths[0]).exists())

    def test_macos_success_and_permission_error(self):
        def success(command, *args, **kwargs):
            Path(command[-1]).write_bytes(PNG)
            return subprocess.CompletedProcess(command, 0, b"", b"")

        with patch("capture.subprocess.run", side_effect=success):
            self.assertEqual(capture._grab_macos(), PNG)

        def denied(command, *args, **kwargs):
            return subprocess.CompletedProcess(command, 1, b"", b"could not create image")

        with patch("capture.subprocess.run", side_effect=denied):
            with self.assertRaisesRegex(capture.CaptureError, "Screen Recording"):
                capture._grab_macos()

    def test_windows_missing_pillow_message(self):
        real_import = __import__

        def fake_import(name, *args, **kwargs):
            if name == "PIL" or name.startswith("PIL."):
                raise ImportError("no Pillow")
            if name == "tkinter":
                return ModuleType("tkinter")
            return real_import(name, *args, **kwargs)

        with patch("builtins.__import__", side_effect=fake_import):
            with self.assertRaisesRegex(capture.CaptureError, "Pillow"):
                capture._grab_windows()

    def test_windows_capture_requires_main_thread(self):
        result = {}

        def worker():
            try:
                capture._grab_windows()
            except capture.CaptureError as error:
                result["error"] = str(error)

        with patch.object(sys, "platform", "win32"):
            import threading
            thread = threading.Thread(target=worker)
            thread.start()
            thread.join()
        self.assertIn("main thread", result.get("error", ""))

    def test_upgrade_preserves_existing_shortcut(self):
        original = 'binds {\n    Print { screenshot; }\n}\n'
        old = install.RULE + original.replace("binds {\n", "binds {\n" + install.BIND)
        # Real config files have a preceding settings block.
        before = "// settings\n" + old
        after = install.patch_niri(before, False)
        for key in ["Super+Shift+T", "Super+Shift+S"]:
            self.assertEqual(after.count(key), 1)
        self.assertEqual(install.patch_niri(after, False), after)
        self.assertEqual(install.patch_niri(after, True), "// settings\n" + original)


def _ocr_font():
    candidates = [
        "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/arial.ttf",
    ]
    for candidate in candidates:
        if Path(candidate).is_file():
            return candidate
    return None


@unittest.skipUnless(os.getenv("TRIO_RUN_OCR_TESTS") == "1",
                     "set TRIO_RUN_OCR_TESTS=1 to run real RapidOCR model tests")
class OcrIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from PIL import Image, ImageDraw, ImageFont  # noqa: F401
        except ImportError as error:
            raise unittest.SkipTest(f"Pillow unavailable: {error}")
        try:
            import rapidocr  # noqa: F401
        except ImportError as error:
            raise unittest.SkipTest(f"RapidOCR unavailable: {error}")
        font = _ocr_font()
        if not font:
            raise unittest.SkipTest("No CJK-capable font found for OCR test images")
        cls.font = font

    def make_png(self, text, dark=False):
        from PIL import Image, ImageDraw, ImageFont
        bg, fg = ("#101828", "white") if dark else ("white", "#152432")
        page = Image.new("RGB", (450, 74), bg)
        font = ImageFont.truetype(self.font, 28)
        ImageDraw.Draw(page).text((12, 8), text, font=font, fill=fg)
        buf = BytesIO()
        page.save(buf, format="PNG")
        return buf.getvalue()

    def test_local_models_three_languages(self):
        for text in ["明日は東京へ行きます。", "我每天都在学习日语。", "Where is the library?"]:
            with self.subTest(text=text):
                self.assertEqual(capture.recognize(self.make_png(text, dark="学习" in text)), text)

    def test_no_invented_text_on_empty_image(self):
        from PIL import Image
        buf = BytesIO()
        Image.new("RGB", (450, 74), "white").save(buf, format="PNG")
        with self.assertRaisesRegex(capture.CaptureError, "No text"):
            capture.recognize(buf.getvalue())


class SpeechTests(unittest.TestCase):
    def test_local_speech_discovery_commands_and_modes(self):
        def available(mapping):
            return lambda name: mapping.get(name)

        linux = speech.discover_local_voice(
            "linux", available({"espeak-ng": "/usr/bin/espeak-ng"}))
        self.assertEqual(linux.id, "espeak-ng")
        command, data = speech.local_speech_command(linux, "東京", "ja")
        self.assertEqual(command[0], "/usr/bin/espeak-ng")
        self.assertIn("cmn", speech.local_speech_command(linux, "你好", "zh-CN")[0])
        self.assertEqual(data, "東京".encode())

        mac = speech.discover_local_voice("darwin", available({"say": "/usr/bin/say"}))
        self.assertEqual(mac.id, "say")
        command, data = speech.local_speech_command(mac, "hello", "en")
        self.assertIn("hello", command)
        self.assertIsNone(data)

        win = speech.discover_local_voice(
            "win32", available({"powershell": "powershell.exe"}))
        self.assertEqual(win.id, "sapi")
        command, data = speech.local_speech_command(win, "你好", "zh-CN")
        self.assertEqual(command[0], "powershell.exe")
        self.assertIn("System.Speech", command[-1])
        self.assertIsNone(data)

        self.assertEqual(speech.speech_plan("off").kind, "off")
        with patch.object(speech, "discover_local_voice", return_value=None):
            self.assertEqual(speech.speech_plan("local").kind, "error")
            self.assertEqual(speech.speech_plan("auto").kind, "online")
        with patch.object(speech, "discover_local_voice", return_value=linux):
            self.assertEqual(speech.speech_plan("auto").kind, "local")
            self.assertEqual(speech.speech_plan("online").kind, "online")

    def test_voices_use_requested_text_and_proxy_only(self):
        communicate = Mock()
        fake_edge_tts = ModuleType("edge_tts")
        fake_edge_tts.Communicate = communicate

        async def stream():
            yield {"type": "WordBoundary"}
            yield {"type": "audio", "data": b"aa"}
            yield {"type": "audio", "data": b"bb"}

        communicate.return_value.stream.side_effect = stream
        with patch.dict(sys.modules, {"edge_tts": fake_edge_tts}):
            for lang, phrase, locale in [("en", "Tokyo", "en-US"), ("ja", "東京", "ja-JP"),
                                          ("zh-CN", "东京", "zh-CN")]:
                data = asyncio.run(speech.synthesize(phrase, lang, "http://localhost:8080"))
                self.assertEqual(data, b"aabb")
                self.assertEqual(communicate.call_args.args[0], phrase)
                self.assertTrue(communicate.call_args.args[1].startswith(locale))
                self.assertEqual(communicate.call_args.kwargs["proxy"], "http://localhost:8080")

    def test_replay_and_reset(self):
        player = speech.Speaker(Mock())
        player.run = Mock()
        with patch.object(speech, "GLib", FakeGLib):
            player.toggle(1, "ja", "今日")
        request = Mock()
        mp3 = FakeBytes(b"sound")
        request.communicate_finish.return_value = True, mp3, None
        player.process = request
        player.finished(request, None, ("ja", "今日"))
        self.assertEqual(player.run.call_args.args, (speech.PLAYER, mp3, None))
        player.stop()
        player.toggle(1, "ja", "今日")
        self.assertEqual(player.run.call_args.args, (speech.PLAYER, mp3, None))
        player.reset()
        self.assertEqual(player.cache, {})
        self.assertIsNone(player.active)

    def test_stop_and_ignore_late_audio(self):
        player = speech.Speaker(Mock())
        player.run = Mock()
        with patch.object(speech, "GLib", FakeGLib):
            player.toggle(2, "en", "library")
        job = player.process = Mock()
        job.communicate_finish.return_value = True, FakeBytes(b"audio"), None
        player.toggle(2, "en", "library")
        job.force_exit.assert_called_once()
        player.finished(job, None, ("en", "library"))
        self.assertIsNone(player.active)
        self.assertEqual(player.cache, {})
        player.run.assert_called_once()

    def test_tts_proxy_uses_settings_and_env_override(self):
        with patch.dict(os.environ, {}, clear=True), \
                patch("translator.settings",
                      return_value=translator.Settings(proxy="http://settings-proxy")):
            self.assertEqual(speech.tts_proxy(), "http://settings-proxy")
        with patch.dict(os.environ, {"TRIO_TTS_PROXY": "http://override"}, clear=True), \
                patch("translator.settings", side_effect=AssertionError("not called")):
            self.assertEqual(speech.tts_proxy(), "http://override")

    def test_player_selection_by_platform(self):
        def available(mapping):
            return lambda name: mapping.get(name)

        with patch.dict(os.environ, {}, clear=True):
            with patch("speech._player_path", side_effect=available(
                    {"ffplay": "/usr/bin/ffplay", "afplay": "/usr/bin/afplay"})):
                command, file_mode = speech._player_command("linux")
                self.assertEqual(Path(command[0]).name, "ffplay")
                self.assertIn("pipe:0", command)
                self.assertFalse(file_mode)
                command, file_mode = speech._player_command("darwin")
                self.assertEqual(Path(command[0]).name, "afplay")
                self.assertTrue(file_mode)
            with patch("speech._player_path", side_effect=available(
                    {"ffplay": "/usr/bin/ffplay"})):
                command, file_mode = speech._player_command("darwin")
                self.assertEqual(Path(command[0]).name, "ffplay")
                self.assertFalse(file_mode)
            with patch("speech._player_path", return_value=None):
                self.assertEqual(speech._player_command("win32"), (None, False))

    def test_windows_shlex_and_configured_player(self):
        configured = r'"C:\Program Files\FFmpeg\bin\ffplay.exe" -nodisp -autoexit'
        with patch.object(sys, "platform", "win32"):
            parts = speech._split_command(configured)
            self.assertEqual(parts[0], r"C:\Program Files\FFmpeg\bin\ffplay.exe")
            self.assertEqual(parts[1:], ["-nodisp", "-autoexit"])
            with patch.dict(os.environ, {"TRIO_AUDIO_PLAYER": configured}, clear=True):
                command, file_mode = speech._player_command("win32")
                self.assertEqual(command, parts)
                self.assertFalse(file_mode)

    def test_tk_speaker_load_uses_unified_proxy(self):
        speaker = speech.TkSpeaker(Mock(), dispatch=lambda callback: callback())
        token = object()
        speaker.active = 1
        speaker._token = token
        captured = {}

        async def fake_synthesize(text, language, proxy):
            captured.update(text=text, language=language, proxy=proxy)
            return b"mp3"

        with patch.object(speech, "tts_proxy", return_value="http://unified"), \
                patch.object(speech, "synthesize", side_effect=fake_synthesize), \
                patch.object(speaker, "_play") as play:
            speaker._load(token, 1, "ja", "今日", ("ja", "今日"))
        self.assertEqual(captured, {"text": "今日", "language": "ja",
                                    "proxy": "http://unified"})
        play.assert_called_once_with(b"mp3", token)

    def test_tk_speaker_missing_player_hint(self):
        changes = []
        speaker = speech.TkSpeaker(
            lambda active, state, error=None: changes.append((active, state, error)),
            dispatch=lambda callback: callback())
        token = object()
        speaker.active = 1
        speaker._token = token
        with patch.object(sys, "platform", "linux"), \
                patch("speech._player_command", return_value=(None, False)):
            speaker._play(b"mp3", token)
        self.assertEqual(changes[-1][0], None)
        self.assertEqual(changes[-1][1], "idle")
        self.assertIn("FFmpeg", changes[-1][2])

    def test_tk_speaker_pipe_playback_and_cleanup(self):
        audio = b"fake-mp3"

        class FakeStdin:
            def __init__(self):
                self.data = b""
                self.closed = False

            def write(self, data):
                self.data += data

            def close(self):
                self.closed = True

        class FakeProcess:
            def __init__(self, command, **options):
                self.command = command
                self.options = options
                self.stdin = FakeStdin() if options.get("stdin") is not None else None
                self.terminated = False
                self.killed = False

            def wait(self, timeout=None):
                return 0

            def terminate(self):
                self.terminated = True

            def kill(self):
                self.killed = True

        class ImmediateThread:
            def __init__(self, target=None, args=(), kwargs=None, daemon=None):
                self.target = target
                self.args = args
                self.kwargs = kwargs or {}

            def start(self):
                self.target(*self.args, **self.kwargs)

        changes = []
        speaker = speech.TkSpeaker(
            lambda active, state, error=None: changes.append((active, state, error)),
            dispatch=lambda callback: callback())
        token = object()
        speaker.active = 1
        speaker._token = token
        processes = []

        def fake_popen(command, **options):
            process = FakeProcess(command, **options)
            processes.append(process)
            return process

        with patch.object(speech, "_player_command",
                          return_value=(["ffplay", "pipe:0"], False)), \
                patch.object(speech.subprocess, "Popen", side_effect=fake_popen), \
                patch.object(speech, "Thread", ImmediateThread):
            speaker._play(audio, token)
        self.assertEqual(len(processes), 1)
        self.assertEqual(processes[0].stdin.data, audio)
        self.assertTrue(processes[0].stdin.closed)
        self.assertEqual(changes[0][:2], (1, "playing"))
        self.assertEqual(changes[-1][:2], (None, "idle"))
        self.assertIsNone(speaker.active)

    def test_tk_speaker_filename_mode_cleans_temp_mp3(self):
        audio = b"fake-mp3"
        created_paths = []

        class FakeProcess:
            def __init__(self, command, **options):
                self.command = command
                self.options = options
                self.stdin = None

            def wait(self, timeout=None):
                return 0

            def terminate(self):
                pass

            def kill(self):
                pass

        class ImmediateThread:
            def __init__(self, target=None, args=(), kwargs=None, daemon=None):
                self.target = target
                self.args = args
                self.kwargs = kwargs or {}

            def start(self):
                self.target(*self.args, **self.kwargs)

        speaker = speech.TkSpeaker(Mock(), dispatch=lambda callback: callback())
        token = object()
        speaker.active = 1
        speaker._token = token

        def fake_popen(command, **options):
            path = Path(command[-1])
            created_paths.append(path)
            self.assertTrue(path.exists())
            self.assertEqual(path.read_bytes(), audio)
            return FakeProcess(command, **options)

        with patch.object(speech, "_player_command",
                          return_value=(["afplay"], True)), \
                patch.object(speech.subprocess, "Popen", side_effect=fake_popen), \
                patch.object(speech, "Thread", ImmediateThread):
            speaker._play(audio, token)
        self.assertEqual(len(created_paths), 1)
        self.assertFalse(created_paths[0].exists())

    def test_tk_speaker_player_timeout_kills_and_cleans_file(self):
        changes = []
        speaker = speech.TkSpeaker(
            lambda active, state, error=None: changes.append((active, state, error)),
            dispatch=lambda callback: callback())
        token = object()
        process = Mock()
        process.wait.side_effect = [subprocess.TimeoutExpired("ffplay", 1), 0]
        process.kill = Mock()
        process.terminate = Mock()
        speaker.active = 1
        speaker._token = token
        speaker.process = process
        with NamedTemporaryFile(suffix=".mp3", delete=False) as output:
            path = Path(output.name)
        speaker._wait_player(process, token, path, None)
        self.assertFalse(path.exists())
        process.kill.assert_called_once()
        self.assertEqual(changes[-1][0], None)
        self.assertEqual(changes[-1][1], "idle")
        self.assertIn("timed out", changes[-1][2])


if __name__ == "__main__":
    unittest.main()
