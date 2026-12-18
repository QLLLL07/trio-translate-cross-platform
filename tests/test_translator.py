"""Offline tests for language routing, both providers, and niri installation."""

import json
from io import BytesIO
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import install
import translator as t

try:
    import fugashi  # noqa: F401
    import ipadic  # noqa: F401
    import jaconv  # noqa: F401
    import pykakasi  # noqa: F401
    import pypinyin  # noqa: F401
    HAS_READINGS = True
except ImportError:
    HAS_READINGS = False


def response(data):
    return BytesIO(json.dumps(data).encode())


def limited():
    return HTTPError("https://example.invalid/", 429, "Too Many Requests", {}, None)


class RoutingTests(unittest.TestCase):
    def test_six_directions_and_english_first(self):
        self.assertEqual(t.targets("en"), ["ja", "zh-CN"])
        self.assertEqual(t.targets("ja"), ["en", "zh-CN"])
        self.assertEqual(t.targets("zh-CN"), ["en", "ja"])

    def test_source_hint(self):
        for text in ["あ", "本を読む", "コーヒー", "ｶﾀｶﾅ", "I like お茶"]:
            self.assertEqual(t.source_hint(text), "ja")
        self.assertEqual(t.source_hint("Where are you?"), "en")
        self.assertEqual(t.source_hint("学校"), "auto")
        self.assertEqual(t.han_hint("図書館"), "ja")
        self.assertEqual(t.han_hint("图书馆"), "zh-CN")

    def test_google_kanji_and_multiple_lines(self):
        result = t.parse_translation(
            {"src": "ja", "sentences": [{"trans": "Tokyo\n"}, {"trans": "Station"},
                                       {"src_translit": "Tōkyō eki"}]}, "auto", "en")
        self.assertEqual(result, t.Translation("ja", "en", "Tokyo\nStation",
                                               source_reading="Tōkyō eki"))
        result = t.parse_translation({"src": "zh-TW", "sentences": [{"trans": "letter"}]},
                                     "auto", "en")
        self.assertEqual(result.source, "zh-CN")

    @unittest.skipUnless(HAS_READINGS, "install requirements.txt for local reading dictionaries")
    def test_local_dictionary_readings(self):
        self.assertIn("nǐ hǎo", t.reading("你好", "zh-CN"))
        kana, latin = t.reading("今日はいい天気ですね。", "ja").splitlines()
        self.assertTrue(kana.startswith("きょうは"))
        self.assertTrue(latin.startswith("kyō wa"))
        self.assertEqual(t.reading("今日", "ja", "kyō").splitlines()[-1], "kyō")
        self.assertEqual(t.simplified("圖書館"), "图书馆")


class ProviderTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cooldown = Path(tmp.name) / "limited"
        self.enterContext(patch.object(t, "COOLDOWN", self.cooldown))
        self.send = self.enterContext(patch("translator.build_opener")).return_value.open

    def test_post_body_not_url(self):
        self.send.return_value = response({"sentences": [{"trans": "你好"}, {"translit": "Nǐ hǎo"}]})
        result = t.translate("hello & goodbye", "en", "zh-CN")
        request = self.send.call_args.args[0]
        self.assertNotIn("hello", request.full_url)
        self.assertEqual(parse_qs(request.data.decode())["q"], ["hello & goodbye"])
        self.assertEqual(result.reading, "Nǐ hǎo")

    def test_fallback_cooldown_and_html_entities(self):
        def mymemory():
            return response({"responseStatus": 200,
                             "responseData": {"translatedText": "I&#39;m here."}})
        self.send.side_effect = [limited(), mymemory(), mymemory()]
        for _ in range(2):
            result = t.translate("我在这里。", "zh-CN", "en")
            self.assertEqual(result.provider, t.MEMORY)
            self.assertEqual(result.text, "I'm here.")
        self.assertEqual(self.send.call_count, 3)
        self.assertEqual(self.cooldown.read_bytes(), b"")
        self.assertEqual(parse_qs(urlsplit(self.send.call_args.args[0].full_url).query)["langpair"],
                         ["zh-CN|en"])

    def test_pinned_provider_does_not_fall_back(self):
        self.send.side_effect = limited()
        with self.assertRaises(t.TranslationError):
            t.translate("こんにちは", "ja", "en", t.Settings(provider="google"))
        self.assertEqual(self.send.call_count, 1)
        self.assertFalse(self.cooldown.exists())

    def test_limits_reject_before_sending(self):
        for text in [" ", "a" * (t.LIMIT + 1), "中" * 167]:
            with self.assertRaises(t.TranslationError):
                t.translate(text, "zh-CN", "en", t.Settings(provider="mymemory"))
        self.send.assert_not_called()

    def test_bad_responses_are_not_shown_as_translations(self):
        self.send.side_effect = [response({}), response({"sentences": []}),
                                 response({"responseStatus": "429", "quotaFinished": True})]
        for provider in ["google", "google", "mymemory"]:
            with self.assertRaises(t.TranslationError):
                t.translate("test", "en", "ja", t.Settings(provider=provider))

    def test_desktop_proxy(self):
        file = self.cooldown.parent / "settings.toml"
        file.write_text('proxy = "http://proxy.example:8080"\nprovider = "google"')
        with patch.dict(t.os.environ, {}, clear=True):
            self.assertEqual(t.settings(file),
                             t.Settings("http://proxy.example:8080", "google", "online"))

    def test_settings_backend_speech_and_legacy_provider(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "settings.toml"
            file.write_text('provider = "mymemory"\n', encoding="utf-8")
            with patch.dict(t.os.environ, {}, clear=True):
                config = t.settings(file)
            self.assertEqual((config.backend, config.provider, config.speech),
                             ("online", "mymemory", "auto"))
            file.write_text('provider = "local"\nspeech = "off"\n', encoding="utf-8")
            with patch.dict(t.os.environ, {}, clear=True):
                config = t.settings(file)
            self.assertEqual((config.backend, config.provider, config.speech),
                             ("local", "auto", "off"))
            file.write_text('backend = "auto"\nspeech_backend = "local"\n', encoding="utf-8")
            with patch.dict(t.os.environ, {}, clear=True):
                config = t.settings(file)
            self.assertEqual((config.backend, config.speech), ("auto", "local"))
            file.write_text('backend = "invalid"\n', encoding="utf-8")
            with self.assertRaises(t.TranslationError):
                t.settings(file)

    def test_update_setting_persists_without_network(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "settings.toml"
            with patch.dict(t.os.environ, {}, clear=True):
                saved = t.update_setting("backend", "local", file)
            self.assertEqual((saved.proxy, saved.backend), ("", "local"))
            with patch.dict(t.os.environ, {}, clear=True):
                self.assertEqual(t.update_setting("speech", "off", file).speech, "off")
            with patch.dict(t.os.environ, {}, clear=True):
                loaded = t.settings(file)
            self.assertEqual((loaded.backend, loaded.speech), ("local", "off"))
            with self.assertRaises(t.TranslationError):
                t.update_setting("backend", "invalid", file)

    def test_update_setting_does_not_persist_environment_proxy(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "settings.toml"
            with patch.dict(t.os.environ, {"HTTPS_PROXY": "http://env-proxy:8080"}, clear=True):
                t.update_setting("backend", "local", file)
            self.assertIn('proxy = ""', file.read_text(encoding="utf-8"))
            self.assertNotIn("env-proxy", file.read_text(encoding="utf-8"))

    def test_local_backend_unavailable_is_clear_and_offline(self):
        with patch.dict(sys.modules, {"argostranslate": None,
                                      "argostranslate.translate": None}), \
                patch("translator.build_opener") as opener:
            with self.assertRaisesRegex(t.TranslationError, "Argos"):
                t.translate("hello", "en", "ja", t.Settings(backend="local"))
        opener.assert_not_called()

    def test_local_missing_model_gives_next_step(self):
        fake = type("FakeArgos", (), {"get_installed_languages": staticmethod(lambda: [])})()
        with patch.object(t, "_load_argos", return_value=fake), \
                patch("translator.build_opener") as opener:
            with self.assertRaisesRegex(t.TranslationError, "No local Argos"):
                t.translate("hello", "en", "ja", t.Settings(backend="local"))
        opener.assert_not_called()

    def test_auto_fallback_tries_local_and_reports_offline_reason(self):
        with tempfile.TemporaryDirectory() as tmp:
            cooldown = Path(tmp) / "limited"
            with patch.object(t, "COOLDOWN", cooldown), \
                    patch("translator.build_opener") as build, \
                    patch.dict(sys.modules, {"argostranslate": None,
                                             "argostranslate.translate": None}):
                build.return_value.open.side_effect = OSError("offline")
                with self.assertRaises(t.TranslationError) as caught:
                    t.translate("hello", "en", "ja", t.Settings(backend="auto"))
        self.assertIn("Local fallback", str(caught.exception))
        self.assertIn("Argos", str(caught.exception))
        self.assertEqual(build.return_value.open.call_count, 1)


class InstallTests(unittest.TestCase):
    def test_preserves_other_bindings(self):
        original = '// other settings\nbinds {\n    Mod+T { spawn "alacritty"; }\n}\n'
        patched = install.patch_niri(original, False)
        self.assertEqual(patched.count("Super+Shift+T"), 1)
        self.assertEqual(install.patch_niri(patched, False), patched)
        self.assertEqual(install.patch_niri(patched, True), original)


if __name__ == "__main__":
    unittest.main()
