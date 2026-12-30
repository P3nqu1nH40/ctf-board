"""Invoked in an isolated Python process with a private working directory."""
import ctypes
import errno
import json
from pathlib import Path
import resource
import sys


def restrict():
    for res, n in ((resource.RLIMIT_CPU, 35), (resource.RLIMIT_AS, 6 << 30),
                   (resource.RLIMIT_FSIZE, 16 << 20), (resource.RLIMIT_CORE, 0)):
        resource.setrlimit(res, (n, n))
    if sys.platform == "linux":
        lib = ctypes.CDLL("libseccomp.so.2")
        lib.seccomp_init.restype = ctypes.c_void_p
        ctx = ctypes.c_void_p(lib.seccomp_init(0x7fff0000))
        if not ctx:
            raise RuntimeError("seccomp")
        for name in (b"socket", b"connect", b"ptrace", b"process_vm_readv", b"process_vm_writev"):
            num = lib.seccomp_syscall_resolve_name(name)
            if num < 0 or lib.seccomp_rule_add(ctx, 0x50000 | errno.EPERM, num, 0):
                raise RuntimeError("seccomp")
        if lib.seccomp_load(ctx):
            raise RuntimeError("seccomp")
        lib.seccomp_release(ctx)


def inspect(path):
    from tools import text
    with path.open("rb") as f:
        data = f.read(65536)
    ext = path.suffix
    if ext in (".docx", ".pdf", ".xlsx", ".xls"):
        from tools import documents
        return documents.inspect(path)
    if data.startswith((b"PK\x03\x04", b"7z\xbc\xaf\x27\x1c")) or ext in (".zip", ".7z"):
        from tools import archives
        return archives.inspect(path, "7z" if data.startswith(b"7z") else "ZIP")
    if ext in (".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp") or data.startswith((b"\xff\xd8\xff", b"\x89PNG")):
        from tools import images
        return images.inspect(path)
    if ext in (".mp3", ".wav", ".aac", ".flac", ".ogg", ".m4a", ".mp4", ".mov", ".mkv", ".webm", ".avi"):
        from tools import media
        return media.inspect(path)
    return text.inspect(path, data)


if __name__ == "__main__":
    restrict()
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    if len(sys.argv) == 4:
        from tools.ctf import inspect as inspect_ctf
        kind, result = inspect_ctf(Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3]))
    else:
        kind, result = inspect(Path(sys.argv[1]))
    Path("report.json").write_text(json.dumps([kind, result[:4000]]), encoding="utf8")
