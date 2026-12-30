"""每场比赛只改这里的参数。特殊列表、详情与判分格式分别在 pull.py、submit.py 处理。"""

# 每场使用新的小写标识。ccb 沿用原黑板，其余标识自动使用独立目录。
CONTEST_ID = "ccb"

RACE_ID = ""  # 请先填写本场公开标识并核对 base_url
RACE_BASE = "/api/ct/web/jeopardy_race/race/" + RACE_ID

API = {
    "base_url": "https://example.invalid",
    "auth_header": "Authorization",  # 令牌来自环境变量 CTF_TOKEN
    "auth_prefix": "JWT ",
    "adapter": "ccb",

    # 主控拉题。list_path 留空关闭远程拉取，支持 {page} 和 {id}。
    "list_path": "",  # 按需配置 RACE_BASE + "/checkpoints/?direction="
    "detail_path": "",  # 按需配置 RACE_BASE + "/checkpoints/{id}/"
    "fields": {
        "items": "data.list",
        "detail": "data",
        # "has_more": "data.has_more",
        "id": "resource_id",
        "name": "name",
        "category": "direction",
        "description": "desc",
        "files": "attachment",
        "file_url": "url",
        "file_name": "name",
    },

    # OMP 交题。提交记录由 checkpoint_id 定位，路径不需要 {id}。
    "submit_path": "",  # 按需配置 RACE_BASE + "/flag/"
    "auto_submit": False,
}
