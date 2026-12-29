"""本地 OpenAI 兼容 SSE 服务，仅用于验证流式链路（不冒充任何厂商）。

启动：python tools/stub_provider_server.py  （监听 127.0.0.1:8899）
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from tests.stub_provider import start  # noqa: E402

if __name__ == "__main__":
    server = start(8899)
    print("stub provider on http://127.0.0.1:8899/v1  （Ctrl+C 停止）", flush=True)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        server.shutdown()
