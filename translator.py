"""Translation and script detection for Trio Translate. No GUI dependencies."""

from dataclasses import dataclass, replace
from html import unescape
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

LANGUAGES = {"en": "English", "ja": "Japanese", "zh-CN": "Chinese"}
LIMIT = 4500


SETTINGS = settings_path()
COOLDOWN = cooldown_path()


def _user_dir(kind):
    """Backward-compatible wrapper used by integrations and older scripts."""
    return user_dir(kind)
GOOGLE = "Google Translate"
MEMORY = "MyMemory"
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


@dataclass(frozen=True)
class Settings:
    proxy: str = ""
    provider: str = "auto"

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


def settings(path=SETTINGS):
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        fallback = data.get("proxy", "")
        provider = data.get("provider", "auto")
        if not isinstance(fallback, str) or provider not in ("auto", "google", "mymemory"):
            raise ValueError
    except FileNotFoundError:
        fallback, provider = "", "auto"
    except (OSError, ValueError):
        raise TranslationError("Check trio-translate/settings.toml for invalid settings.") from None
    # niri and interactive shells can have different environments.
    proxy = (os.getenv("https_proxy") or os.getenv("HTTPS_PROXY") or
             os.getenv("http_proxy") or os.getenv("HTTP_PROXY") or fallback)
    return Settings(proxy, provider)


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


def translate(text, source, target, config=Settings()):
    text = text.strip()
    if not text or len(text) > LIMIT:
        raise TranslationError(f"Enter between 1 and {LIMIT:,} characters.")
    if target not in LANGUAGES or source not in (*LANGUAGES, "auto") or target == source:
        raise TranslationError("Choose a different source language.")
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
        return replace(result, reading=reading(result.text, target, result.reading),
                       source_reading=reading(text, result.source, result.source_reading))
    except HTTPError as error:
        error.close()
        if error.code in (403, 429):
            raise TranslationError(f"{service} is limiting requests. Try again later.") from None
        raise TranslationError(f"{service} returned HTTP {error.code}. Try again.") from None
    except (HTTPException, OSError):
        hint = "Check your connection and local proxy." if config.proxy else "Check your internet connection."
        raise TranslationError(f"Couldn’t reach {service}. {hint}") from None
    except (ValueError, KeyError, TypeError, AttributeError):
        raise TranslationError(f"Unexpected response from {service}. Try again later.") from None
