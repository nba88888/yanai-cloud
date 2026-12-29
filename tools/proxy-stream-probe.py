"""对比：直连后端 8000 与经 Next 代理 3000，SSE 分片到达的时间差。

用来定位"浏览器端看不到打字效果"是后端不分片、还是代理缓冲。
每次各发 1 条真实免费模型请求（虎尾预算内，最多 2 次）。
"""
import json
import time

import httpx

EMAIL = "probe-stream@example.com"
PASSWORD = "ProbeStream!2026"
PROMPT = "用一句话回答：1+1 等于几？"


def login_and_conv(base: str) -> tuple[httpx.Client, int]:
    c = httpx.Client(base_url=base, timeout=180)
    r = c.post("/api/v1/auth/register",
               json={"email": EMAIL, "password": PASSWORD, "display_name": "流式探针"})
    if r.status_code == 409:
        r = c.post("/api/v1/auth/login", json={"email": EMAIL, "password": PASSWORD})
    assert r.status_code in (200, 201), (r.status_code, r.text[:200])
    csrf = r.json().get("csrf_token", "")
    if csrf:
        c.headers["X-CSRF-Token"] = csrf
    cv = c.post("/api/v1/conversations", json={"title": "流式对比"})
    assert cv.status_code in (200, 201), cv.text[:200]
    return c, cv.json()["id"]


def run(base: str, label: str, conv_id: int) -> dict:
    c = httpx.Client(base_url=base, timeout=180)
    # 复用同一账号登录态
    r = c.post("/api/v1/auth/login", json={"email": EMAIL, "password": PASSWORD})
    csrf = r.json().get("csrf_token", "")
    c.headers["X-CSRF-Token"] = csrf
    arrivals = []
    t0 = time.monotonic()
    with c.stream("POST", "/api/v1/chat/stream",
                  json={"conversation_id": conv_id, "content": PROMPT,
                        "model_slug": "openrouter/nemotron-3.5-lightning-free"}) as res:
        assert res.status_code == 200, res.read()[:300]
        for line in res.iter_lines():
            if not line.startswith("data: "):
                continue
            ev = json.loads(line[6:])
            if ev.get("type") == "delta":
                arrivals.append((round(time.monotonic() - t0, 3), len(ev.get("text", ""))))
            if ev.get("type") in ("done", "error"):
                break
    gaps = [arrivals[i][0] - arrivals[i - 1][0] for i in range(1, len(arrivals))]
    return {
        "label": label, "chunks": len(arrivals),
        "first_at_s": arrivals[0][0] if arrivals else None,
        "last_at_s": arrivals[-1][0] if arrivals else None,
        "spread_s": round(arrivals[-1][0] - arrivals[0][0], 3) if len(arrivals) > 1 else 0,
        "max_gap_s": round(max(gaps), 3) if gaps else None,
        "all_same_instant": len(arrivals) > 1 and (arrivals[-1][0] - arrivals[0][0]) < 0.2,
    }


def main() -> None:
    c, conv_id = login_and_conv("http://127.0.0.1:8000")
    a = run("http://127.0.0.1:8000", "直连后端 8000", conv_id)
    b = run("http://127.0.0.1:3000/backend", "经 Next 代理 3000", conv_id)
    print(json.dumps({"direct": a, "via_next_proxy": b}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
