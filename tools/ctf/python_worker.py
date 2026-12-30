"""Offline CPython worker. No filesystem or process syscalls after loading the input."""
import ast
import builtins
import ctypes
import importlib
import io
import sys

# Preload before sealing the process. The language checks provide useful errors;
# they are not the OS boundary.
MODULES = {name: importlib.import_module(name) for name in (
    "math", "statistics", "decimal", "fractions", "itertools", "collections",
    "functools", "json", "re", "csv", "string", "struct", "base64", "binascii"
)}
SAFE = """abs all any ascii bin bool bytearray bytes chr complex dict divmod enumerate filter
float format frozenset hex int isinstance len list map max min next oct ord pow print range
repr reversed round set slice sorted str sum tuple zip iter Exception ValueError
TypeError IndexError KeyError ArithmeticError StopIteration EOFError AssertionError""".split()


def seal():
    lib = ctypes.CDLL("libseccomp.so.2")
    lib.seccomp_init.restype = ctypes.c_void_p
    ctx = ctypes.c_void_p(lib.seccomp_init(0x80000000))  # kill on unexpected syscall
    if not ctx:
        raise RuntimeError("seccomp unavailable")
    for name in ("read", "write", "close", "fstat", "lseek", "brk", "mmap", "munmap",
                 "mremap", "mprotect", "madvise", "futex", "clock_gettime",
                 "getpid", "gettid", "getrandom", "rt_sigaction", "rt_sigreturn",
                 "rt_sigprocmask", "exit_group", "exit"):
        num = lib.seccomp_syscall_resolve_name(name.encode())
        if num < 0 or lib.seccomp_rule_add(ctx, 0x7fff0000, num, 0):
            raise RuntimeError("seccomp rule failed")
    if lib.seccomp_load(ctx):
        raise RuntimeError("cannot activate seccomp")
    lib.seccomp_release(ctx)


def load(name, globals=None, locals=None, fromlist=(), level=0):
    if level or name not in MODULES or any(n.startswith("_") or n == "*" for n in (fromlist or ())):
        raise ImportError("此模块或导入方式未开放")
    return MODULES[name]


def execute(source, data):
    text = data.decode("utf-8", errors="replace")
    stream = io.StringIO(text)
    def input_line(prompt=""):
        if prompt:
            print(prompt, end="")
        line = stream.readline()
        if not line:
            raise EOFError
        return line.rstrip("\r\n")
    safe = {name:getattr(builtins,name) for name in SAFE}
    safe.update(__import__=load, input=input_line)
    scope = dict(__builtins__=safe, data=data, text=text)
    tree = ast.parse(source, "solve.py")
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr.startswith("_"):
            raise ValueError("不允许访问私有属性")
        if isinstance(node, ast.Name) and (node.id.startswith("__") or node.id in
                {"open","eval","exec","compile","globals","locals","getattr","setattr","breakpoint"}):
            raise ValueError("不支持此操作")
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [node.module] if isinstance(node, ast.ImportFrom) else [a.name for a in node.names]
            if any(name not in MODULES for name in names):
                raise ValueError("只允许导入开放的数据处理模块")
    exec(compile(tree, "solve.py", "exec"), scope)


if __name__ == "__main__":
    with open("solve.py", encoding="utf8") as f:
        script = f.read()
    raw = sys.stdin.buffer.read()
    seal()
    try:
        execute(script, raw)
    except BaseException as error:
        print(type(error).__name__, str(error)[:500], file=sys.stderr)
        sys.exit(1)
