#!/usr/bin/env python3
"""Assemble release assets, SHA256SUMS.txt and latest.json."""

import argparse
import hashlib
import json
import re
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from updater import PLATFORMS, REPOSITORY, SHA256_RE, VERSION_RE, COMMIT_RE


def sha256_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 256), b""):
            digest.update(chunk)
    return digest.hexdigest()


def find_assets(artifacts, expected_names):
    found = {}
    for name in expected_names:
        matches = [path for path in artifacts.rglob(name) if path.is_file()]
        if len(matches) != 1:
            raise SystemExit(
                f"Expected exactly one {name} in {artifacts}, found {len(matches)}.")
        found[name] = matches[0]
    return found


def read_metadata(artifacts):
    records = []
    for path in sorted(artifacts.rglob("build-info.json")):
        try:
            records.append((path, json.loads(path.read_text(encoding="utf-8"))))
        except (OSError, ValueError) as error:
            raise SystemExit(f"Invalid build metadata at {path}: {error}") from None
    if not records:
        raise SystemExit("No build-info.json metadata was uploaded by the build jobs.")
    first = records[0][1]
    for path, record in records[1:]:
        for key in ("version", "commit", "channel", "release_tag"):
            if record.get(key) != first.get(key):
                raise SystemExit(
                    f"Build metadata mismatch between {records[0][0]} and {path}.")
    if not VERSION_RE.match(str(first.get("version", ""))):
        raise SystemExit("Build metadata has an invalid version.")
    if not COMMIT_RE.match(str(first.get("commit", ""))):
        raise SystemExit("Build metadata has an invalid commit.")
    if not VERSION_RE.match(str(first.get("release_tag", ""))):
        raise SystemExit("Build metadata has an invalid release tag.")
    return first


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--artifacts", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--release-tag", default=None)
    parser.add_argument("--expected-commit", default=None)
    args = parser.parse_args(argv)
    artifacts = Path(args.artifacts)
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    metadata = read_metadata(artifacts)
    if args.expected_commit and metadata["commit"].lower() != args.expected_commit.lower():
        raise SystemExit("Build metadata commit does not match the workflow commit.")
    tag = args.release_tag or metadata.get("release_tag") or "latest"
    if not VERSION_RE.match(tag):
        raise SystemExit(f"Invalid release tag: {tag!r}")
    assets = {}
    checksum_lines = []
    expected = [(key, spec.asset) for key, spec in PLATFORMS.items()]
    found = find_assets(artifacts, [name for _key, name in expected])
    for key, name in expected:
        source = found[name]
        destination = output / name
        shutil.copy2(source, destination)
        digest = sha256_file(destination)
        if not SHA256_RE.match(digest):
            raise SystemExit(f"Could not checksum {destination}")
        assets[key] = {
            "name": name,
            "sha256": digest,
            "size": destination.stat().st_size,
        }
        checksum_lines.append(f"{digest}  {name}\n")
    (output / "SHA256SUMS.txt").write_text(
        "".join(checksum_lines), encoding="utf-8", newline="\n")
    manifest = {
        "schema": 1,
        "repository": REPOSITORY,
        "channel": "latest",
        "release_tag": tag,
        "version": metadata["version"],
        "commit": metadata["commit"],
        "published_at": metadata.get("published_at", ""),
        "assets": assets,
    }
    (output / "latest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8", newline="\n")
    print(f"Prepared release assets for {metadata['version']} "
          f"({metadata['commit'][:7]}) tag {tag}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
