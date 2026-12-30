"""本地 OpenAI 兼容 stub：真实走 HTTP/SSE，用来验证流式、重试与备用模型。

只用于测试；不模拟任何厂商特性，也不产生"假模型回复"之外的用途。
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


LAST_REQUESTS: list[dict] = []
# 让指定上游模型固定返回 500，用来验证失败与备用切换（默认空，不影响其他用例）
FAIL_MODELS: set[str] = set()


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):  # 安静
        return

    def do_POST(self):
        length = int(self.headers.get("content-length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        model = body.get("model", "")
        LAST_REQUESTS.append(body)

        if model == "gpt-4o-mini" or model in FAIL_MODELS:  # 故意全失败，用来触发备用模型
            self.send_response(500)
            self.send_header("content-type", "application/json")
            payload = b'{"error":"stub upstream failure"}'
            self.send_header("content-length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return

        if "[ABORT]" in json.dumps(body, ensure_ascii=False):
            # 真实分块编码，先成功发两块，然后不发结束块直接断连接 → 客户端中途报错
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.send_header("transfer-encoding", "chunked")
            self.send_header("connection", "close")
            self.end_headers()
            for piece in ["前半段", "还没说完"]:
                payload = f'data: {json.dumps({"choices": [{"delta": {"content": piece}}]}, ensure_ascii=False)}\n\n'.encode()
                self.wfile.write(f"{len(payload):x}\r\n".encode() + payload + b"\r\n")
                self.wfile.flush()
            self.connection.close()
            return

        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("cache-control", "no-cache")
        self.send_header("connection", "close")
        self.end_headers()

        pieces = ["你好", "，我是", "stub 模型", "（真实 SSE 流）"]
        for piece in pieces:
            chunk = {
                "id": "chatcmpl-stub",
                "model": model,
                "choices": [{"index": 0, "delta": {"content": piece}}],
            }
            self.wfile.write(f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n".encode())
            self.wfile.flush()
        usage = {"id": "chatcmpl-stub", "model": model, "choices": [],
                 "usage": {"prompt_tokens": 37, "completion_tokens": 12}}
        self.wfile.write(f"data: {json.dumps(usage)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


def start(port: int = 8899) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", port), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
