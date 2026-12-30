"""Offline smoke tests for the tools in tools/ctf. Only use our own test files."""
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

def run(*args, contains=None, data=None):
    proc = subprocess.run(args, input=data, capture_output=True, text=True,
                          timeout=25, errors="replace")
    if proc.returncode or (contains is not None and contains not in proc.stdout):
        raise RuntimeError(f"{args[0]} 退出码 {proc.returncode}，{(proc.stderr or proc.stdout)[-500:]}")
    return proc.stdout.strip()

def packages():
    for name in ("IPython requests bs4 lxml.etree chardet rich yaml bitstring construct PIL "
                 "numpy qrcode zxingcpp dpkt elftools pefile capstone magic pypdf olefile").split():
        importlib.import_module(name)
    run(sys.executable, "-I", "-m", "pip", "check")
    return "Python " + sys.version.split()[0]

def images():
    import qrcode
    pic = "样例 qr.png"
    qrcode.make("ctf-check").save(pic)
    run("file", pic, contains="PNG")
    run("pngcheck", "-q", pic)
    run("exiftool", "-s3", "-FileType", pic, contains="PNG")
    run("ctf", "info", pic, contains="0x0")
    if json.loads(run("ctf", "scanqr", pic))["text"] != "ctf-check":
        raise RuntimeError("二维码内容有误")
    return run("binwalk", "--version") + " / ExifTool " + run("exiftool", "-ver")

def archives():
    Path("text.txt").write_text("sample-ctf\n")
    run("7z", "a", "check.7z", "text.txt")
    run("7z", "t", "check.7z", contains="Everything is Ok")
    run("zip", "-q", "check.zip", "text.txt")
    run("unzip", "-p", "check.zip", "text.txt", contains="sample-ctf")
    return "7-Zip / zip / unzip"

def captures():
    import dpkt
    # A single synthetic Ethernet/IPv4 datagram is serialized directly to disk.
    udp = dpkt.udp.UDP(sport=24242, dport=25252, data=b"ctf")
    udp.ulen = len(udp)
    ip = dpkt.ip.IP(src=bytes([192,0,2,1]), dst=bytes([192,0,2,2]), p=17, data=udp)
    packet = dpkt.ethernet.Ethernet(src=bytes.fromhex("020000000001"),
            dst=bytes.fromhex("020000000002"), type=0x0800, data=ip)
    with open("test.pcap", "wb") as f:
        dpkt.pcap.Writer(f).writepkt(bytes(packet), ts=1700000000)
    run("capinfos", "-c", "test.pcap", contains="1")
    run("editcap", "-F", "pcapng", "test.pcap", "test.pcapng")
    run("tshark", "-nr", "test.pcapng", "-T", "fields", "-e", "ip.src", contains="192.0.2.1")
    return "TShark " + run("tshark", "-v").splitlines()[0].split()[2]

def data_tools():
    run("jq", "-r", ".sample", data='{"sample":"ok"}', contains="ok")
    run("rg", "sample", "-", data="sample\n", contains="sample")
    run("sqlite3", ":memory:", "select 21 * 2;", contains="42")
    return run("jq", "--version") + " / rg / SQLite " + run("sqlite3", "--version").split()[0]

def binaries():
    Path("sample.c").write_text('#include <stdio.h>\nint main(void){puts("ctf-test");return 0;}\n')
    Path("sample.cpp").write_text('#include <iostream>\nint main(){std::cout<<"cpp-test";}\n')
    Path("Makefile").write_text("all:\n\tgcc -g sample.c -o demo\n\tg++ sample.cpp -o demo2\n")
    run("make")
    run("./demo", contains="ctf-test")
    run("./demo2", contains="cpp-test")
    run("readelf", "-h", "demo", contains="ELF64")
    run("strings", "demo", contains="ctf-test")
    run("objdump", "-t", "demo", contains="main")
    run("gdb", "-nx", "-batch", "-ex", "info address main", "demo", contains="main")
    return "GCC " + run("gcc", "-dumpfullversion") + " / G++ / GDB / binutils"

checks = [("脚本依赖", packages), ("图片与二维码", images), ("压缩包", archives),
          ("离线流量", captures), ("文本与数据库", data_tools), ("编译与分析", binaries)]
passed = 0
with tempfile.TemporaryDirectory(prefix="ctf-check-") as folder:
    os.chdir(folder)
    os.environ["LC_ALL"] = "C.UTF-8"
    for name, check in checks:
        try:
            print(f"[通过] {name}  {check()}", flush=True)
            passed += 1
        except Exception as error:
            print(f"[失败] {name}  {error}", flush=True)
    os.chdir(Path.home())
print(f"{passed}/{len(checks)} 组检查通过")
sys.exit(int(passed != len(checks)))
