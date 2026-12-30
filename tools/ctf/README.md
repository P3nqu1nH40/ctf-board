# CTF 工具箱

> **可选依赖**　以下命令需要与 [runtime.sha256](runtime.sha256) 匹配的 `tools/ctf/runtime-linux-x86_64.tar.gz`。轻量源码包不附带该文件。如果没有这份离线包，请保持 `omp_execution` 关闭。离线黑板演练和导入颜色表示例都不需要工具箱。

在项目根目录运行 `source tools/ctf/activate`。在 WSL 的 Bash 中运行 `ctf` 查看帮助，运行 `ctf doctor` 用临时样例自检。工具仅在这个用户的目录中安装。

## 项目内使用

```bash
./tools/ctf/ctf help
./tools/ctf/ctf doctor
./tools/ctf/ctf info examples/mobile.png
```

在 Bash 中激活后可使用简写。未激活时，直接输入 `ctf` 仍可能命中原来安装的全局版本。使用 `command -v ctf` 可确认当前入口。激活命令需要用 `source` 让路径在当前终端中生效。

项目内的 `runtime-linux-x86_64.tar.gz` 包含可独立恢复的 Linux 工具和 Python 3.12 环境。首次使用时由 `install.py` 核对 SHA-256，解包到 `~/.local/share/ctf-board/toolbox-*`，避免 Windows 盘的大小写冲突。缓存独立于原工具箱。复制到其他 WSL 机器时保留压缩包、校验文件和 `setup/`，无需原安装目录。系统需提供 Bash、Python 3、tar、gzip、xxd 和常用 GNU 工具。

## 开始一道题

```bash
source tools/ctf/activate
ctf new demo
cd tools/ctf/challenges/demo
```

把附件放进 `files/`，把提取结果放进 `out/`，用 `notes.md` 记录思路。`ctf new` 不会覆盖同名目录。处理完后运行 `deactivate` 恢复原来的命令路径。

也可以跳过激活，从项目根目录运行 `./tools/ctf/ctf 工具名 参数`。例如 `ctf py -V`、`ctf ipython`、`ctf exiftool files/picture.png`。Windows 的 D 盘在 WSL 下通常是 `/mnt/d/`，文件名有空格时请加引号。

## 常用操作

以下命令在激活工具箱后运行。把文件名换成自己的附件名。

| 目的 | 命令 |
| --- | --- |
| 查看文件类型、SHA-256、前 64 字节和嵌入文件签名 | `ctf info files/sample.bin` |
| 查看元数据 | `exiftool files/picture.png` |
| 查看 PNG 块 | `pngcheck -v files/picture.png` |
| 读取图中二维码和条形码，输出文本和原始字节的十六进制 | `ctf scanqr files/picture.png` |
| 查找内嵌文件的偏移量 | `binwalk files/sample.bin` |
| 列出压缩包内容 | `7z l files/sample.zip` |
| 查看离线流量概况 | `capinfos files/sample.pcapng` |
| 统计离线流量中的协议 | `tshark -n -r files/sample.pcapng -q -z io,phs` |
| 查看 ELF 头和节表 | `readelf -h -S files/program` |
| 显示可打印字符串及偏移 | `strings -a -t x files/program` |
| 查看 JSON 结构 | `jq . files/sample.json` |
| 查看 SQLite 表 | `sqlite3 -readonly files/sample.db '.tables'` |
| 运行自己的 Python 脚本 | `python solve.py` |
| 编译并调试自己写的 C 程序 | `gcc -g demo.c -o out/demo` 后运行 `gdb out/demo` |

工具箱还提供 `foremost`、`xxd`、`zip`、`unzip`、`zstd`、`rg`、`tree`、`editcap`、`mergecap`、`g++`、`make`、`objdump` 和 `nm`。

## Python 3.12

- 图像和数组处理可用 Pillow、NumPy、qrcode 和 zxing-cpp。
- 文件解析可用 python-magic、construct、bitstring、olefile、pypdf、pyelftools、pefile 和 Capstone。
- 离线流量读取可用 dpkt。文本和网页处理可用 Requests、Beautiful Soup、lxml 和 PyYAML。
- 用 `ctf py -m pip list` 查看实际版本。编辑器可选择 `$VIRTUAL_ENV/bin/python` 作为解释器。

## OMP 自动调用

在黑板 JSON 配置中启用 `"omp_execution": true` 并重启服务。OMP 会根据任务选择工具，也可以在题目备注中写「用 Python 对附件中的整数求和，再用 GDB 检查 numbers 的 total 和 mean」。可在 Web 题目事件中查看工具名称和退出码，在图文 WP 中查看实际代码和输出。

每轮最多请求一个工具。以下是回报中与执行有关的字段。

```json
{"state":"progress","next_tool":"python","next_file":1,"next_offset":0,"tool_input":"print(sum(map(int, text.split())))"}
```

```json
{"state":"progress","next_tool":"gdb","next_file":1,"next_offset":0,"tool_input":"numbers:summarize:2"}
```

- `next_file` 从 1 开始。无附件时填 0，使用题面预览。下一轮从 `tool_result.output` 和 `tool_result.exit_code` 读结果。其余工具的 `tool_input` 留空。执行结果按题号和请求保存，交接或重试时复用已保存的记录。
- Python 提供 `data` 原始字节、`text` UTF-8 文本和 `input()`。用 `print` 输出。支持 math、statistics、decimal、fractions、itertools、collections、functools、json、re、csv、string、struct、base64、binascii。禁止访问系统文件、启动进程和联网。
- GDB 支持 `numbers:summarize`、`lines:report`、`numbers:main`、`lines:main`。末尾可追加冒号和 0 至 3 的单步数。调试时将输入送到程序的标准输入，记录参数、局部变量、调用栈及程序输出。不接受 PID、远程地址、任意调试命令或附件程序。
- 新增自有程序时，先审查源码和输入处理逻辑，再将可信的单文件 C 或 C++ 源码放入 `debug/`，在变量初始化后的可执行行末尾添加唯一标记（例如 `/* break:report */`），在 `debug/targets.json` 登记文件、断点名和用途。只登记完成离线计算的程序。源码和注册表仅由本地维护者修改。
- 单次输入上限 4 MiB，脚本最多 8192 字节，返回文本最多 4000 字符。每个程序限制 5 秒 CPU、10 秒总时间和 768 MiB 地址空间。Linux 或 WSL 需支持用户、网络和 PID 命名空间，并提供 `unshare`、`prlimit`、系统 Python 3 和 libseccomp。隔离失败时不会降级为直接执行。

## 范围和位置

命令入口位于 `tools/ctf/ctf`，软件包版本记录在 `tools/ctf/setup/`。Python、工具路径和系统环境分开。手动激活的工具环境不提供安全隔离。遇到来源不明的可执行附件，先做静态检查，需要运行时使用隔离的虚拟机。流量工具用于读取已有的 PCAP 和 PCAPNG 文件，未授予实时抓包权限。
