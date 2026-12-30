"""Install the bundled Linux binaries without depending on the original user toolbox."""
import fcntl
import hashlib
import os
from pathlib import Path
import platform
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parent
PACK = ROOT / "runtime-linux-x86_64.tar.gz"


def runtime():
    if platform.system() != "Linux" or platform.machine() != "x86_64":
        raise RuntimeError("此工具包需要 x86-64 Linux 或 WSL")
    expected = (ROOT / "runtime.sha256").read_text().split()[0]
    if len(expected) != 64 or any(c not in "0123456789abcdef" for c in expected):
        raise RuntimeError("校验记录无效")
    launch = (ROOT / "setup/launch").read_bytes()
    tag = expected[:16] + "-" + hashlib.sha256(launch).hexdigest()[:8]
    home = Path.home() / ".local/share/ctf-board"
    target = home / ("toolbox-" + tag)
    marker = target / ".ready"
    if marker.is_file() and (target/"venv/bin/python").is_file():
        return target
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (home / ".toolbox-install.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if marker.is_file():
            return target
        if target.exists():
            raise RuntimeError("运行目录已存在但不完整，请检查 " + str(target))
        with tempfile.TemporaryDirectory(dir=home,prefix=".ctf-install-") as tmp:
            stage = Path(tmp)
            with PACK.open("rb") as f:
                checksum = hashlib.sha256()
                for block in iter(lambda:f.read(1024*1024), b""):
                    checksum.update(block)
                if checksum.hexdigest() != expected:
                    raise RuntimeError("工具包校验失败")
                f.seek(0)
                subprocess.run(["/usr/bin/tar","-xzf","-","--no-same-owner","-C",tmp],
                               check=True,stdin=f,env={"PATH":"/usr/bin:/bin"})
            (stage/"setup").mkdir(exist_ok=True)
            wrapper = stage/"setup/launch"
            wrapper.write_bytes(launch)
            wrapper.chmod(0o755)
            for name in (ROOT/"setup/relocate.txt").read_text().splitlines():
                p = stage/name
                if stage not in p.resolve().parents or p.is_symlink():
                    raise RuntimeError("无效的运行文件路径")
                p.write_bytes(p.read_bytes().replace(b"@CTF_RUNTIME@",os.fsencode(target)))
            if not (stage/"venv/bin/python").is_file():
                raise RuntimeError("Python 安装不完整")
            (stage/".ready").write_text(expected+"\n")
            stage.rename(target)
    return target


if __name__ == "__main__":
    print(runtime())
