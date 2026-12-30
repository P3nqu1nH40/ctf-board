"""Unpack only small regular entries, in memory. No recursive extraction."""
import io
import re
import stat
import zipfile
from pathlib import PurePosixPath, Path

MAX_BYTES = 12 * 1024 * 1024
MAX_ITEMS = 80


def checked(entries):
    total = 0
    seen = set()
    for count, (name, size, link, encrypted) in enumerate(entries, 1):
        path = PurePosixPath(name)
        if (not name or path.is_absolute() or ".." in path.parts or "\\" in name or ":" in name
                or "\x00" in name or name in seen or link or encrypted or size < 0):
            raise ValueError("unsafe member")
        total += size
        if total > MAX_BYTES or count > MAX_ITEMS:
            raise ValueError("too large")
        seen.add(name)


def validate_zip(z):
    checked((i.filename, i.file_size, stat.S_IFMT(i.external_attr >> 16) not in
             (0, stat.S_IFREG, stat.S_IFDIR), i.flag_bits & 1) for i in z.infolist())


def unzip(path):
    with zipfile.ZipFile(path) as z:
        validate_zip(z)
        for item in z.infolist():
            if not item.is_dir():
                yield item.filename, z.read(item)


def seven(path):
    import py7zr
    from py7zr.io import BytesIOFactory
    with py7zr.SevenZipFile(path) as z:
        if z.needs_password():
            raise ValueError("encrypted")
        items = z.list()
        checked((i.filename, i.uncompressed, not(i.is_file or i.is_directory) or i.is_symlink, False)
                for i in items)
        factory = BytesIOFactory(MAX_BYTES)
        z.extractall(factory=factory, enable_symlink=False)
        for item in items:
            if item.is_file:
                f = factory.get(item.filename)
                f.seek(0)
                yield item.filename, f.read(MAX_BYTES+1)


def inspect(path, kind):
    members = seven(path) if kind == "7z" else unzip(path)
    out = []
    total = 0
    for name, data in members:
        total += len(data)
        if total > MAX_BYTES:
            raise ValueError("too large")
        out.append(f"{name[:180]} ({len(data)} B)")
        if len(out) <= 10:
            ext = re.sub("[^a-z0-9.]", "", Path(name).suffix.lower())[:10]
            Path(f"out/member-{len(out):02}{ext}").write_bytes(data)
    return kind, "\n".join(out)
