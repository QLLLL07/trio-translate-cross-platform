#!/usr/bin/env python3
"""Create deterministic zip/tar.gz release assets with normalized metadata."""

import argparse
import gzip
import io
import os
from pathlib import Path
import stat
import sys
import tarfile
import time
import zipfile

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DEFAULT_EPOCH = 315532800  # 1980-01-01 UTC, the earliest zip timestamp.


def archive_epoch():
    try:
        return max(DEFAULT_EPOCH, int(os.getenv("SOURCE_DATE_EPOCH", DEFAULT_EPOCH)))
    except ValueError:
        return DEFAULT_EPOCH


def collect_entries(source, root):
    source = Path(source)
    if source.is_dir():
        base = source
    elif source.is_file():
        base = source.parent
        root = root or source.name
    else:
        raise SystemExit(f"Source path does not exist: {source}")
    entries = []
    for path in sorted(base.rglob("*"), key=lambda item: item.relative_to(base).as_posix()):
        relative = path.relative_to(base).as_posix()
        archive_name = f"{root}/{relative}" if relative else root
        if path.is_symlink():
            entries.append(("symlink", path, archive_name, os.readlink(path)))
        elif path.is_dir():
            entries.append(("dir", path, archive_name, None))
        elif path.is_file():
            entries.append(("file", path, archive_name, None))
        else:
            continue
    if not any(entry[2] == root for entry in entries):
        entries.insert(0, ("dir", base, root, None))
    return entries


def mode_for(kind, path):
    if kind == "dir":
        return 0o755
    if kind == "symlink":
        return 0o777
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode & 0o111:
        return (mode & 0o755) | 0o755
    return mode & 0o644 or 0o644


def write_zip(entries, output, epoch):
    date_time = time.gmtime(epoch)[:6]
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED,
                         compresslevel=9) as archive:
        for kind, path, archive_name, link_target in entries:
            name = archive_name + "/" if kind == "dir" else archive_name
            info = zipfile.ZipInfo(name)
            info.date_time = date_time
            info.create_system = 3
            mode = mode_for(kind, path)
            if kind == "dir":
                info.external_attr = ((stat.S_IFDIR | mode) << 16) | 0x10
                info.compress_type = zipfile.ZIP_STORED
                archive.writestr(info, b"")
            elif kind == "symlink":
                info.external_attr = (stat.S_IFLNK | 0o777) << 16
                info.compress_type = zipfile.ZIP_STORED
                archive.writestr(info, link_target.encode("utf-8"))
            else:
                info.external_attr = (stat.S_IFREG | mode) << 16
                info.compress_type = zipfile.ZIP_DEFLATED
                archive.writestr(info, path.read_bytes())


def write_tar(entries, output, epoch):
    with output.open("wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=epoch,
                           compresslevel=9) as compressed:
            with tarfile.open(fileobj=compressed, mode="w",
                              format=tarfile.GNU_FORMAT) as archive:
                for kind, path, archive_name, link_target in entries:
                    info = tarfile.TarInfo(archive_name)
                    info.uid = 0
                    info.gid = 0
                    info.uname = ""
                    info.gname = ""
                    info.mtime = epoch
                    info.mode = mode_for(kind, path)
                    if kind == "dir":
                        info.type = tarfile.DIRTYPE
                        info.size = 0
                        archive.addfile(info)
                    elif kind == "symlink":
                        info.type = tarfile.SYMTYPE
                        info.linkname = link_target
                        info.size = 0
                        archive.addfile(info)
                    else:
                        data = path.read_bytes()
                        info.type = tarfile.REGTYPE
                        info.size = len(data)
                        archive.addfile(info, io.BytesIO(data))


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True,
                        help="Built folder (or single file) to archive.")
    parser.add_argument("--root", required=True,
                        help="Top-level folder name inside the archive.")
    parser.add_argument("--output", required=True)
    parser.add_argument("--format", choices=("zip", "tar.gz"), required=True)
    args = parser.parse_args(argv)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    entries = collect_entries(args.source, args.root)
    epoch = archive_epoch()
    if args.format == "zip":
        write_zip(entries, output, epoch)
    else:
        write_tar(entries, output, epoch)
    print(f"Created {output} ({output.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
