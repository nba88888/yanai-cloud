"""可编排的 LLM stub：真实走 HTTP/SSE，用来验证流式、重试、超时、断流与备用切换。

设计原则：
- 只做“传输层”的模拟，不伪造任何厂商的真实能力或真实用量；
- 每个上游模型的第 N 次请求可以指定不同行为（ok / 429 / 500 / 401 / 断流 / 慢响应）；
- 同一个 stub 同时提供 OpenAI 兼容端点（/v1/chat/completions）和 Anthropic 端点（/v1/messages）。
"""

import json
import socket
import struct
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class StubLLM:
    def __init__(self):
        self.scenarios: dict[str, list[str]] = {}
        self.default = "ok"
        self.hits: list[str] = []
        self.headers_seen: list[dict] = []
        self.bodies_seen: list[dict] = []
        self._lock = threading.Lock()
        self.server: ThreadingHTTPServer | None = None
        self.port: int | None = None

    # ---- 编排接口 ----
    def expect(self, model: str, *behaviors: str) -> None:
        self.scenarios[model] = list(behaviors)

    def hit_count(self, model: str | None = None) -> int:
        with self._lock:
            return len(self.hits) if model is None else self.hits.count(model)

    def reset(self) -> None:
        with self._lock:
            self.scenarios.clear()
            self.default = "ok"
            self.hits.clear()
            self.headers_seen.clear()
            self.bodies_seen.clear()

    def _behavior_for(self, model: str) -> str:
        seq = self.scenarios.get(model)
        if not seq:
            return self.default
        return seq.pop(0) if len(seq) > 1 else seq[0]

    def start(self, port: int = 0) -> "StubLLM":
        handler = _make_handler(self)
        self.server = ThreadingHTTPServer(("127.0.0.1", port), handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def stop(self) -> None:
        if self.server:
            self.server.shutdown()
            self.server.server_close()

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"


def _sse(wfile, payload: dict) -> None:
    wfile.write(f"data: {json.dumps(payload, ensure_ascii=False)}\n\n".encode())
    wfile.flush()


def _make_handler(stub: StubLLM):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):  # 安静
            return

        def _json(self, status: int, body: dict) -> None:
            payload = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_POST(self):
            length = int(self.headers.get("content-length") or 0)
            body = json.loads(self.rfile.read(length) or b"{}")
            model = body.get("model", "")
            with stub._lock:
                stub.hits.append(model)
                stub.headers_seen.append({k.lower(): v for k, v in self.headers.items()})
                stub.bodies_seen.append(body)
            behavior = stub._behavior_for(model)

            if behavior.startswith("http_"):
                status = int(behavior.split("_")[1])
                self._json(status, {"error": f"stub {status}"})
                return
            if behavior.startswith("slow:"):
                time.sleep(float(behavior.split(":", 1)[1]))
                behavior = "ok"

            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.send_header("cache-control", "no-cache")
            self.send_header("connection", "close")
            self.end_headers()

            if self.path.endswith("/messages"):  # Anthropic 协议
                _sse(self.wfile, {"type": "message_start", "message": {"usage": {"input_tokens": 11}}})
                for piece in ["你好", "（anthropic）"]:
                    _sse(self.wfile, {"type": "content_block_delta", "delta": {"text": piece}})
                if behavior != "ok_no_usage":
                    _sse(self.wfile, {"type": "message_delta", "usage": {"output_tokens": 7}})
                _sse(self.wfile, {"type": "message_stop"})

            else:  # OpenAI 兼容协议
                for index, piece in enumerate(["你好", "，我是", "stub"]):
                    _sse(self.wfile, {"model": model, "choices": [{"index": 0, "delta": {"content": piece}}]})
                    if behavior == "midbreak" and index == 0:
                        # 只吐出一块就 RST：模拟网络中断 / 上游崩溃
                        self.connection.setsockopt(
                            socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0)
                        )
                        self.connection.close()
                        return
                if behavior != "ok_no_usage":
                    _sse(self.wfile, {"model": model, "choices": [],
                                      "usage": {"prompt_tokens": 37, "completion_tokens": 12}})
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()

    return Handler


def start(port: int = 0) -> StubLLM:
    return StubLLM().start(port)
