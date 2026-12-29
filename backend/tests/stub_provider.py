"""本地 OpenAI 兼容 stub：真实走 HTTP/SSE，用来验证流式、重试与备用模型。

只用于测试；不模拟任何厂商特性，也不产生"假模型回复"之外的用途。
"""

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


LAST_REQUESTS: list[dict] = []


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):  # 安静
        return

    def _fail(self, status: int, message: str) -> None:
        payload = json.dumps({"error": {"message": message, "code": status}},
                             ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self):
        length = int(self.headers.get("content-length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        model = body.get("model", "")
        body_text = json.dumps(body, ensure_ascii=False)
        LAST_REQUESTS.append(body)

        # 指定状态码（402/401/403/400/500 等）：用于验证状态码分级与 fail-fast
        forced = re.search(r"\[HTTP:(\d{3})\]", body_text)
        if forced:
            status = int(forced.group(1))
            self._fail(status, f"stub forced HTTP {status}")
            return

        if "[QUOTA]" in body_text:
            # 模拟免费额度耗尽：OpenRouter 风格 429，用于验证"明确报错且不切付费"
            self._fail(429, "free model daily limit reached")
            return

        # 只对指定上游模型 429：用于验证"429 不重试原模型、可切下一条免费模型后成功"
        one = re.search(r"\[QUOTA_ONE:([^\]]+)\]", body_text)
        if one and model == one.group(1):
            self._fail(429, "free model daily limit reached")
            return

        # Anthropic 原生协议端点：/v1/messages（用于验证 message_stop 结束标记）
        is_anthropic = self.path.split("?")[0].rstrip("/").endswith("/messages")
        if is_anthropic:
            self._anthropic(body, body_text)
            return

        if "[EMPTY]" in body_text:
            # 200 但没有任何内容块：用于验证"空回答不得记成功、不得重试"
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.send_header("cache-control", "no-cache")
            self.send_header("connection", "close")
            self.end_headers()
            usage = {"id": "chatcmpl-stub", "model": model, "choices": [],
                     "usage": {"prompt_tokens": 21, "completion_tokens": 0}}
            self.wfile.write(f"data: {json.dumps(usage)}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
            return

        if model == "gpt-4o-mini":  # 故意全失败，用来触发备用模型
            self._fail(500, "stub upstream failure")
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

        if "[OPENAI_EOF_PARTIAL]" in body_text:
            # 有内容但缺 [DONE]：干净 EOF，验证"截断不得伪装成功"
            payload = b"".join(
                f'data: {json.dumps({"choices": [{"delta": {"content": p}}]}, ensure_ascii=False)}\n\n'.encode()
                for p in ["前半段", "没说完"]
            )
            self._send_sse(payload)
            return

        if "[OPENAI_EOF_EMPTY]" in body_text:
            # 200 但一个内容块也没有、也不发 [DONE]：干净 EOF
            self._send_sse(b"")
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
        if "[NOUSAGE]" not in json.dumps(body, ensure_ascii=False):
            self.wfile.write(f"data: {json.dumps(usage)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


    def _send_sse(self, payload: bytes) -> None:
        """发一段确定的 SSE 正文后干净关闭连接（content-length 精确，客户端看到的是正常 EOF）。"""
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("cache-control", "no-cache")
        self.send_header("content-length", str(len(payload)))
        self.send_header("connection", "close")
        self.end_headers()
        if payload:
            self.wfile.write(payload)
        self.wfile.flush()

    def _anthropic(self, body: dict, body_text: str) -> None:
        """Anthropic 原生流：正常以 message_stop 结束；两个 EOF 变体不带结束标记。"""

        def evt(obj: dict) -> bytes:
            return f"event: {obj['type']}\ndata: {json.dumps(obj, ensure_ascii=False)}\n\n".encode()

        start = evt({"type": "message_start", "message": {
            "id": "msg_stub", "type": "message", "role": "assistant",
            "model": body.get("model", ""), "usage": {"input_tokens": 23}}})
        delta1 = evt({"type": "content_block_delta", "index": 0,
                      "delta": {"type": "text_delta", "text": "前半段"}})
        delta2 = evt({"type": "content_block_delta", "index": 0,
                      "delta": {"type": "text_delta", "text": "后半段"}})
        stop = evt({"type": "message_stop"})

        if "[ANTHROPIC_EOF_EMPTY]" in body_text:
            self._send_sse(b"")
            return
        if "[ANTHROPIC_EOF_PARTIAL]" in body_text:
            self._send_sse(start + delta1)
            return
        self._send_sse(start + delta1 + delta2 +
                       evt({"type": "message_delta", "delta": {"stop_reason": "end_turn"},
                            "usage": {"output_tokens": 8}}) + stop)


def start(port: int = 8899) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", port), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
