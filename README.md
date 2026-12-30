<p align="center">
  <img src="docs/images/crew.svg" width="316" alt="控制台里的五个像素机器人，分别代表五个 OMP 槽位">
</p>

<h1 align="center">CTF Board · 赛场黑板</h1>

<p align="center">
  <strong>题目换人，线索留在黑板上。</strong><br>
  一场比赛，一块本地黑板。用 OpenCode 或 Codex 协调最多 5 个 Oh My Pi（OMP）智能体。
</p>

<p align="center">
  <a href="#demo">🎮 离线演练</a> ·
  <a href="#wp">📸 图文 WP</a> ·
  <a href="docs/guide.md">📖 操作手册</a> ·
  <a href="contest/README.md">🔌 比赛接口</a> ·
  <a href="tools/README.md">🧰 工具箱</a>
</p>

[![CTF Board 控制台实拍，五个智能体正在处理不同题目，下面是共享黑板和主控对话](docs/images/console.png)](docs/images/console.png)

*离线演练开场，11 道题，5 道求解中，3 道已归档。卡片上的彩条表示这一轮分配的时间用了多少。点击截图可看原图。*

<a name="demo"></a>

## 🎮 开一局离线演练

在 Linux 或 WSL 下进入项目根目录，准备好 Python 3.10 或更高版本。演练只用标准库，无需 API Key、模型或比赛账号。

```bash
python3 -m ctfboard web --demo --port 0
```

在本机浏览器打开终端打印的**完整链接**。`--port 0` 会选一个空闲端口。链接里有临时访问密钥，请勿转发。退出时在终端按 <kbd>Ctrl</kbd> + <kbd>C</kbd>，只关标签页会让服务继续运行。

### 试着接手「灯塔信号」

1. 点开 **#103 灯塔信号**。两盏灯分别每 6 秒和 8 秒闪一次，交接记录里已经有了这条线索。
2. 关闭详情，在右侧对话框输入 `/note 103 分别列出两盏灯闪烁的时刻，找第一次重合。` 再点开题目，查看新增的备注。
3. 点击 **立即查新**。第 12 题「钟楼来信」登上黑板。试试挂起 #103，看看空出的槽位接了哪道题。

<p align="center">
  <a href="docs/images/task.png"><img src="docs/images/task.png" width="308" alt="灯塔信号的交接记录、题面、操作按钮与事件时间线"></a>
  &nbsp;&nbsp;
  <a href="docs/images/mobile.png"><img src="docs/images/mobile.png" width="233" alt="窄屏控制台，可横向滚动智能体卡片，在顶部打开对话"></a>
</p>

*题目详情与窄屏布局，均截自同一次本地演练。演练使用预设回复，调度、留言和归档由框架实际执行。*

## 🧭 比赛进行时

| 遇到的情况 | 在黑板上怎么做 |
| --- | --- |
| 📝 换人接题 | 交接时带上已知事实、尝试过的方法和下一步。用 `/note 103 …` 给题目留线索，用 `/tell 3 …` 给 3 号槽位发消息。 |
| 🛟 连续几轮没有进展 | 主控可调整顺序、交接或延长时间。收到求助时，你可以让主控回答、自己补充线索，或让原智能体换思路。手动挂起的题由你解除。 |
| 🔎 附件读不完 | 按需启用 OCR、表格预览、压缩包目录或音视频摘要。智能体可以分段读取原文，也能共享可复用的方法。 |
| 🚩 刚找到一个 Flag | 分开看「等待复核」「复核通过」「平台通过」。本地复核通过后才能归档，平台判分以接口回执或人工核实为准。 |
| 💾 比赛中断 | 用相同配置重启，黑板从 SQLite 恢复记录。先前保存的发现、附件读取位置和每题截图都在。 |

<a name="wp"></a>

## 📸 从操作记录到图文 WP

[![图文 WP 编辑器实拍，左侧管理五张截图，中间编辑 Markdown，右侧同步预览](docs/images/writeup.png)](docs/images/writeup.png)

这份 [《颜色表》图文 WP](docs/sample/WP.md) 用仓库里的 [colors.txt](examples/colors.txt) 做了本地验证。打开成稿可以对照 Python 代码、终端输出和 5 张步骤图。演练模式关闭了截图功能，编辑器截图来自单独运行的本地样题。

- **取证**　按题保存题面、附件分析、关键发现与验证结果。终端截图使用实际执行记录。
- **编辑**　粘贴补图，裁剪、画红框或遮挡敏感区域。调整顺序后在右侧检查图文位置。
- **导出**　下载 `WP.md` 或带 `screenshots/` 的 ZIP。缺图可以稍后补，已解出的题不会因此重新排队。

## 🧰 接上自己的环境

| 我想做什么 | 从哪里开始 |
| --- | --- |
| 导入本地题包 | 参照 [题目清单](examples/tasks.json)，用 [本地配置](examples/local.json) 试跑下面两条命令。 |
| 使用真实模型 | 按 [操作手册](docs/guide.md) 配置主控和 OMP。主控支持 OpenCode 或 Codex，也能单独给某道题选模型。 |
| 开启附件分析、截图或调试 | 查看 [工具依赖](tools/README.md) 和 [可选的 Linux 工具箱](tools/ctf/README.md)。截图用 Edge、Puppeteer、xterm.js 和 Pillow。 |
| 更换比赛 | 在 [contest/](contest/README.md) 配置接口，先只读拉题，核对字段和判分规则后再决定是否启用自动提交。 |

```bash
python3 -m ctfboard -c examples/local.json pull
python3 -m ctfboard -c examples/local.json show sample-01
```

> **使用边界**　请先确认比赛允许 AI 协作、向模型服务发送题面以及自动提交。正式运行可能产生模型费用。发布代码或反馈问题时，请移除密钥、登录信息、私人题包和比赛记录。

## 🤝 一起改进

欢迎带着一个能复现的小例子来提 Issue 或 PR。调度问题可以写下题号和操作顺序，界面问题可以附上浏览器宽度和脱敏截图。使用 `--demo` 就能复现的问题最容易一起排查。
