"""Verified in-app updates for packaged Trio Translate builds.

The update source is hard-coded to the official repository's ``latest``
release channel.  Remote manifest data is only used for version text and
checksum/size validation; asset URLs are always constructed locally from a
fixed repository URL and a whitelisted per-platform filename.  The downloaded
archive is verified with SHA-256, extracted with path-traversal and symlink
checks, and swapped into place after Trio exits by a small local helper
script.  A failed swap restores the previous version and records a message
for the next launch.
"""

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener
import zipfile

import build_info
import platforms
import runtime


REPOSITORY = "QLLLL07/trio-translate-cross-platform"
RELEASE_TAG = "latest"
RELEASES_BASE = (
    f"https://github.com/{REPOSITORY}/releases/download/{RELEASE_TAG}")
MANIFEST_URL = f"{RELEASES_BASE}/latest.json"
CHECKSUMS_URL = f"{RELEASES_BASE}/SHA256SUMS.txt"
MANIFEST_SCHEMA = 1
USER_AGENT = f"TrioTranslate/{build_info.VERSION} updater"
DEFAULT_TIMEOUT = 20
DOWNLOAD_TIMEOUT = 60
MAX_MANIFEST_BYTES = 256 * 1024
MAX_CHECKSUM_BYTES = 256 * 1024
MAX_ARCHIVE_BYTES = 1024 * 1024 * 1024
MAX_EXTRACTED_BYTES = 2 * 1024 * 1024 * 1024
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
COMMIT_RE = re.compile(r"^[0-9a-f]{7,40}$")
VERSION_RE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z._+-]{0,63}$")


class UpdateError(Exception):
    """A user-facing update failure with an actionable explanation."""


@dataclass(frozen=True)
class PlatformSpec:
    key: str
    asset: str
    archive: str
    root: str
    executable: tuple
    required_files: tuple = ()


PLATFORMS = {
    "windows-x86_64": PlatformSpec(
        key="windows-x86_64",
        asset="trio-translate-windows-x86_64.zip",
        archive="zip",
        root="TrioTranslate",
        executable=("TrioTranslate.exe",),
        required_files=("TrioTranslate.exe", "trio.svg"),
    ),
    "macos-arm64": PlatformSpec(
        key="macos-arm64",
        asset="trio-translate-macos-arm64.tar.gz",
        archive="tar.gz",
        root="Trio Translate.app",
        executable=("Contents", "MacOS", "TrioTranslate"),
        required_files=(
            "Contents/MacOS/TrioTranslate",
            "Contents/Info.plist",
        ),
    ),
    "macos-x86_64": PlatformSpec(
        key="macos-x86_64",
        asset="trio-translate-macos-x86_64.tar.gz",
        archive="tar.gz",
        root="Trio Translate.app",
        executable=("Contents", "MacOS", "TrioTranslate"),
        required_files=(
            "Contents/MacOS/TrioTranslate",
            "Contents/Info.plist",
        ),
    ),
    "linux-x86_64": PlatformSpec(
        key="linux-x86_64",
        asset="trio-translate-linux-x86_64.tar.gz",
        archive="tar.gz",
        root="TrioTranslate",
        executable=("TrioTranslate",),
        required_files=("TrioTranslate", "launch", "trio.svg"),
    ),
}


@dataclass(frozen=True)
class AssetInfo:
    name: str
    sha256: str
    size: int


@dataclass(frozen=True)
class UpdateInfo:
    platform_key: str
    current_version: str
    current_commit: str
    target_version: str
    target_commit: str
    release_tag: str
    available: bool
    asset: AssetInfo
    published_at: str = ""

    def target_label(self):
        if self.target_commit:
            return f"{self.target_version} ({self.target_commit[:7]})"
        return self.target_version


@dataclass(frozen=True)
class StagedUpdate:
    info: UpdateInfo
    spec: PlatformSpec
    target: Path
    staging_dir: Path
    new_root: Path


def _normalize_machine(machine):
    value = (machine or "").strip().lower()
    if value in ("x86_64", "amd64", "x64"):
        return "x86_64"
    if value in ("arm64", "aarch64"):
        return "arm64"
    return value


def _machine():
    if sys.platform == "win32":
        return os.getenv("PROCESSOR_ARCHITEW6432") or os.getenv(
            "PROCESSOR_ARCHITECTURE", "")
    try:
        return os.uname().machine
    except AttributeError:
        return ""


def platform_key(platform=None, machine=None):
    """Return the packaged artifact key for this OS/architecture."""
    platform = platform or sys.platform
    machine = _normalize_machine(machine if machine is not None else _machine())
    if platform == "win32" or platform == "windows":
        if machine != "x86_64":
            raise UpdateError(
                "Packaged Trio builds are only published for Windows x86_64. "
                f"This Windows machine reports {machine or 'an unknown architecture'}.")
        return "windows-x86_64"
    if platform == "darwin" or platform == "macos":
        if machine == "arm64":
            return "macos-arm64"
        if machine == "x86_64":
            return "macos-x86_64"
        raise UpdateError(
            "Packaged Trio builds are only published for macOS Apple Silicon "
            "(arm64) and Intel (x86_64). "
            f"This Mac reports {machine or 'an unknown architecture'}.")
    if str(platform).startswith("linux") or platform == "linux":
        if machine != "x86_64":
            raise UpdateError(
                "Packaged Trio builds are only published for Linux x86_64. "
                f"This Linux machine reports {machine or 'an unknown architecture'}.")
        return "linux-x86_64"
    raise UpdateError(f"In-app updates are not available on {platform}.")


def platform_spec(platform=None, machine=None):
    return PLATFORMS[platform_key(platform, machine)]


def current_platform_spec():
    return platform_spec(sys.platform, _machine())


def current_version():
    return {
        "version": str(getattr(build_info, "VERSION", "0.0.0")),
        "commit": str(getattr(build_info, "COMMIT", "") or ""),
        "channel": str(getattr(build_info, "CHANNEL", "source") or "source"),
        "release_tag": str(getattr(build_info, "RELEASE_TAG", "source") or "source"),
    }


def current_label():
    info = current_version()
    if info["commit"]:
        return f"{info['version']} ({info['commit'][:7]})"
    if runtime.is_frozen():
        return f"{info['version']} (development build)"
    return f"{info['version']} (source)"


def _parse_version(value):
    match = re.match(r"^v?(\d+)\.(\d+)\.(\d+)", str(value))
    if not match:
        return None
    return tuple(int(part) for part in match.groups())


def is_update_available(target_version, target_commit, current=None):
    """Compare a remote build record with the current build record."""
    current = current or current_version()
    local_version = str(current.get("version", ""))
    local_commit = str(current.get("commit", "") or "")
    target_version = str(target_version or "")
    target_commit = str(target_commit or "")
    remote_tuple = _parse_version(target_version)
    local_tuple = _parse_version(local_version)
    if remote_tuple is not None and local_tuple is not None:
        if remote_tuple > local_tuple:
            return True
        if remote_tuple < local_tuple:
            return False
    elif target_version != local_version:
        return target_version > local_version
    if target_commit != local_commit:
        return bool(target_commit)
    return False


def _error_url(error):
    reason = getattr(error, "reason", error)
    text = str(reason) or error.__class__.__name__
    return text[:160]


def _opener(proxy):
    if proxy:
        return build_opener(ProxyHandler({"http": proxy, "https": proxy}))
    return build_opener()


def _request(url):
    return Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": "application/json, text/plain, */*",
        "Cache-Control": "no-cache",
    })


def _read_url(url, limit, timeout=DEFAULT_TIMEOUT, proxy=""):
    try:
        with _opener(proxy).open(_request(url), timeout=timeout) as response:
            data = response.read(limit + 1)
    except HTTPError as error:
        code = error.code
        error.close()
        if code == 404:
            raise UpdateError(
                "The latest release channel has not been published yet "
                "(HTTP 404). Ask the maintainer to run the main build workflow, "
                "or download an installer from GitHub Releases.") from None
        if code in (403, 429):
            raise UpdateError(
                f"GitHub rate-limited the update request (HTTP {code}). "
                "Wait a few minutes, then try again.") from None
        raise UpdateError(
            f"The update server returned HTTP {code}. Try again later, or "
            "download the installer from GitHub Releases.") from None
    except (URLError, OSError, TimeoutError) as error:
        raise UpdateError(
            "Couldn't reach GitHub to check for updates. Check your internet "
            f"connection or proxy, then try again. ({_error_url(error)})") from None
    if len(data) > limit:
        raise UpdateError(
            "The update metadata was larger than expected and was rejected. "
            "Try again later.")
    return data


def _parse_checksums(text):
    digests = {}
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            continue
        digest, name = parts[0].lower(), parts[1].lstrip("*").strip()
        if not SHA256_RE.match(digest):
            continue
        if "/" in name or "\\" in name or name in (".", ".."):
            continue
        digests[name] = digest
    return digests


def _validate_manifest(data, spec, current):
    if not isinstance(data, dict):
        raise UpdateError("The latest update manifest is invalid. Try again later.")
    if data.get("schema") != MANIFEST_SCHEMA:
        raise UpdateError(
            "The latest update manifest uses an unsupported format. "
            "Update the installer from GitHub Releases.")
    if data.get("repository") != REPOSITORY:
        raise UpdateError(
            "The latest update manifest is from an unexpected repository and "
            "was rejected.")
    if data.get("channel") != "latest":
        raise UpdateError(
            "The latest update manifest is not for the latest channel and was "
            "rejected.")
    target_version = data.get("version")
    target_commit = data.get("commit")
    if not isinstance(target_version, str) or not VERSION_RE.match(target_version):
        raise UpdateError("The latest update manifest has an invalid version.")
    if not isinstance(target_commit, str) or not COMMIT_RE.match(target_commit.lower()):
        raise UpdateError("The latest update manifest is missing a valid build commit.")
    release_tag = data.get("release_tag", RELEASE_TAG)
    if not isinstance(release_tag, str) or not VERSION_RE.match(release_tag):
        release_tag = RELEASE_TAG
    published_at = data.get("published_at", "")
    if not isinstance(published_at, str):
        published_at = ""
    assets = data.get("assets")
    if not isinstance(assets, dict):
        raise UpdateError("The latest update manifest has no platform assets.")
    entry = assets.get(spec.key)
    if not isinstance(entry, dict):
        raise UpdateError(
            f"The latest release does not include a build for {spec.key}. "
            "Check that the main build workflow includes all supported platforms.")
    name = entry.get("name")
    if name != spec.asset:
        raise UpdateError(
            "The latest update manifest names an unexpected asset for this "
            "platform and was rejected.")
    digest = entry.get("sha256")
    if not isinstance(digest, str) or not SHA256_RE.match(digest.lower()):
        raise UpdateError("The latest update manifest has an invalid checksum.")
    size = entry.get("size")
    if isinstance(size, bool) or not isinstance(size, int) or not (0 < size <= MAX_ARCHIVE_BYTES):
        raise UpdateError("The latest update manifest has an invalid download size.")
    asset = AssetInfo(name=name, sha256=digest.lower(), size=size)
    available = is_update_available(
        target_version, target_commit.lower(), current=current)
    return UpdateInfo(
        platform_key=spec.key,
        current_version=current["version"],
        current_commit=current["commit"],
        target_version=target_version,
        target_commit=target_commit.lower(),
        release_tag=release_tag,
        available=available,
        asset=asset,
        published_at=published_at,
    )


def check_latest(proxy="", platform=None, machine=None):
    """Fetch and validate the latest channel manifest and checksum list."""
    spec = platform_spec(platform, _machine() if machine is None else machine)
    current = current_version()
    manifest_bytes = _read_url(
        MANIFEST_URL, MAX_MANIFEST_BYTES, proxy=proxy)
    try:
        manifest = json.loads(manifest_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise UpdateError(
            "The latest update manifest could not be read. Try again later.") from None
    info = _validate_manifest(manifest, spec, current)
    checksum_bytes = _read_url(
        CHECKSUMS_URL, MAX_CHECKSUM_BYTES, proxy=proxy)
    try:
        checksum_text = checksum_bytes.decode("utf-8")
    except UnicodeDecodeError:
        raise UpdateError(
            "The latest checksum file could not be read. Try again later.") from None
    checksums = _parse_checksums(checksum_text)
    if checksums.get(info.asset.name) != info.asset.sha256:
        raise UpdateError(
            "The latest update manifest and checksum file do not match. "
            "Nothing will be installed; try again later.")
    return info


def _download_to_file(info, destination, proxy="", progress=None):
    url = f"{RELEASES_BASE}/{info.asset.name}"
    digest = hashlib.sha256()
    total = 0
    try:
        with _opener(proxy).open(
                _request(url), timeout=DOWNLOAD_TIMEOUT) as response:
            with destination.open("wb") as output:
                while True:
                    chunk = response.read(1024 * 256)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > info.asset.size:
                        raise UpdateError(
                            "The downloaded update exceeded its expected size "
                            "and was rejected. Nothing was installed.")
                    digest.update(chunk)
                    output.write(chunk)
                    if progress is not None:
                        try:
                            progress(total, info.asset.size)
                        except Exception:
                            pass
    except UpdateError:
        raise
    except HTTPError as error:
        code = error.code
        error.close()
        raise UpdateError(
            f"Downloading the update failed with HTTP {code}. Nothing was "
            "installed; try again later.") from None
    except (URLError, OSError, TimeoutError) as error:
        raise UpdateError(
            "Downloading the update was interrupted. Nothing was installed; "
            f"check your connection and try again. ({_error_url(error)})") from None
    if total != info.asset.size:
        raise UpdateError(
            "The downloaded update was incomplete. Nothing was installed; "
            "check your connection and try again.")
    if digest.hexdigest() != info.asset.sha256:
        raise UpdateError(
            "The downloaded update did not match its SHA-256 checksum. "
            "Nothing was installed; try again from a stable connection.")


def _archive_member_parts(name):
    if not isinstance(name, str) or "\x00" in name:
        raise UpdateError("The downloaded update archive contains an invalid path.")
    cleaned = name
    while cleaned.endswith("/"):
        cleaned = cleaned[:-1]
    if not cleaned:
        raise UpdateError("The downloaded update archive contains an invalid path.")
    if "\\" in cleaned or cleaned.startswith("/"):
        raise UpdateError("The downloaded update archive contains an unsafe path.")
    if re.match(r"^[A-Za-z]:", cleaned):
        raise UpdateError("The downloaded update archive contains an unsafe path.")
    parts = cleaned.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise UpdateError("The downloaded update archive contains an unsafe path.")
    return parts


def _validate_member_root(parts, spec):
    if parts[0] != spec.root:
        raise UpdateError(
            "The downloaded update archive has an unexpected top-level layout "
            "and was rejected.")


def _safe_link_target(link_relative_parts, target, root_dir):
    if not target or "\x00" in target or target.startswith("/") or "\\" in target:
        raise UpdateError(
            "The downloaded update archive contains an unsafe symbolic link.")
    if re.match(r"^[A-Za-z]:", target):
        raise UpdateError(
            "The downloaded update archive contains an unsafe symbolic link.")
    parent_parts = list(link_relative_parts[:-1])
    for part in target.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if not parent_parts:
                raise UpdateError(
                    "The downloaded update archive contains a symbolic link "
                    "outside the app folder.")
            parent_parts.pop()
        else:
            parent_parts.append(part)
    candidate = root_dir.joinpath(*parent_parts)
    try:
        resolved = candidate.resolve(strict=False)
        root_resolved = root_dir.resolve(strict=False)
        resolved.relative_to(root_resolved)
    except (OSError, ValueError):
        raise UpdateError(
            "The downloaded update archive contains a symbolic link outside "
            "the app folder.") from None
    except RuntimeError:
        raise UpdateError(
            "The downloaded update archive contains an invalid symbolic link.") from None
    return target


def _extract_tar(archive_path, destination, spec):
    root_dir = destination / spec.root
    total = 0
    seen = set()
    pending_links = []
    with tarfile.open(archive_path, mode="r:gz") as archive:
        for member in archive.getmembers():
            parts = _archive_member_parts(member.name)
            _validate_member_root(parts, spec)
            relative = PurePosixPath(*parts)
            if str(relative) in seen:
                raise UpdateError(
                    "The downloaded update archive contains duplicate entries.")
            seen.add(str(relative))
            target = destination.joinpath(*parts)
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
            except OSError as error:
                raise UpdateError(
                    f"Couldn't unpack the update: {error}") from None
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            if member.issym():
                link_target = _safe_link_target(parts[1:], member.linkname, root_dir)
                pending_links.append(("symlink", target, link_target))
                continue
            if member.islnk():
                link_parts = _archive_member_parts(member.linkname)
                _validate_member_root(link_parts, spec)
                link_target = destination.joinpath(*link_parts)
                pending_links.append(("hardlink", target, link_target))
                continue
            if not member.isfile():
                raise UpdateError(
                    "The downloaded update archive contains an unsupported "
                    "file type and was rejected.")
            total += max(0, int(member.size))
            if total > MAX_EXTRACTED_BYTES:
                raise UpdateError(
                    "The downloaded update is too large when unpacked and was rejected.")
            source = archive.extractfile(member)
            if source is None:
                raise UpdateError("The downloaded update archive is incomplete.")
            with source, target.open("wb") as output:
                shutil.copyfileobj(source, output, length=1024 * 256)
            mode = member.mode & 0o777
            if not mode:
                mode = 0o644
            try:
                target.chmod(mode)
            except OSError:
                pass
    for kind, target, link_target in pending_links:
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            if kind == "symlink":
                if target.exists() or target.is_symlink():
                    target.unlink()
                os.symlink(link_target, target)
            else:
                if not link_target.is_file():
                    raise UpdateError(
                        "The downloaded update archive contains an invalid hard link.")
                os.link(link_target, target)
        except UpdateError:
            raise
        except OSError as error:
            raise UpdateError(f"Couldn't unpack the update: {error}") from None


def _zip_is_symlink(info):
    mode = info.external_attr >> 16
    return stat.S_ISLNK(mode)


def _zip_is_dir(info):
    return info.is_dir() or stat.S_ISDIR(info.external_attr >> 16)


def _zip_is_regular(info):
    mode = info.external_attr >> 16
    if mode and stat.S_IFMT(mode) not in (0, stat.S_IFREG):
        return False
    return not _zip_is_dir(info) and not _zip_is_symlink(info)


def _extract_zip(archive_path, destination, spec):
    root_dir = destination / spec.root
    total = 0
    seen = set()
    with zipfile.ZipFile(archive_path) as archive:
        infos = archive.infolist()
        for info in infos:
            parts = _archive_member_parts(info.filename)
            _validate_member_root(parts, spec)
            relative = PurePosixPath(*parts)
            if str(relative) in seen:
                raise UpdateError(
                    "The downloaded update archive contains duplicate entries.")
            seen.add(str(relative))
            target = destination.joinpath(*parts)
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
            except OSError as error:
                raise UpdateError(
                    f"Couldn't unpack the update: {error}") from None
            if _zip_is_dir(info):
                target.mkdir(parents=True, exist_ok=True)
                continue
            if _zip_is_symlink(info):
                if info.file_size > 4096:
                    raise UpdateError(
                        "The downloaded update archive contains an oversized "
                        "symbolic link and was rejected.")
                try:
                    link_text = archive.read(info).decode("utf-8")
                except (UnicodeDecodeError, OSError, KeyError):
                    raise UpdateError(
                        "The downloaded update archive contains an invalid "
                        "symbolic link.") from None
                link_target = _safe_link_target(parts[1:], link_text, root_dir)
                try:
                    os.symlink(link_target, target)
                except OSError as error:
                    raise UpdateError(f"Couldn't unpack the update: {error}") from None
                continue
            if not _zip_is_regular(info):
                raise UpdateError(
                    "The downloaded update archive contains an unsupported "
                    "file type and was rejected.")
            total += max(0, int(info.file_size))
            if total > MAX_EXTRACTED_BYTES:
                raise UpdateError(
                    "The downloaded update is too large when unpacked and was rejected.")
            try:
                with archive.open(info) as source, target.open("wb") as output:
                    shutil.copyfileobj(source, output, length=1024 * 256)
            except OSError as error:
                raise UpdateError(f"Couldn't unpack the update: {error}") from None
            mode = (info.external_attr >> 16) & 0o777
            if not mode:
                mode = 0o644
            try:
                target.chmod(mode)
            except OSError:
                pass


def extract_update_archive(archive_path, destination, spec):
    """Safely extract a whitelisted platform archive into ``destination``."""
    destination = Path(destination)
    if spec.archive == "zip":
        _extract_zip(Path(archive_path), destination, spec)
    else:
        _extract_tar(Path(archive_path), destination, spec)
    new_root = destination / spec.root
    root_resolved = destination.resolve()
    try:
        new_root.resolve().relative_to(root_resolved)
    except (OSError, ValueError):
        raise UpdateError(
            "The downloaded update archive has an unsafe layout and was rejected.") from None
    if new_root.is_symlink() or not new_root.is_dir():
        raise UpdateError(
            "The downloaded update archive does not contain the expected app folder.")
    for relative in spec.required_files:
        candidate = new_root.joinpath(*PurePosixPath(relative).parts)
        try:
            candidate.resolve().relative_to(new_root.resolve())
        except (OSError, ValueError):
            raise UpdateError(
                "The downloaded update archive has an unsafe layout and was rejected.") from None
        if not candidate.is_file():
            raise UpdateError(
                "The downloaded update archive is incomplete: "
                f"{relative} is missing. Nothing was installed.")
    executable = new_root.joinpath(*spec.executable)
    if not executable.is_file():
        raise UpdateError(
            "The downloaded update archive does not contain the Trio executable. "
            "Nothing was installed.")
    if sys.platform != "win32" and spec.key != "windows-x86_64":
        try:
            executable.chmod(executable.stat().st_mode | 0o111)
        except OSError as error:
            raise UpdateError(f"Couldn't mark the update executable: {error}") from None
    if spec.key.startswith("macos-"):
        info_plist = new_root / "Contents/Info.plist"
        try:
            plist_text = info_plist.read_text(encoding="utf-8", errors="replace")
        except OSError as error:
            raise UpdateError(f"Couldn't read the macOS app metadata: {error}") from None
        if "local.trio.Translate" not in plist_text:
            raise UpdateError(
                "The downloaded macOS app has an unexpected bundle identifier "
                "and was rejected.")
    return new_root


def stage_update(info, proxy="", progress=None):
    """Download, verify and unpack an update next to the running app."""
    if not runtime.is_frozen():
        raise UpdateError(
            "One-click updates replace the installed app package. This copy is "
            "running from source; download the packaged installer from "
            "GitHub Releases to use in-app updates.")
    spec = current_platform_spec()
    if info.platform_key != spec.key:
        raise UpdateError(
            "The update was prepared for a different platform and was rejected.")
    if not isinstance(info.asset, AssetInfo) or info.asset.name != spec.asset:
        raise UpdateError(
            "The update names an unexpected asset for this platform and was rejected.")
    if (not isinstance(info.asset.sha256, str)
            or not SHA256_RE.match(info.asset.sha256)):
        raise UpdateError(
            "The update has an invalid SHA-256 checksum and was rejected.")
    if (isinstance(info.asset.size, bool)
            or not isinstance(info.asset.size, int)
            or not (0 < info.asset.size <= MAX_ARCHIVE_BYTES)):
        raise UpdateError(
            "The update has an invalid download size and was rejected.")
    target = runtime.app_root()
    try:
        target = target.resolve()
    except OSError:
        pass
    if not target.exists() or not target.is_dir():
        raise UpdateError(
            f"Couldn't find the installed app folder at {target}. Reinstall "
            "Trio with the installer from GitHub Releases.")
    staging_dir = None
    try:
        try:
            staging_dir = Path(tempfile.mkdtemp(
                prefix=".trio-update-", dir=str(target.parent)))
        except OSError as error:
            raise UpdateError(
                "Couldn't create a staging folder next to the app. Check "
                f"write permission for {target.parent} and free disk space. "
                f"({error})") from None
        try:
            staging_dir.chmod(0o700)
        except OSError:
            pass
        archive_path = staging_dir / "download.bin"
        _download_to_file(info, archive_path, proxy=proxy, progress=progress)
        extracted = staging_dir / "extracted"
        extracted.mkdir(mode=0o700)
        new_root = extract_update_archive(archive_path, extracted, spec)
        try:
            archive_path.unlink()
        except OSError:
            pass
        return StagedUpdate(
            info=info,
            spec=spec,
            target=target,
            staging_dir=staging_dir,
            new_root=new_root,
        )
    except Exception:
        if staging_dir is not None:
            shutil.rmtree(staging_dir, ignore_errors=True)
        raise


def updates_dir():
    path = platforms.updates_dir()
    try:
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
    except OSError as error:
        raise UpdateError(
            f"Couldn't create the update status folder {path}: {error}") from None
    return path


def update_error_file():
    return updates_dir() / "update-error.txt"


def consume_update_failure():
    """Read and clear messages left by a failed update or uninstall helper."""
    messages = []
    for name in ("update-error.txt", "uninstall-error.txt"):
        path = platforms.updates_dir() / name
        try:
            text = path.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            continue
        try:
            path.unlink()
        except OSError:
            pass
        if text:
            messages.append(text)
    return " ".join(messages)[:1000]


def _process_alive(pid):
    if not pid or pid <= 0:
        return False
    if sys.platform == "win32":
        try:
            import ctypes
            import ctypes.wintypes as wintypes
            kernel32 = ctypes.windll.kernel32
            kernel32.OpenProcess.argtypes = [
                wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            kernel32.OpenProcess.restype = wintypes.HANDLE
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL
            handle = kernel32.OpenProcess(0x1000, False, int(pid))
            if not handle:
                return False
            kernel32.CloseHandle(handle)
            return True
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _windows_process_path(pid):
    try:
        import ctypes
        import ctypes.wintypes as wintypes
        kernel32 = ctypes.windll.kernel32
        kernel32.OpenProcess.argtypes = [
            wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        kernel32.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD)]
        kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return ""
        try:
            size = wintypes.DWORD(32768)
            buffer = ctypes.create_unicode_buffer(size.value)
            if kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
                return buffer.value
            return ""
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        return ""


def _mac_process_path(pid):
    import ctypes
    import ctypes.util
    for library in (
            ctypes.util.find_library("proc"),
            "/usr/lib/libproc.dylib",
            "/usr/lib/libSystem.B.dylib"):
        if not library:
            continue
        try:
            libproc = ctypes.CDLL(library)
            proc_pidpath = libproc.proc_pidpath
            proc_pidpath.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
            proc_pidpath.restype = ctypes.c_int
            buffer = ctypes.create_string_buffer(4096)
            length = proc_pidpath(int(pid), buffer, ctypes.sizeof(buffer))
            if length > 0:
                return buffer.value.decode("utf-8", errors="replace")
        except Exception:
            continue
    try:
        result = subprocess.run(
            ["ps", "-p", str(int(pid)), "-o", "comm="],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=3)
        return result.stdout.decode("utf-8", errors="replace").strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _process_path(pid):
    if sys.platform == "win32":
        return _windows_process_path(pid)
    if sys.platform == "darwin":
        return _mac_process_path(pid)
    if sys.platform.startswith("linux"):
        try:
            return os.readlink(f"/proc/{int(pid)}/exe")
        except OSError:
            return ""
    try:
        result = subprocess.run(
            ["ps", "-p", str(int(pid)), "-o", "comm="],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=3)
        return result.stdout.decode("utf-8", errors="replace").strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _path_within(path, root):
    try:
        Path(path).resolve().relative_to(Path(root).resolve())
        return True
    except (OSError, ValueError):
        return False


def running_service_pid(target=None):
    """Return the Trio shortcut service PID only when it runs from this app."""
    path = platforms.service_pid_path()
    try:
        pid = int(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None
    if not _process_alive(pid):
        return None
    target = Path(target) if target is not None else runtime.app_root()
    process = _process_path(pid)
    if process and _path_within(process, target):
        return pid
    if process and sys.platform == "darwin":
        # On macOS ``comm`` is the executable inside Contents/MacOS.
        expected = target / "Contents/MacOS/TrioTranslate"
        try:
            candidate = Path(process)
            if not candidate.is_absolute():
                candidate = expected.parent / candidate
            if candidate.resolve() == expected.resolve():
                return pid
        except OSError:
            pass
    return None


_POSIX_UPDATE_SCRIPT = r'''#!/bin/sh
# Generated locally by Trio Translate to finish an update after the app exits.
set -u

APP="$1"
NEW="$2"
BACKUP="$3"
EXE="$4"
OLD_PID="$5"
SERVICE_PID="$6"
ERROR_FILE="$7"
STAGE_DIR="$8"
PLATFORM="$9"
MOVED_OLD=""
MOVED_NEW=""

process_running() {
    pid="$1"
    kill -0 "$pid" 2>/dev/null || return 1
    if [ -r "/proc/$pid/stat" ]; then
        state=$(awk '{ print $3 }' "/proc/$pid/stat" 2>/dev/null || true)
        [ "$state" = "Z" ] && return 1
    elif command -v ps >/dev/null 2>&1; then
        state=$(ps -p "$pid" -o stat= 2>/dev/null | tr -d ' ')
        case "$state" in
            Z*) return 1 ;;
        esac
    fi
    return 0
}

wait_pid() {
    pid="$1"
    limit="$2"
    i=0
    while process_running "$pid"; do
        i=$((i + 1))
        if [ "$i" -ge "$limit" ]; then
            return 1
        fi
        sleep 0.2
    done
    return 0
}

launch_app() {
    exe="$1"
    if [ "$PLATFORM" = "macos" ] && [ -d "$APP" ] && command -v open >/dev/null 2>&1; then
        open -na "$APP" >/dev/null 2>&1 &
    elif [ -x "$exe" ]; then
        ( cd "$(dirname "$exe")" 2>/dev/null || exit 0
          if command -v nohup >/dev/null 2>&1; then
              nohup "$exe" >/dev/null 2>&1 &
          else
              "$exe" >/dev/null 2>&1 &
          fi )
    fi
}

fail_update() {
    message="$1"
    if [ -n "$MOVED_OLD" ] && [ -d "$BACKUP" ]; then
        if [ -e "$APP" ]; then
            rm -rf "$APP" 2>/dev/null || true
        fi
        mv "$BACKUP" "$APP" 2>/dev/null || true
    fi
    if [ -n "$STAGE_DIR" ]; then
        rm -rf "$STAGE_DIR" 2>/dev/null || true
    fi
    printf '%s\n' "$message" > "$ERROR_FILE" 2>/dev/null || true
    launch_app "$EXE"
    exit 1
}

if [ -n "$SERVICE_PID" ]; then
    kill -TERM "$SERVICE_PID" 2>/dev/null || true
    if ! wait_pid "$SERVICE_PID" 75; then
        kill -KILL "$SERVICE_PID" 2>/dev/null || true
        if ! wait_pid "$SERVICE_PID" 25; then
            fail_update "The Trio shortcut service was still running after waiting, so the update was cancelled. Your current version is unchanged. Close any other Trio windows, then try the update again."
        fi
    fi
fi
if [ -n "$OLD_PID" ]; then
    if ! wait_pid "$OLD_PID" 600; then
        fail_update "The current Trio window was still running after waiting, so the update was cancelled. Your current version is unchanged. Close any other Trio windows, then try the update again."
    fi
fi
if [ -e "$APP" ]; then
    if ! mv "$APP" "$BACKUP" 2>/dev/null; then
        fail_update "Couldn't move the current Trio app aside to install the update. Close any other running Trio windows, check write permission for the app folder, then try again."
    fi
    MOVED_OLD=1
fi
if ! mv "$NEW" "$APP" 2>/dev/null; then
    fail_update "Couldn't put the downloaded update in place. The previous version was restored. Check free disk space and write permission, then try again."
fi
MOVED_NEW=1
if [ ! -f "$EXE" ] || [ ! -x "$EXE" ]; then
    fail_update "The downloaded update is incomplete (the Trio executable is missing). The previous version was restored. Download the update again."
fi
if [ -n "$SERVICE_PID" ]; then
    ( cd "$(dirname "$EXE")" 2>/dev/null || exit 0
      if command -v nohup >/dev/null 2>&1; then
          nohup "$EXE" --service >/dev/null 2>&1 &
      else
          "$EXE" --service >/dev/null 2>&1 &
      fi )
fi
launch_app "$EXE"
if [ -n "$STAGE_DIR" ]; then
    rm -rf "$STAGE_DIR" 2>/dev/null || true
fi
if [ -n "$MOVED_OLD" ] && [ -d "$BACKUP" ]; then
    rm -rf "$BACKUP" 2>/dev/null || true
fi
rm -f "$ERROR_FILE" 2>/dev/null || true
rm -f "$0" 2>/dev/null || true
exit 0
'''


_POSIX_UNINSTALL_SCRIPT = r'''#!/bin/sh
# Generated locally by Trio Translate to remove its own installed files.
set -u
APP="$1"
OLD_PID="$2"
SERVICE_PID="$3"
ERROR_FILE="$4"
process_running() {
    pid="$1"
    kill -0 "$pid" 2>/dev/null || return 1
    if [ -r "/proc/$pid/stat" ]; then
        state=$(awk '{ print $3 }' "/proc/$pid/stat" 2>/dev/null || true)
        [ "$state" = "Z" ] && return 1
    elif command -v ps >/dev/null 2>&1; then
        state=$(ps -p "$pid" -o stat= 2>/dev/null | tr -d ' ')
        case "$state" in
            Z*) return 1 ;;
        esac
    fi
    return 0
}
wait_pid() {
    pid="$1"
    limit="$2"
    i=0
    while process_running "$pid"; do
        i=$((i + 1))
        if [ "$i" -ge "$limit" ]; then
            return 1
        fi
        sleep 0.2
    done
    return 0
}
fail_uninstall() {
    printf '%s\n' "$1" > "$ERROR_FILE" 2>/dev/null || true
    exit 1
}
if [ -n "$SERVICE_PID" ]; then
    kill -TERM "$SERVICE_PID" 2>/dev/null || true
    if ! wait_pid "$SERVICE_PID" 75; then
        kill -KILL "$SERVICE_PID" 2>/dev/null || true
        if ! wait_pid "$SERVICE_PID" 25; then
            fail_uninstall "The Trio shortcut service was still running after waiting (PID $SERVICE_PID), so uninstalling was cancelled and no app files were removed. Close Trio, stop the shortcut service, and run the uninstall again."
        fi
    fi
fi
if [ -n "$OLD_PID" ]; then
    if ! wait_pid "$OLD_PID" 600; then
        fail_uninstall "Trio is still running (PID $OLD_PID), so uninstalling was cancelled and no app files were removed. Close all Trio windows and run the uninstall again."
    fi
fi
if [ -e "$APP" ]; then
    if ! rm -rf "$APP" 2>/dev/null; then
        fail_uninstall "Couldn't remove the Trio app folder at $APP. Close Trio and remove it manually."
    fi
fi
rm -f "$ERROR_FILE" 2>/dev/null || true
rm -f "$0" 2>/dev/null || true
exit 0
'''


_POWERSHELL_UPDATE_SCRIPT = r'''# Generated locally by Trio Translate to finish an update after the app exits.
$ErrorActionPreference = "Stop"
$App = $env:TRIO_UPDATE_APP
$New = $env:TRIO_UPDATE_NEW
$Backup = $env:TRIO_UPDATE_BACKUP
$Exe = $env:TRIO_UPDATE_EXE
$OldPid = $env:TRIO_UPDATE_OLD_PID
$ServicePid = $env:TRIO_UPDATE_SERVICE_PID
$ErrorFile = $env:TRIO_UPDATE_ERROR_FILE
$StageDir = $env:TRIO_UPDATE_STAGE_DIR
$script:movedOld = $false
$script:movedNew = $false
$script:serviceStopped = $false

function Launch-App([string]$exePath) {
    if (-not $exePath) { return }
    if (Test-Path -LiteralPath $exePath) {
        try {
            Start-Process -FilePath $exePath -WorkingDirectory (Split-Path -Parent $exePath) | Out-Null
        } catch {}
    }
}

function Start-TrioService([string]$exePath) {
    if (-not $exePath) { return }
    if (Test-Path -LiteralPath $exePath) {
        try {
            Start-Process -FilePath $exePath -ArgumentList '--service' -WorkingDirectory (Split-Path -Parent $exePath) -WindowStyle Hidden | Out-Null
        } catch {}
    }
}

function Fail-Update([string]$message) {
    if ($script:movedOld -and (Test-Path -LiteralPath $Backup)) {
        if (Test-Path -LiteralPath $App) {
            Remove-Item -LiteralPath $App -Recurse -Force -ErrorAction SilentlyContinue
        }
        try {
            Move-Item -LiteralPath $Backup -Destination $App -Force -ErrorAction Stop
        } catch {}
    }
    if ($StageDir) {
        Remove-Item -LiteralPath $StageDir -Recurse -Force -ErrorAction SilentlyContinue
    }
    try {
        Set-Content -LiteralPath $ErrorFile -Value $message -Encoding UTF8 -ErrorAction Stop
    } catch {}
    if ($script:serviceStopped) {
        Start-TrioService $Exe
    }
    Launch-App $Exe
    exit 1
}

if ($OldPid -match '^[0-9]+$') {
    $deadline = (Get-Date).AddSeconds(120)
    while ((Get-Date) -lt $deadline) {
        $process = Get-Process -Id ([int]$OldPid) -ErrorAction SilentlyContinue
        if (-not $process) { break }
        Start-Sleep -Milliseconds 200
    }
    if (Get-Process -Id ([int]$OldPid) -ErrorAction SilentlyContinue) {
        Fail-Update "The current Trio window was still running after waiting, so the update was cancelled. Your current version is unchanged. Close any other Trio windows, then try the update again."
    }
}
if ($ServicePid -match '^[0-9]+$') {
    Stop-Process -Id ([int]$ServicePid) -Force -ErrorAction SilentlyContinue
    $deadline = (Get-Date).AddSeconds(15)
    while ((Get-Date) -lt $deadline) {
        $process = Get-Process -Id ([int]$ServicePid) -ErrorAction SilentlyContinue
        if (-not $process) { break }
        Start-Sleep -Milliseconds 200
    }
    if (Get-Process -Id ([int]$ServicePid) -ErrorAction SilentlyContinue) {
        Fail-Update "The Trio shortcut service was still running after waiting, so the update was cancelled. Your current version is unchanged. Close any other Trio windows, then try the update again."
    }
    $script:serviceStopped = $true
}
try {
    if (Test-Path -LiteralPath $App) {
        Move-Item -LiteralPath $App -Destination $Backup -Force -ErrorAction Stop
        $script:movedOld = $true
    }
} catch {
    Fail-Update "Couldn't move the current Trio app aside to install the update. Close any other running Trio windows, check write permission for the app folder, then try again."
}
try {
    Move-Item -LiteralPath $New -Destination $App -Force -ErrorAction Stop
    $script:movedNew = $true
} catch {
    Fail-Update "Couldn't put the downloaded update in place. The previous version was restored. Check free disk space and write permission, then try again."
}
if (-not (Test-Path -LiteralPath $Exe)) {
    Fail-Update "The downloaded update is incomplete (the Trio executable is missing). The previous version was restored. Download the update again."
}
$working = Split-Path -Parent $Exe
if ($script:serviceStopped) {
    Start-TrioService $Exe
}
try {
    Start-Process -FilePath $Exe -WorkingDirectory $working | Out-Null
} catch {
    Fail-Update "The update was installed but Trio couldn't restart. Start it from the Start Menu, or download the installer again."
}
if ($StageDir) {
    Remove-Item -LiteralPath $StageDir -Recurse -Force -ErrorAction SilentlyContinue
}
if ($script:movedOld -and (Test-Path -LiteralPath $Backup)) {
    Remove-Item -LiteralPath $Backup -Recurse -Force -ErrorAction SilentlyContinue
}
Remove-Item -LiteralPath $ErrorFile -Force -ErrorAction SilentlyContinue
Remove-Item -LiteralPath $PSCommandPath -Force -ErrorAction SilentlyContinue
exit 0
'''


_POWERSHELL_UNINSTALL_SCRIPT = r'''# Generated locally by Trio Translate to remove its own installed files.
$ErrorActionPreference = "Stop"
$App = $env:TRIO_UNINSTALL_APP
$OldPid = $env:TRIO_UNINSTALL_OLD_PID
$ServicePid = $env:TRIO_UNINSTALL_SERVICE_PID
$ErrorFile = $env:TRIO_UNINSTALL_ERROR_FILE
function Fail-Uninstall([string]$message) {
    try {
        Set-Content -LiteralPath $ErrorFile -Value $message -Encoding UTF8 -ErrorAction Stop
    } catch {}
    exit 1
}
if ($OldPid -match '^[0-9]+$') {
    $deadline = (Get-Date).AddSeconds(120)
    while ((Get-Date) -lt $deadline) {
        $process = Get-Process -Id ([int]$OldPid) -ErrorAction SilentlyContinue
        if (-not $process) { break }
        Start-Sleep -Milliseconds 200
    }
    if (Get-Process -Id ([int]$OldPid) -ErrorAction SilentlyContinue) {
        Fail-Uninstall "Trio is still running (PID $OldPid), so uninstalling was cancelled and no app files were removed. Close all Trio windows and run the uninstall again."
    }
}
if ($ServicePid -match '^[0-9]+$') {
    Stop-Process -Id ([int]$ServicePid) -Force -ErrorAction SilentlyContinue
    $deadline = (Get-Date).AddSeconds(15)
    while ((Get-Date) -lt $deadline) {
        $process = Get-Process -Id ([int]$ServicePid) -ErrorAction SilentlyContinue
        if (-not $process) { break }
        Start-Sleep -Milliseconds 200
    }
    if (Get-Process -Id ([int]$ServicePid) -ErrorAction SilentlyContinue) {
        Fail-Uninstall "The Trio shortcut service is still running (PID $ServicePid), so uninstalling was cancelled and no app files were removed. Close Trio, stop the shortcut service, and run the uninstall again."
    }
}
if (Test-Path -LiteralPath $App) {
    try {
        Remove-Item -LiteralPath $App -Recurse -Force -ErrorAction Stop
    } catch {
        Fail-Uninstall "Couldn't remove the Trio app folder at $App. Close Trio and remove it manually."
    }
}
Remove-Item -LiteralPath $ErrorFile -Force -ErrorAction SilentlyContinue
Remove-Item -LiteralPath $PSCommandPath -Force -ErrorAction SilentlyContinue
exit 0
'''


def _write_helper(path, text):
    path.write_text(text, encoding="utf-8", newline="\n")
    if sys.platform != "win32":
        try:
            path.chmod(0o700)
        except OSError:
            pass


def _powershell_executable():
    for name in ("powershell.exe", "powershell", "pwsh.exe", "pwsh"):
        found = shutil.which(name)
        if found:
            return found
    system_root = os.getenv("SystemRoot", r"C:\Windows")
    candidate = Path(system_root) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    if candidate.is_file():
        return str(candidate)
    return None


def _spawn_detached(command, env=None):
    options = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
        # The helper renames/replaces the app folder.  On Windows a process
        # whose working directory is inside that folder blocks the rename, so
        # never inherit the app directory as the helper's cwd.
        "cwd": tempfile.gettempdir(),
    }
    if env is not None:
        options["env"] = env
    if sys.platform == "win32":
        options["creationflags"] = (
            getattr(subprocess, "CREATE_NO_WINDOW", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        )
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= 1  # STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = 0  # SW_HIDE
        options["startupinfo"] = startupinfo
    else:
        options["start_new_session"] = True
    return subprocess.Popen(command, **options)


def schedule_install(staged, app_pid=None):
    """Spawn a local helper that swaps the staged update after Trio exits."""
    if not runtime.is_frozen():
        raise UpdateError(
            "One-click updates only run from the installed packaged app.")
    spec = current_platform_spec()
    if staged.spec.key != spec.key:
        raise UpdateError(
            "The staged update was prepared for a different platform and was rejected.")
    try:
        target = runtime.app_root().resolve()
        staged_target = Path(staged.target).resolve()
        staging_dir = Path(staged.staging_dir).resolve()
        new_root = Path(staged.new_root).resolve()
    except OSError as error:
        raise UpdateError(f"Couldn't validate the staged update: {error}") from None
    if staged_target != target:
        raise UpdateError(
            "The staged update target does not match the running app.")
    if new_root.parent.parent != staging_dir:
        raise UpdateError("The staged update folder is in an unexpected location.")
    try:
        new_root.relative_to(staging_dir)
    except ValueError:
        raise UpdateError(
            "The staged update folder is in an unexpected location.") from None
    if staging_dir.parent != target.parent:
        raise UpdateError(
            "The staged update is on a different filesystem from the app. "
            "Try updating again.")
    if not staging_dir.name.startswith(".trio-update-"):
        raise UpdateError("The staged update folder is in an unexpected location.")
    if not new_root.joinpath(*spec.executable).is_file():
        raise UpdateError(
            "The staged update is incomplete (the Trio executable is missing). "
            "Try updating again.")
    backup = target.parent / f".{target.name}.trio-backup-{int(time.time())}-{os.getpid()}"
    final_executable = target.joinpath(*spec.executable)
    helper = None
    error_file = None
    try:
        attempts = 0
        while backup.exists() and attempts < 20:
            attempts += 1
            backup = target.parent / (
                f".{target.name}.trio-backup-{int(time.time())}-{os.getpid()}-{attempts}")
        error_file = update_error_file()
        try:
            error_file.unlink()
        except OSError:
            pass
        service_pid = running_service_pid(target)
        app_pid = os.getpid() if app_pid is None else int(app_pid)
        token = f"{int(time.time())}-{os.getpid()}"
        helper = updates_dir() / (
            f"apply-update-{token}.ps1" if sys.platform == "win32"
            else f"apply-update-{token}.sh")
        if sys.platform == "win32":
            powershell = _powershell_executable()
            if not powershell:
                raise UpdateError(
                    "Windows PowerShell is needed to finish the update, but it "
                    "was not found. Install the update from GitHub Releases.")
            _write_helper(helper, _POWERSHELL_UPDATE_SCRIPT)
            env = dict(os.environ)
            env.update({
                "TRIO_UPDATE_APP": str(target),
                "TRIO_UPDATE_NEW": str(new_root),
                "TRIO_UPDATE_BACKUP": str(backup),
                "TRIO_UPDATE_EXE": str(final_executable),
                "TRIO_UPDATE_OLD_PID": str(app_pid),
                "TRIO_UPDATE_SERVICE_PID": str(service_pid or ""),
                "TRIO_UPDATE_ERROR_FILE": str(error_file),
                "TRIO_UPDATE_STAGE_DIR": str(staging_dir),
            })
            command = [
                powershell, "-NoProfile", "-NonInteractive",
                "-ExecutionPolicy", "Bypass", "-File", str(helper)]
            _spawn_detached(command, env=env)
        else:
            _write_helper(helper, _POSIX_UPDATE_SCRIPT)
            command = [
                "/bin/sh", str(helper),
                str(target), str(new_root), str(backup),
                str(final_executable), str(app_pid), str(service_pid or ""),
                str(error_file), str(staging_dir),
                "macos" if sys.platform == "darwin" else "direct",
            ]
            _spawn_detached(command)
    except UpdateError:
        if helper is not None:
            try:
                helper.unlink()
            except OSError:
                pass
        shutil.rmtree(staging_dir, ignore_errors=True)
        raise
    except OSError as error:
        if helper is not None:
            try:
                helper.unlink()
            except OSError:
                pass
        shutil.rmtree(staging_dir, ignore_errors=True)
        raise UpdateError(
            "Couldn't start the update helper. The current version is "
            f"unchanged. Close Trio and try again. ({error})") from None
    return True


def schedule_uninstall(app_pid=None):
    """Schedule removal of the installed app folder after this process exits."""
    if not runtime.is_frozen():
        raise UpdateError(
            "Packaged uninstall is only available from the installed app.")
    target = runtime.app_root().resolve()
    if not target.exists() or not target.is_dir():
        raise UpdateError(f"Couldn't find the installed app folder at {target}.")
    expected = current_platform_spec()
    executable = target.joinpath(*expected.executable)
    if not executable.is_file():
        raise UpdateError(
            f"Refusing to remove {target}: it does not look like a Trio "
            "Translate installation.")
    service_pid = running_service_pid(target)
    app_pid = os.getpid() if app_pid is None else int(app_pid)
    error_file = platforms.updates_dir() / "uninstall-error.txt"
    try:
        error_file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    except OSError:
        pass
    token = f"{int(time.time())}-{os.getpid()}"
    helper = platforms.updates_dir() / (
        f"apply-uninstall-{token}.ps1" if sys.platform == "win32"
        else f"apply-uninstall-{token}.sh")
    try:
        if sys.platform == "win32":
            powershell = _powershell_executable()
            if not powershell:
                raise UpdateError(
                    "Windows PowerShell is needed to finish uninstalling, but it "
                    "was not found. Remove the Trio app folder manually.")
            _write_helper(helper, _POWERSHELL_UNINSTALL_SCRIPT)
            env = dict(os.environ)
            env.update({
                "TRIO_UNINSTALL_APP": str(target),
                "TRIO_UNINSTALL_OLD_PID": str(app_pid),
                "TRIO_UNINSTALL_SERVICE_PID": str(service_pid or ""),
                "TRIO_UNINSTALL_ERROR_FILE": str(error_file),
            })
            command = [
                powershell, "-NoProfile", "-NonInteractive",
                "-ExecutionPolicy", "Bypass", "-File", str(helper)]
            _spawn_detached(command, env=env)
        else:
            _write_helper(helper, _POSIX_UNINSTALL_SCRIPT)
            command = [
                "/bin/sh", str(helper), str(target), str(app_pid),
                str(service_pid or ""), str(error_file),
            ]
            _spawn_detached(command)
    except UpdateError:
        try:
            helper.unlink()
        except OSError:
            pass
        raise
    except OSError as error:
        try:
            helper.unlink()
        except OSError:
            pass
        raise UpdateError(
            "Couldn't start the uninstall helper. Quit Trio and try again, or "
            f"remove {target} manually. ({error})") from None
    return True
