#!/usr/bin/env python3
"""Turn PyInstaller output into a normalized, ready-to-upload release asset."""

import argparse
import json
import plistlib
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = Path(__file__).resolve().parent
for item in (str(ROOT), str(SCRIPTS)):
    if item not in sys.path:
        sys.path.insert(0, item)

from make_archive import archive_epoch, collect_entries, write_tar, write_zip
from updater import PLATFORMS

LINUX_LAUNCH = '''#!/bin/sh
set -eu
self=$0
while [ -L "$self" ]; do
    link=$(readlink "$self")
    case $link in
        /*) self=$link ;;
        *) self=$(dirname "$self")/$link ;;
    esac
done
root=$(CDPATH= cd "$(dirname "$self")" && pwd -P)
exec "$root/TrioTranslate" "$@"
'''


def normalize_macos_bundle(target, spec, repo_root):
    """Normalize app metadata without touching an already-signed bundle.

    The workflow runs this before optional signing/notarization and then lets
    the regular packaging step copy the already-normalized bundle.  Writing
    Info.plist or adding files after signing would invalidate the signature,
    so every operation here is skipped when the bundle already matches.
    """
    executable = target.joinpath(*spec.executable)
    if not executable.is_file():
        raise SystemExit(f"Missing macOS executable: {executable}")
    mode = executable.stat().st_mode
    if not (mode & 0o111):
        executable.chmod(mode | 0o755)
    plist_path = target / "Contents/Info.plist"
    try:
        with plist_path.open("rb") as handle:
            info = plistlib.load(handle)
    except (OSError, plistlib.InvalidFileException) as error:
        raise SystemExit(f"Couldn't read macOS Info.plist at {plist_path}: {error}") from None
    desired = {
        "CFBundleIdentifier": "local.trio.Translate",
        "CFBundleName": "Trio Translate",
        "CFBundleDisplayName": "Trio Translate",
        "CFBundleExecutable": "TrioTranslate",
        "NSHighResolutionCapable": True,
    }
    changed = False
    for key, value in desired.items():
        if info.get(key) != value:
            info[key] = value
            changed = True
    if changed:
        with plist_path.open("wb") as handle:
            plistlib.dump(info, handle, sort_keys=True)
    resources = target / "Contents/Resources"
    source_svg = repo_root / "trio.svg"
    target_svg = resources / "trio.svg"
    needs_svg = True
    if target_svg.is_file():
        try:
            needs_svg = target_svg.read_bytes() != source_svg.read_bytes()
        except OSError:
            needs_svg = True
    if needs_svg:
        resources.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source_svg, target_svg)
    for relative in spec.required_files:
        candidate = target.joinpath(*Path(relative).parts)
        if not candidate.is_file():
            raise SystemExit(f"Missing macOS bundle file: {candidate}")
    return target


def prepare_only(platform_key, dist, repo_root):
    spec = PLATFORMS[platform_key]
    if not platform_key.startswith("macos-"):
        raise SystemExit("--prepare-only is only needed for macOS bundles.")
    source = Path(dist) / spec.root
    if not source.is_dir():
        raise SystemExit(f"Missing macOS app bundle: {source}")
    normalize_macos_bundle(source, spec, repo_root)
    return source


def prepare(platform_key, dist, staging, repo_root):
    spec = PLATFORMS[platform_key]
    dist = Path(dist)
    staging.mkdir(parents=True, exist_ok=True)
    if platform_key.startswith("macos-"):
        source = dist / spec.root
        if not source.is_dir():
            raise SystemExit(f"Missing macOS app bundle: {source}")
        target = staging / spec.root
        shutil.copytree(source, target, symlinks=True)
        return normalize_macos_bundle(target, spec, repo_root)
    source = dist / spec.root
    if not source.is_dir():
        raise SystemExit(f"Missing PyInstaller output folder: {source}")
    target = staging / spec.root
    shutil.copytree(source, target, symlinks=True)
    for relative in spec.executable:
        executable = target / relative
        if not executable.is_file():
            raise SystemExit(f"Missing packaged executable: {executable}")
        if platform_key.startswith("linux"):
            executable.chmod(executable.stat().st_mode | 0o755)
    shutil.copy2(repo_root / "trio.svg", target / "trio.svg")
    if platform_key.startswith("linux"):
        launcher = target / "launch"
        launcher.write_text(LINUX_LAUNCH, encoding="utf-8", newline="\n")
        launcher.chmod(0o755)
    return target


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--platform-key", required=True, choices=sorted(PLATFORMS))
    parser.add_argument("--dist", required=True)
    parser.add_argument("--output")
    parser.add_argument("--meta")
    parser.add_argument("--prepare-only", action="store_true",
                        help="Normalize a macOS app bundle in dist before signing.")
    args = parser.parse_args(argv)
    if args.prepare_only:
        target = prepare_only(args.platform_key, args.dist, ROOT)
        print(f"Prepared macOS bundle at {target}")
        return 0
    if not args.output or not args.meta:
        parser.error("--output and --meta are required unless --prepare-only is used.")
    spec = PLATFORMS[args.platform_key]
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    staging = output / "_staging"
    if staging.exists():
        shutil.rmtree(staging)
    try:
        built_root = prepare(args.platform_key, args.dist, staging, ROOT)
        entries = collect_entries(built_root, spec.root)
        asset_path = output / spec.asset
        epoch = archive_epoch()
        if spec.archive == "zip":
            write_zip(entries, asset_path, epoch)
        else:
            write_tar(entries, asset_path, epoch)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    meta = json.loads(Path(args.meta).read_text(encoding="utf-8"))
    (output / "build-info.json").write_text(
        json.dumps(meta, indent=2, sort_keys=True) + "\n",
        encoding="utf-8", newline="\n")
    print(f"Packaged {spec.asset} ({asset_path.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
