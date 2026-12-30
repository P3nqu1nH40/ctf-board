"""OMP 答案提交接口。"""
from ctfboard.transport import Client


def payload(qid, answer):
    """平台需要的字段。题号保留原始字符串，答案原样提交。"""
    return {"checkpoint_id": qid, "flag": answer}


def verdict(response, qid):
    """只认平台明确的判分值。HTTP 200 不代表答对。"""
    if not isinstance(response, dict):
        return "unknown"
    data = response.get("data")
    if not isinstance(data, dict):
        return "unknown"
    passed = data.get("is_pass")
    if passed is True:
        return "accepted"
    if passed is False:
        return "rejected"
    return "unknown"


def submit(api, qid, answer):
    """框架仅传入已复核的答案。不要在这里循环重发或打印令牌和答案。"""
    path = api["submit_path"].replace("{id}", qid)
    response = Client(api).post(path, payload(qid, answer), form=False)
    return verdict(response, qid)
