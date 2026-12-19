"""Translation, backend selection and script detection. No GUI dependencies."""

from dataclasses import dataclass, replace
from html import unescape
import importlib.util
from time import time
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tomllib
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import build_opener, ProxyHandler, Request

from readings import reading
from platforms import cooldown_path, settings_path, user_dir
import hotkeys

LANGUAGES = {"en": "English", "ja": "Japanese", "zh-CN": "Chinese"}
LIMIT = 4500
BACKENDS = ("auto", "online", "local")
BACKEND_CHOICES = (
    ("auto", "Auto (online, then local)"),
    ("online", "Online"),
    ("local", "Local (Argos)"),
)
SPEECH_MODES = ("auto", "local", "online", "off")
SPEECH_CHOICES = (
    ("auto", "Auto (system voice, then online)"),
    ("local", "Local system voice"),
    ("online", "Online (Edge TTS)"),
    ("off", "Off"),
)
ONLINE_PROVIDERS = ("auto", "google", "mymemory")


SETTINGS = settings_path()
COOLDOWN = cooldown_path()


def _user_dir(kind):
    """Backward-compatible wrapper used by integrations and older scripts."""
    return user_dir(kind)
GOOGLE = "Google Translate"
MEMORY = "MyMemory"
ARGOS = "Argos Translate"
ENDPOINT = "https://translate.googleapis.com/translate_a/single"

_KANA = re.compile(r"[ぁ-ゖァ-ヺヽヾゝゞㇰ-ㇿｦ-ﾟ]")
_HAN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U000323af]")


class TranslationError(Exception):
    """A user-facing error with no text from the request."""


@dataclass(frozen=True)
class Translation:
    source: str
    target: str
    text: str
    reading: str = ""
    source_reading: str = ""
    provider: str = GOOGLE
    fallback: bool = False


@dataclass(frozen=True)
class Settings:
    proxy: str = ""
    provider: str = "auto"
    backend: str = "auto"
    speech: str = "auto"
    hotkey_invoke: str = ""
    hotkey_selection: str = ""
    hotkey_screenshot: str = ""

    def __post_init__(self):
        # Accept newer aliases when Settings is built directly by integrations.
        if self.provider in ("online", "local"):
            object.__setattr__(self, "backend", self.provider)
            object.__setattr__(self, "provider", "auto")

    def hotkeys(self):
        return resolved_hotkeys(self)

    def service(self):
        if self.provider == "mymemory":
            return MEMORY
        if self.provider == "auto":
            try:
                if 0 <= time() - COOLDOWN.stat().st_mtime < 1800:
                    return MEMORY
            except OSError:
                pass
        return GOOGLE


def source_hint(text):
    """Leave Han-only text to the service. Shared characters can be ambiguous."""
    if _KANA.search(text):
        return "ja"
    if _HAN.search(text):
        return "auto"
    return "en"


def targets(source):
    return [code for code in LANGUAGES if code != source]


def _toml_string(value):
    return json.dumps(value, ensure_ascii=False)


def resolved_hotkeys(config, platform=None, niri=None):
    """Return the effective binding for each global action."""
    defaults = hotkeys.default_bindings(platform=platform, niri=niri)
    return {
        "invoke": config.hotkey_invoke or defaults["invoke"],
        "selection": config.hotkey_selection or defaults["selection"],
        "screenshot": config.hotkey_screenshot or defaults["screenshot"],
    }


def format_settings(config, platform=None, niri=None):
    """Render settings in the documented TOML format."""
    bindings = resolved_hotkeys(config, platform=platform, niri=niri)
    return (
        "# Trio Translate settings\n"
        "# Leave proxy empty for a direct connection. HTTPS_PROXY/HTTP_PROXY override it.\n"
        f"proxy = {_toml_string(config.proxy)}\n"
        "# Online translation service: \"auto\" (Google, then MyMemory on rate limits),\n"
        "# \"google\" or \"mymemory\".\n"
        f"provider = {_toml_string(config.provider)}\n"
        "# Translation backend: \"auto\" (online, then local), \"online\" or \"local\".\n"
        f"backend = {_toml_string(config.backend)}\n"
        "# Speech backend: \"auto\" (system voice, then online), \"local\", \"online\" or \"off\".\n"
        f"speech = {_toml_string(config.speech)}\n"
        "# Global shortcuts. Leave a value empty to use the platform default;\n"
        "# run install.py again after changing bindings to update niri/autostart.\n"
        "[hotkeys]\n"
        f"invoke = {_toml_string(bindings['invoke'])}\n"
        f"selection = {_toml_string(bindings['selection'])}\n"
        f"screenshot = {_toml_string(bindings['screenshot'])}\n"
    )


def save_settings(config, path=None):
    path = Path(path) if path is not None else SETTINGS
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(format_settings(config), encoding="utf-8")
    except OSError as error:
        reason = error.strerror or str(error)
        raise TranslationError(f"Couldn’t save settings to {path}: {reason}") from None
    return config


def settings(path=None):
    path = Path(path) if path is not None else SETTINGS
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        fallback = data.get("proxy", "")
        if not isinstance(fallback, str):
            raise ValueError
        raw_provider = data.get("provider", "auto")
        if not isinstance(raw_provider, str):
            raise ValueError
        if raw_provider in ("google", "mymemory"):
            provider, default_backend = raw_provider, "online"
        elif raw_provider == "auto":
            provider, default_backend = "auto", "auto"
        elif raw_provider in ("online", "local"):
            provider, default_backend = "auto", raw_provider
        else:
            raise ValueError
        raw_backend = data.get("backend", default_backend)
        if raw_backend not in BACKENDS:
            raise ValueError
        raw_speech = data.get("speech", data.get("speech_backend", "auto"))
        if raw_speech not in SPEECH_MODES:
            raise ValueError
        raw_hotkeys = data.get("hotkeys", {})
        if not isinstance(raw_hotkeys, dict):
            raise ValueError
        defaults = hotkeys.default_bindings()
        hotkey_values = {}
        for action in ("invoke", "selection", "screenshot"):
            field = hotkeys.SETTINGS_FIELDS[action]
            raw = raw_hotkeys.get(action, raw_hotkeys.get(
                "screen" if action == "screenshot" else action, ""))
            if not isinstance(raw, str):
                raise ValueError
            if not raw.strip():
                hotkey_values[field] = ""
                continue
            normalized = hotkeys.normalize_binding(raw)
            default = hotkeys.normalize_binding(defaults[action])
            hotkey_values[field] = "" if normalized == default else normalized
        resolved = hotkeys.validate_bindings({
            "invoke": hotkey_values["hotkey_invoke"] or defaults["invoke"],
            "selection": hotkey_values["hotkey_selection"] or defaults["selection"],
            "screenshot": hotkey_values["hotkey_screenshot"] or defaults["screenshot"],
        })
    except FileNotFoundError:
        fallback, provider, raw_backend, raw_speech = "", "auto", "auto", "auto"
        hotkey_values = {
            "hotkey_invoke": "", "hotkey_selection": "", "hotkey_screenshot": ""}
    except (OSError, ValueError, hotkeys.HotkeyError):
        raise TranslationError("Check trio-translate/settings.toml for invalid settings.") from None
    # Explicit proxy environment variables take priority over the settings file.
    proxy = (os.getenv("https_proxy") or os.getenv("HTTPS_PROXY") or
             os.getenv("http_proxy") or os.getenv("HTTP_PROXY") or fallback)
    return Settings(proxy, provider, raw_backend, raw_speech,
                    hotkey_values["hotkey_invoke"],
                    hotkey_values["hotkey_selection"],
                    hotkey_values["hotkey_screenshot"])


def _configured_proxy(path):
    """Read only the proxy explicitly stored in settings.toml.

    Runtime settings intentionally let environment variables override the file.
    Saving a UI option must not turn that temporary environment override into a
    persistent user setting.
    """
    try:
        data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, ValueError):
        return ""
    value = data.get("proxy", "")
    return value if isinstance(value, str) else ""


def configured_proxy(path=None):
    """Return only the proxy explicitly stored in settings.toml."""
    target = Path(path) if path is not None else SETTINGS
    return _configured_proxy(target)


def update_setting(key, value, path=None):
    """Validate one option, persist it and return the updated Settings."""
    target = Path(path) if path is not None else SETTINGS
    config = settings(target)
    # Keep environment proxy overrides ephemeral when writing another option.
    config = replace(config, proxy=_configured_proxy(target))
    if key == "backend":
        if value not in BACKENDS:
            raise TranslationError("Choose translation backend auto, online or local.")
        config = replace(config, backend=value)
    elif key == "provider":
        if value not in ONLINE_PROVIDERS:
            raise TranslationError("Choose online provider auto, google or mymemory.")
        config = replace(config, provider=value)
    elif key == "speech":
        if value not in SPEECH_MODES:
            raise TranslationError("Choose speech auto, local, online or off.")
        config = replace(config, speech=value)
    elif key == "proxy":
        if not isinstance(value, str):
            raise TranslationError("Proxy must be text, for example http://proxy:8080.")
        config = replace(config, proxy=value)
    elif key in ("hotkey_invoke", "hotkey_selection", "hotkey_screenshot",
                 "invoke", "selection", "screenshot"):
        field = key if key.startswith("hotkey_") else f"hotkey_{key}"
        if not isinstance(value, str):
            raise TranslationError("Hotkey must be text like Ctrl+Alt+Shift+T.")
        if value.strip():
            try:
                value = hotkeys.normalize_binding(value)
            except hotkeys.HotkeyError as error:
                raise TranslationError(str(error)) from None
        else:
            value = ""
        config = replace(config, **{field: value})
    else:
        raise TranslationError(f"Unknown setting: {key}")
    return save_settings(config, target)


def local_available():
    """True when the optional Argos Translate package can be imported."""
    try:
        return importlib.util.find_spec("argostranslate") is not None
    except (ImportError, ValueError):
        return False


def backend_status(config):
    """Short user-facing status for the selected translation backend."""
    if config.backend == "local":
        return ARGOS if local_available() else "Local (Argos not installed)"
    if config.backend == "online":
        return config.service()
    return f"{config.service()} (auto)"


def request_source(text, source, config):
    """Resolve ambiguous Han text for providers that cannot detect it themselves."""
    if source != "auto":
        return source
    if config.backend == "local" or config.service() == MEMORY:
        return han_hint(text)
    return "auto"


class TranslationBackend:
    """Small common interface for online and offline translation backends."""

    name = "backend"
    kind = "online"

    def translate(self, text, source, target, config):
        raise NotImplementedError


def parse_translation(data, source, target):
    lines = data["sentences"]

    def collect(key):
        return "".join(line.get(key) or "" for line in lines).strip()

    text = collect("trans")
    if not text:
        raise TranslationError("No translation came back. Try a shorter phrase.")
    if source == "auto":
        # Only Han text is sent in auto mode. Treat all Chinese variants as Chinese.
        source = "ja" if data.get("src") == "ja" else "zh-CN"
    return Translation(source, target, text, collect("translit"), collect("src_translit"))


def google(opener, text, source, target):
    params = urlencode({"client": "gtx", "sl": source, "tl": target,
                        "dt": ["t", "rm"], "dj": 1}, doseq=True)
    request = Request(f"{ENDPOINT}?{params}", data=urlencode({"q": text}).encode(),
                      headers={"User-Agent": "TrioTranslate/1.0"})
    with opener.open(request, timeout=10) as response:
        return parse_translation(json.load(response), source, target)


def han_hint(text):
    """Distinguish common Japanese spellings from Simplified Chinese."""
    if re.search(r"[駅図館読売語円気電車書聞買話東実楽広議働薬鉄関飯強際験]", text):
        return "ja"
    return "zh-CN"


def simplified(text):
    # Human translation matches may contain traditional forms even for zh-CN.
    command = os.getenv("OPENCC_BIN") or shutil.which("opencc")
    if command:
        try:
            result = subprocess.run([command, "-c", "t2s.json"], input=text,
                                    text=True, encoding="utf-8", capture_output=True,
                                    check=True, timeout=2)
            return result.stdout.strip() or text
        except (OSError, subprocess.SubprocessError):
            pass
    # Keep the common fallback useful on machines without OpenCC installed.
    return text.translate(str.maketrans({
        "圖": "图", "書": "书", "館": "馆", "學": "学", "習": "习",
        "語": "语", "國": "国", "體": "体", "這": "这", "個": "个",
        "會": "会", "來": "来", "發": "发", "現": "现", "時": "时",
        "間": "间", "門": "门", "電": "电", "車": "车", "裡": "里",
    }))


def mymemory(opener, text, source, target):
    if source == "auto":
        source = source_hint(text)
        if source == "auto":
            source = han_hint(text)
    if len(text.encode()) > 500 or "\n\n" in text:
        raise TranslationError("MyMemory accepts one short paragraph (500 UTF-8 bytes).")
    params = urlencode({"q": text, "langpair": f"{source}|{target}"})
    request = Request("https://api.mymemory.translated.net/get?" + params,
                      headers={"User-Agent": "TrioTranslate/1.0"})
    with opener.open(request, timeout=10) as response:
        data = json.load(response)
    if str(data["responseStatus"]) == "429" or data.get("quotaFinished"):
        raise TranslationError("MyMemory’s daily limit was reached. Try again later.")
    if str(data["responseStatus"]) != "200":
        raise TranslationError("MyMemory couldn’t translate this phrase. Check the source language.")
    translation = unescape(data["responseData"]["translatedText"]).strip()
    if not translation:
        raise TranslationError("No translation came back. Try a shorter phrase.")
    if target == "zh-CN":
        translation = simplified(translation)
    return Translation(source, target, translation, provider=MEMORY)


class OnlineBackend(TranslationBackend):
    name = "online"
    kind = "online"

    def translate(self, text, source, target, config):
        service = config.service()
        try:
            opener = build_opener(ProxyHandler({"https": config.proxy} if config.proxy else {}))
            if service == GOOGLE:
                try:
                    result = google(opener, text, source, target)
                except HTTPError as error:
                    if error.code not in (403, 429) or config.provider != "auto":
                        raise
                    error.close()
                    # Share the cooldown across launches, without storing any text.
                    try:
                        COOLDOWN.parent.mkdir(parents=True, exist_ok=True)
                        COOLDOWN.touch()
                    except OSError:
                        pass
                    service = MEMORY
            if service == MEMORY:
                result = mymemory(opener, text, source, target)
            return result
        except HTTPError as error:
            error.close()
            if error.code in (403, 429):
                raise TranslationError(f"{service} is limiting requests. Try again later.") from None
            raise TranslationError(f"{service} returned HTTP {error.code}. Try again.") from None
        except (HTTPException, OSError):
            hint = "Check your connection and proxy settings." if config.proxy else "Check your internet connection."
            raise TranslationError(f"Couldn’t reach {service}. {hint}") from None
        except (ValueError, KeyError, TypeError, AttributeError):
            raise TranslationError(f"Unexpected response from {service}. Try again later.") from None


_ARGOS_CODES = {
    "en": ("en",),
    "ja": ("ja",),
    "zh-CN": ("zh", "zh-cn", "zh_cn"),
}


def _load_argos():
    try:
        import argostranslate.translate as argos_translate
    except (ImportError, OSError):
        raise TranslationError(
            "Local translation needs the optional Argos Translate package. Install the "
            "Offline translation runtime feature in Trio's optional-feature installer "
            "(packaged builds), or run `pip install argostranslate` in a source checkout. "
            "The runtime does not include a language model: add one separately with Argos, "
            "then try again. Trio never downloads models automatically."
        ) from None
    return argos_translate


def _argos_language(languages, code):
    wanted = set(_ARGOS_CODES.get(code, (code.lower(),)))
    for language in languages:
        if str(getattr(language, "code", "")).lower() in wanted:
            return language
    return None


def _argos_package_hint(source, target):
    source_code = "zh" if source == "zh-CN" else source
    target_code = "zh" if target == "zh-CN" else target
    return f"translate-{source_code}_{target_code}"


class ArgosBackend(TranslationBackend):
    name = ARGOS
    kind = "local"

    def translate(self, text, source, target, config):
        argos_translate = _load_argos()
        if source == "auto":
            source = source_hint(text)
            if source == "auto":
                source = han_hint(text)
        try:
            languages = argos_translate.get_installed_languages()
        except Exception:
            raise TranslationError(
                "Argos Translate is installed but its local languages could not be read. "
                "Reinstall the Argos language package and try again."
            ) from None
        source_language = _argos_language(languages, source)
        target_language = _argos_language(languages, target)
        translation = None
        if source_language is not None and target_language is not None:
            try:
                translation = source_language.get_translation(target_language)
            except Exception:
                translation = None
        if translation is None:
            raise TranslationError(
                f"No local Argos Translate model for {LANGUAGES[source]} → {LANGUAGES[target]}. "
                f"Install the matching Argos language package (for example: `argospm update` then "
                f"`argospm install {_argos_package_hint(source, target)}`), then try again. "
                "Trio never downloads models automatically."
            )
        try:
            translated = translation.translate(text)
        except Exception:
            raise TranslationError(
                "Argos Translate couldn’t translate this text locally. "
                "Try a shorter phrase or another language pair."
            ) from None
        translated = (translated or "").strip()
        if not translated:
            raise TranslationError("No translation came back. Try a shorter phrase.")
        return Translation(source, target, translated, provider=ARGOS)


ONLINE = OnlineBackend()
LOCAL = ArgosBackend()


def translate(text, source, target, config=Settings()):
    text = text.strip()
    if not text or len(text) > LIMIT:
        raise TranslationError(f"Enter between 1 and {LIMIT:,} characters.")
    if target not in LANGUAGES or source not in (*LANGUAGES, "auto") or target == source:
        raise TranslationError("Choose a different source language.")
    mode = config.backend
    if mode not in BACKENDS:
        raise TranslationError("Choose translation backend auto, online or local.")
    if mode == "local":
        result = LOCAL.translate(text, source, target, config)
    elif mode == "online":
        result = ONLINE.translate(text, source, target, config)
    else:
        try:
            result = ONLINE.translate(text, source, target, config)
        except TranslationError as online_error:
            try:
                result = replace(LOCAL.translate(text, source, target, config), fallback=True)
            except TranslationError as local_error:
                raise TranslationError(
                    f"{online_error} Local fallback unavailable: {local_error}"
                ) from None
    return replace(result, reading=reading(result.text, target, result.reading),
                   source_reading=reading(text, result.source, result.source_reading))
