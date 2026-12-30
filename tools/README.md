# 黑板本地工具

工具代码都在这个目录。黑板在导入时按文件类型预处理，OMP 可以在后续回合选读原文、工具摘要或派生附件。Flag 复核在候选答案入队后自动触发。没有从互联网自动安装插件的步骤。

| 文件 | 用途 | 触发时机 |
| --- | --- | --- |
| `__init__.py` | 调用入口、超时、输出检查和附件视图 | 导入附件、OMP 请求下一片 |
| `worker.py` | 分派文件类型，限制解析进程资源和网络 | 每个原始附件一次 |
| `text.py` | UTF-8、带 BOM 的 UTF-16、GB18030、CSV、TSV、JSON 和二进制可打印字符 | 文本和未知类型 |
| `images.py` | 图片尺寸、EXIF、RapidOCR 和原图读取 | 图片导入，或开启 `omp_images` 后传图 |
| `archives.py` | ZIP 和 7z 目录及受限解包 | 无密码的单层压缩包 |
| `documents.py` | PDF 前 5 页、DOCX 文本和 XLS/XLSX 表格样本 | 文档和电子表格 |
| `media.py` | FFmpeg 抽帧、内嵌文字字幕、波形和本地 Whisper 转写 | 支持的音视频前 30 秒 |
| `verify.py` | 以完整输入比对简单十六进制或 Base64 表示的候选 Flag | 进入复核队列时 |

## 本机 CTF 工具箱

[中文手册](ctf/README.md)说明了可选的 Linux x86-64 工具箱。完整离线包包含运行时，轻量源码包只含脚本和校验文件。手动使用时，在项目根目录运行 `source tools/ctf/activate`，或者直接运行 `./tools/ctf/ctf doctor`。工具箱 Python 3.12 与黑板的预处理解释器分开。原有 `~/ctf` 和全局命令不受影响。

OMP 按题包附件索引选择只读工具。新的五个视图都在已有的受限子进程中执行，处理整个附件，单件上限 64 MiB，结果上限 4,000 字符。结果会记录在相应回合，供 WP 取证。启用 `omp_execution` 后，还能通过单独的执行进程运行 Python 数据处理脚本和 GDB 本地调试。

## 截图工具

`capture/` 包含 Puppeteer 和 Edge 的后台截图程序、xterm.js 终端视图及 Pillow 图片处理。依赖通过本目录的 `capture/package-lock.json` 固定。一次最多并行处理五张，优先为每道等待中的题各分配一个页面。页面只显示当前题的记录，网络请求限于本地记录模板。

OMP 可在回报中填写 `screenshot` 请求当前回合的截图。可选值如下。

| 值 | 记录内容 |
| --- | --- |
| `none` | 使用默认自动采集 |
| `attachment` | 当前附件的预处理摘要或读取结果 |
| `finding` | 当前回合可核对的公开发现 |
| `operation` | 当前工具片段、偏移和公开的操作说明 |
| `terminal` | 对符合大小和类型限制的文本附件执行只读检查 |

截图请求不接受网址、系统命令或文件路径。相同内容会复用已有证据。无法直接读取的附件仅展示元数据和可用摘要。工具实际执行的代码及输出单独保存，模型建议的操作不会当作终端执行记录。详见[使用说明](../docs/guide.md)。

## OMP 如何调用

`next_file` 从 1 开始，`next_offset` 是字节偏移，两个字段均为 0 时回到第一个附件的开头。`next_tool` 使用下表中的一个固定值。只读视图的结果位于下一回合的 `assigned.preview.analysis`，每个附件的简短摘要在 `files[].summary`。文件视图只读取当前题包，不接受任意路径、命令或模块名。

| next_tool | 结果 |
| --- | --- |
| `python` | 设置 `tool_input` 为 Python 脚本，返回实际输出和退出码，需启用 `omp_execution` |
| `gdb` | 设置 `tool_input` 为登记目标、断点和单步数，需启用 `omp_execution` |
| `auto` | 默认选择，返回导入时缓存的摘要，最多 4,000 个字符 |
| `info` | 文件类型、SHA-256、前 64 字节和文件签名 |
| `scanqr` | 二维码和条形码内容、格式和原始字节的十六进制 |
| `exiftool` | 附件元数据 |
| `pngcheck` | PNG 文件结构与完整性 |
| `capinfos` | 已有抓包文件的离线统计 |
| `strings` | 当前片段中至少 5 个连续可打印 ASCII 字符的内容 |
| `hex` | 当前片段前 512 字节的十六进制表示 |
| `text` | 当前片段的 UTF-8 文本，无法识别的字节用替代字符显示 |

启用执行工具时，回报还要填写 `tool_input`，只读视图使用空字符串。Python 和 GDB 的结果位于下一回合的 `tool_result`。参数和示例见[工具箱手册](ctf/README.md)。

例如，下一轮查看第 2 个附件的文件头时，回报中填入以下三个字段。

```json
{"next_file": 2, "next_offset": 0, "next_tool": "hex"}
```

压缩包中的文件、视频截图和音频波形作为派生附件追加到列表末尾，`source` 记录原件索引。OCR 和语音识别可能漏字或误识别，请结合原始资料复核。

## 运行环境

`tools/.venv` 和 `tools/models/whisper-tiny` 分别用于 Python 环境和可选的离线语音模型，需在本机配置。可在项目根目录检查环境或新建工具环境。

```bash
python3 -m ctfboard doctor
python3 -m venv tools/.venv
tools/.venv/bin/python -m pip install -r tools/requirements.txt
```

已有环境时只需执行第一行。Linux 需要系统库 `libseccomp.so.2`。离线语音模型使用 faster-whisper 的本地目录格式，包含 `model.bin`、`config.json`、`tokenizer.json` 和 `vocabulary.txt`。未安装模型时保留波形等其余可用信息。可在黑板配置中设置 `"preprocess": false` 关闭新题预处理，既有题包不会自动重写。

## 边界与扩展

- 只预处理类别在黑板允许列表中的题。每题最多处理前 16 个原件，单件最多 64 MiB，单件最长约 45 秒，全题约 90 秒。失败时保留原附件。
- 解析进程使用临时目录和独立环境，限制 CPU、内存和单文件输出。Linux 下禁止新建网络连接。工具进程仍使用当前系统用户的文件权限。只处理可信来源的获准练习材料。
- 拒绝加密、越界路径、链接及超限压缩包。每包最多 80 个条目和 12 MiB 展开内容，取前 10 个文件，不递归解包。每题派生内容最多 24 MiB，附件总数最多 48 个。
- 新增预处理器时，在此目录添加模块，在 `worker.py` 的 `inspect` 显式登记类型，返回类型与摘要。派生文件需同时加入入口的输出白名单。新增下一轮视图需要同步更新 `VIEWS`、`view` 和 `ctfboard/agents.py` 中的调用说明。运行 `python3 -m unittest tests.test_tools` 检查回归。
