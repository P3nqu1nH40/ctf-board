"""Read-only subset of the local CTF toolbox exposed to the board."""
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parent
READ_ONLY = ("info", "scanqr", "exiftool", "pngcheck", "capinfos")


def inspect(path, mode, runtime):
    """Only called inside tools.worker, after resource and network restrictions."""
    if mode not in READ_ONLY or path.parent != Path(".") or not path.name.startswith("input."):
        raise ValueError("未知工具或附件")
    bin_dir = runtime / "bin"
    commands = {
        "info": [(bin_dir / "file", "--"), ("/usr/bin/sha256sum", "--"),
                 ("/usr/bin/xxd", "-l", "64"), (bin_dir / "binwalk",)],
        "scanqr": [(runtime / "venv/bin/python", "-I", "-B", ROOT / "setup/scanqr.py")],
        "exiftool": [(bin_dir / "exiftool", "-s", "-x", "Directory", "-x", "FilePermissions",
                      "-x", "FileModifyDate", "-x", "FileAccessDate", "-x", "FileInodeChangeDate")],
        "pngcheck": [(bin_dir / "pngcheck", "-v")],
        "capinfos": [(bin_dir / "capinfos", "-c", "-s", "-t", "-a", "-e", "-u")],
    }
    lines = []
    for argv in commands[mode]:
        with Path("tool-output.txt").open("w+b") as out:
            result = subprocess.run([*argv, path.name], stdin=subprocess.DEVNULL, stdout=out,
                                    stderr=subprocess.STDOUT, timeout=12, check=False)
            out.seek(0)
            data = out.read(16384).decode("utf8", errors="replace").strip()
        if result.returncode:
            if mode == "scanqr" and "没有识别到二维码" in data:
                return mode, "没有识别到二维码或条形码。"
            return mode, f"{mode} 读取失败，退出码 {result.returncode}。请检查附件格式。"
        data = re.sub(r"\x1b\[[\d;]*[A-Za-z]", "", data)
        data = re.sub(r"(?m)^Analyzed .* in [\d.]+ (?:milli)?seconds\s*$", "", data)
        lines.append(data.replace(str(path.resolve()), path.name).strip())
    return mode, "\n".join(line for line in lines if line)


def analyze(folder, entry, mode, stop=None):
    """Process only the attachment selected by its board index, never an agent path."""
    from tools import run, MIB
    if mode not in READ_ONLY:
        raise ValueError("不支持的工具")
    file = folder / entry["name"]
    if (file.is_symlink() or file.resolve().parent != folder.resolve()
            or not file.is_file() or file.stat().st_size != entry["size"]):
        raise ValueError("附件不存在、越界或已更改")
    if entry["size"] > 64 * MIB:
        return "超过单件 64 MiB 处理限额。"
    _, result, _ = run(file, timeout=20, stop=stop, tool=mode)
    return result or "工具未返回文字结果。"
