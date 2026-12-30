"""Run installed Codex and Oh My Pi against deterministic loopback-only model replies."""
import asyncio
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from ctfboard.__main__ import configuration
from ctfboard.agents import Agents, preview, validate_report

PLAN = dict(order=["1"], reply="ok", guidance=[], dispatch=[])
ANSWER = dict(state="solved", findings="blue line", difficulty="低", message="",
              answer="blue", steps=[dict(action="read line 2", observation="blue")],
              next_file=0, next_offset=0, next_tool="auto", tool_input="", screenshot="finding",
              work=dict(tried="read", failed="", hypothesis="", next_step="", share="", near_finish=True))


class Mock(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        def send(obj, typed=False):
            if typed:
                self.wfile.write(f"event: {obj['type']}\n".encode())
            self.wfile.write(("data: " + json.dumps(obj) + "\n\n").encode())
            self.wfile.flush()
        if self.path.endswith("/responses"):
            result = PLAN
            if "独立核查" in json.dumps(body, ensure_ascii=False):
                result = dict(answer="blue", evidence="read line 2")
            elif "input_image" in json.dumps(body):
                result = {"state": "answered", "message": "blue"}
            item = dict(type="message", id="msg_1", role="assistant", status="completed",
                        content=[dict(type="output_text", text=json.dumps(result), annotations=[])])
            send(dict(type="response.created", response=dict(id="resp_1", status="in_progress")), True)
            send(dict(type="response.output_item.done", output_index=0, item=item), True)
            send(dict(type="response.completed",
                      response=dict(id="resp_1", status="completed", output=[item])), True)
        elif self.path.endswith("/chat/completions"):
            self.server.images.extend(
                part["image_url"]["url"].split(",", 1)[0]
                for msg in body["messages"] if isinstance(msg.get("content"), list)
                for part in msg["content"] if part["type"] == "image_url")
            def chunk(delta, finish=None):
                return dict(id="chatcmpl-test", object="chat.completion.chunk", created=1234567,
                            model=body["model"], choices=[dict(index=0, delta=delta, finish_reason=finish)])
            # The only tool in --no-tools + --output-schema mode is yield.
            call = dict(index=0, id="call_1", type="function",
                        function=dict(name="yield", arguments=json.dumps(dict(data=ANSWER))))
            send(chunk(dict(role="assistant", tool_calls=[call])))
            send(chunk({}, "tool_calls"))
            self.wfile.write(b"data: [DONE]\n\n")


class RealCli(unittest.IsolatedAsyncioTestCase):
    async def test_loopback(self):
        cfg = configuration("ccb.json")
        with tempfile.TemporaryDirectory() as tmp, ThreadingHTTPServer(("127.0.0.1", 0), Mock) as http:
            http.images = []
            port = http.server_port
            threading.Thread(target=http.serve_forever, daemon=True).start()
            url = f"http://127.0.0.1:{port}/v1"
            root = Path(tmp)
            (root / "config.toml").write_text(f"""
model = "gpt-5.4"
model_provider = "rehearsal"
[model_providers.rehearsal]
name = "rehearsal"
base_url = "{url}"
wire_api = "responses"
requires_openai_auth = false
""")
            (root / "models.yml").write_text(f"""
providers:
  rehearsal:
    baseUrl: {url}
    api: openai-completions
    apiKey: local-test-only
    models:
      - id: mock
        name: Mock
        input: ["text", "image"]
        contextWindow: 64000
        maxTokens: 4096
""")
            c = {**cfg, "state": tmp, "omp_model": "rehearsal/mock"}
            adapter = Agents(c)
            env = dict(HOME=tmp, CODEX_HOME=tmp, PI_CODING_AGENT_DIR=tmp,
                       PATH=os.environ["PATH"], NO_PROXY="127.0.0.1,localhost",
                       HTTPS_PROXY="http://127.0.0.1:1", HTTP_PROXY="http://127.0.0.1:1",
                       LANG="C.UTF-8", DO_NOT_TRACK="1")
            try:
                with patch.dict(os.environ, env, clear=True):
                    for cmd, expected in ((adapter.plan, PLAN), (adapter.solve, ANSWER)):
                        with self.subTest(cmd=cmd.__name__):
                            try:
                                reply = await asyncio.wait_for(cmd(dict(test=True)), 30)
                            except Exception:
                                for file in (root / "errors").glob("*"):
                                    print(file.read_text(errors="replace")[-1500:])
                                raise
                            self.assertEqual(reply, expected)
                            if cmd == adapter.solve:
                                validate_report(reply)
                    check = await adapter.verify(dict(description="line 2", files=[]), "blue")
                    self.assertEqual(check["state"], "pass")
                    self.assertEqual(http.images, [])
                    task = root / "tasks" / "photo"
                    (task / "attachments").mkdir(parents=True)
                    image = Path("examples/mobile.png").read_bytes()
                    name = "01-example image.png"
                    (task / "attachments" / name).write_bytes(image)
                    (task / "task.json").write_text(json.dumps(dict(
                        id="photo", description="图中有什么？", files=[dict(name=name, size=len(image))])))
                    context = dict(assigned=preview(root, "photo", (1, 8192)))
                    await asyncio.wait_for(adapter.solve(context), 30)
                    self.assertEqual(http.images, [])
                    c["omp_images"] = True
                    validate_report(await asyncio.wait_for(adapter.solve(context), 30))
                    self.assertEqual(http.images, ["data:image/png;base64"])
                    result = await asyncio.wait_for(adapter.assist({**context, "question": "哪种颜色？"}), 30)
                    self.assertEqual(result, {"state": "answered", "message": "blue"})
            finally:
                await asyncio.to_thread(http.shutdown)


if __name__ == "__main__":
    unittest.main()
