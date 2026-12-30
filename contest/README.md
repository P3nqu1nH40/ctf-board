# 比赛接口

运行比赛接口时，请使用独立的本地配置。若项目根目录尚无 `ccb.local.json`，可执行 `cp -n ccb.json ccb.local.json`，在副本中设置 `"contest": true`。之后换比赛只需修改本目录并重启主控。旧版只含 `api` 的 JSON 按原设置拉题，离线演练不启用自动交题。

| 文件 | 负责什么 | 什么时候改 |
| --- | --- | --- |
| [config.py](config.py) | 比赛标识、地址、鉴权头、拉题与提交路径、题目字段、交题开关 | 每场都检查 |
| [pull.py](pull.py) | 主控按页读取列表、补全详情、下载附件 | 分页规则、嵌套结构或请求方式不同 |
| [submit.py](submit.py) | 把 OMP 的已复核答案转换成请求，再解析平台判分 | 答案字段、表单格式或判分值不同 |

## 换一场比赛

1. 先停止旧服务。在 `config.py` 将 `CONTEST_ID` 改为唯一标识，例如 `spring-2026`。只用小写字母、数字、短横线或下划线，开头用字母或数字，最多 48 个字符。
2. 按主办方允许的接口填写 `API`。先保持 `"auto_submit": False`。确认比赛允许使用相应的模型服务和自动交题。只用有权使用的账号。
3. 在项目根目录执行下面的检查。若未创建工具虚拟环境，请将下面的 `tools/.venv/bin/python` 换成 `python3`。启动服务的进程需要继承 `CTF_TOKEN`。不要把令牌写进脚本、URL、题面、配置文件或聊天消息。无需鉴权时将 `auth_header` 设为空字符串，并跳过读取令牌的两行。
4. 核对样题、附件和判分规则后，按需要设置 `submit_path` 并将 `auto_submit` 改成 `True`，再启动 Web 服务。每次修改脚本或更换令牌都要重启。不要在新旧服务同时运行时切换配置。

```bash
read -r -s -p '比赛令牌 ' CTF_TOKEN
export CTF_TOKEN
tools/.venv/bin/python -m ctfboard -c ccb.local.json doctor
tools/.venv/bin/python -m ctfboard -c ccb.local.json pull
tools/.venv/bin/python -m ctfboard -c ccb.local.json status
# 核对无误后启动
tools/.venv/bin/python -m ctfboard -c ccb.local.json web --port 8765
```

`doctor` 只检查配置，`pull` 只取题。远程列表路径留空时仍会读取本地清单。新标识使用配置文件所在目录下的 `runtime/contests/<标识>/` 和 `inbox/<标识>/tasks.json`。保留标识 `ccb` 会沿用原来的 `state` 和 `manifest`。切回原标识可继续使用原进度。不同比赛即使共用一个网站，也要用不同标识。

## 主控拉题

`API.items()` 逐个返回题目摘要，`API.detail(row, qid)` 返回补全后的题目字典，`API.open(path)` 返回可读的二进制响应流。框架负责定时检查、题号去重、附件限额、预处理及入库。默认每 300 秒检查一次，也可以在 Web 点「立即查新」。同号时本地清单优先。

以下路径和响应仅用于说明字段格式，没有绑定真实比赛。下表用点号表示 `API` 字典的嵌套键，例如 `API.fields.items` 对应 `API["fields"]["items"]`。普通 JSON 接口通常只需要修改 `config.py`。字段名不规则时可以在 `pull.py` 将平台记录转换成下列格式。

### 列表带完整题面

若列表已包含全部题面和附件，`detail_path` 留空。页码从 1 开始。列表可以只有一页，此时移除 `{page}`。示例请求为 `GET /example/questions?page=1`。

```json
{
  "data": {
    "items": [
      {
        "id": 123,
        "name": "颜色表",
        "category": "puzzle",
        "description": "取第二行的颜色。",
        "attachments": [
          {"name": "colors.txt", "url": "/example/files/456"}
        ]
      }
    ],
    "has_more": false
  }
}
```

`API.fields.items` 设为 `data.items`，`API.fields.has_more` 可选填 `data.has_more`，值应为 JSON 布尔值。分页模式未指定 `has_more` 时，返回空数组才停止，最多 100 页。顶层就是数组时 `items` 填空字符串。

### 列表与详情分离

列表至少提供题号。`detail_path` 中的 `{id}` 会替换为题号。示例详情请求为 `GET /example/questions/123`。详情对象覆盖列表中同名字段，题号必须一致。

```json
{
  "data": {
    "id": 123,
    "description": "取第二行的颜色。",
    "attachments": ["/example/files/colors.txt"]
  }
}
```

对这两份示例，请把 `API` 的 `adapter` 设为空字符串，再按以下样例映射字段。

| 配置项 | 示例值 | 含义 |
|---|---|---|
| `API.list_path` | `/example/questions?page={page}` | 列表路径，空字符串关闭远程请求 |
| `API.detail_path` | `/example/questions/{id}` | 可选详情路径 |
| `API.fields.items` | `data.items` | 列表响应到题目数组的路径 |
| `API.fields.detail` | `data` | 详情响应到题目对象的路径，根对象填空字符串 |
| `API.fields.has_more` | `data.has_more` | 列表响应是否存在下一页 |
| `API.fields.id` | `id` | 题号，可为数字或 1 至 96 位字母、数字、下划线和短横线 |
| `API.fields.name` | `name` | 题名 |
| `API.fields.category` | `category` | 题目分类，也可填 `category.name` 等嵌套路径 |
| `API.fields.description` | `description` | 题面字符串 |
| `API.fields.files` | `attachments` | 附件数组，缺省按无附件处理 |
| `API.fields.file_url` | `url` | 附件对象中的下载路径 |
| `API.fields.file_name` | `name` | 附件展示名称，缺省从 URL 提取 |

字段路径只支持用点号逐级取对象属性。附件数组也支持字符串路径。`CTF_TOKEN` 由主控从环境读取，本例使用的鉴权头为 `Authorization`，前缀为 `Bearer `，注意末尾空格。自定义头按主办方文档修改 `auth_header` 和 `auth_prefix`，无鉴权可把 `auth_header` 设为空字符串。

## OMP 交题

OMP 只回报候选答案与复现步骤。主控独立复核通过并归档后，框架从数据库取回同一候选答案，调用 `submit(api, qid, answer)`。无需在 OMP 内配置平台登录信息。提交和判分在后台串行进行，不占用解题槽位。

当前 [submit.py](submit.py) 发送 `checkpoint_id` 和 `flag` 两个 JSON 字段，按 `data.is_pass` 的布尔值判断结果。若平台使用 `data.status` 等其他字段，请按文档修改 `verdict()`。若平台要求字段 `challenge_id`、`answer`，可将请求体函数改为下例。

```python
def payload(qid, answer):
    return {"challenge_id": qid, "answer": answer}
```

普通 URL 编码表单在 `submit.py` 中使用 `form=True`。判分字段在 `verdict(response, qid)` 里映射，保持以下三个返回值。HTTP 200 或收到回执本身无法证明答案正确。

| 返回值 | 默认示例 | 黑板处理 |
| --- | --- | --- |
| `accepted` | `data.is_pass is True` | 标记「平台通过」，同步统计和图文 WP |
| `rejected` | `data.is_pass is False` | 保留原归档文件，挂起并求助，避免反复提交错误答案 |
| `unknown` | 字段缺失、格式错误或尚无明确判分 | 保留「复核通过」，显示「待核对」，由用户查平台记录 |

- 自动提交仅适用于本场远程拉取的题目。演练、本地清单、旧归档和没有来源标记的题包不会自动交题。关闭期间已复核归档的答案不会补交。
- 正在暂停时不发送新请求。设置了比赛截止时间时，过期不再发起新提交。已发出的请求可能仍然返回结果。
- 同一题的相同答案自动发送至多一次。待发送记录可在重启后恢复。若正在发送时断线、服务中断或判分不明，不会自动重发。请核对平台记录后在题目详情点「标记平台通过」或「平台驳回并重做」。手动反馈优先于迟到的接口响应。
- 比赛标识、站点、列表路径与拉题时不符，或排队后更换提交路径时，框架不会把旧请求发往新接口。若队伍账号变更，请更换标识。默认请求只访问同源 HTTPS，HTTP 限本机，不跟随重定向。
- JSON 响应限 4 MiB，单题最多 48 个附件，合计 128 MiB。下载 URL 和鉴权头不写入题包。接口脚本是受信任的本地代码，只放自己审查过的代码。

## 本机联调

```bash
tools/.venv/bin/python -m unittest -v tests.test_contest tests.test_board
```

`tests.test_contest` 使用本机回环服务，样例按 `id` 和 `data.status` 判分，与当前 `checkpoint_id` 和 `data.is_pass` 格式不同。联调前请把测试中的列表、请求体和响应样本同步改成平台提供的无敏感信息样例。不要使用真实比赛试交答案来测试错误分支。
