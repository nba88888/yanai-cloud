"""真实端到端验收：注册 → 建会话 → 三轮真实流式对话 → 查消息/用量。

只打本机正在运行的服务（127.0.0.1:8010），上游是真实 OpenRouter 免费模型。
不打印任何 Key。
"""

import json
import os
import sys

import httpx

BASE = os.environ.get("YANAI_BASE", "http://127.0.0.1:8010")
MODEL = "openrouter/nemotron-3.5-lightning-free"
EMAIL = "free-check@example.com"
PASSWORD = "FreeCheck!2026"

PROMPTS = [
    "用一句话介绍你自己，并说明你是哪个厂商的模型。",
    "刚才我问你的第一个问题是什么？请原样复述。",
    "把上面两轮的内容压成 10 个字以内的一句话。",
]


def stream_turn(c: httpx.Client, conv_id: int, text: str) -> dict:
    deltas, meta, usage, errors, done = [], None, None, [], False
    with c.stream(
        "POST",
        f"{BASE}/api/v1/chat/stream",
        json={"conversation_id": conv_id, "content": text, "model_slug": MODEL},
        timeout=180,
    ) as res:
        assert res.status_code == 200, res.read()
        for line in res.iter_lines():
            if not line.startswith("data: "):
                continue
            ev = json.loads(line[6:])
            t = ev.get("type")
            if t == "delta":
                deltas.append(ev.get("text", ""))
            elif t == "meta":
                meta = ev
            elif t == "usage":
                usage = ev
            elif t == "error":
                errors.append(ev)
            elif t == "done":
                done = True
    return {
        "text": "".join(deltas),
        "meta": meta,
        "usage": usage,
        "errors": errors,
        "done": done,
        "chunks": len(deltas),
    }


def main() -> int:
    out = {"base": BASE, "model": MODEL, "turns": [], "checks": {}}
    with httpx.Client(timeout=60) as c:
        r = c.post(f"{BASE}/api/v1/auth/register",
                   json={"email": EMAIL, "password": PASSWORD, "display_name": "免费模型验收"})
        if r.status_code == 409:
            r = c.post(f"{BASE}/api/v1/auth/login", json={"email": EMAIL, "password": PASSWORD})
        assert r.status_code in (200, 201), (r.status_code, r.text[:300])
        body = r.json()
        csrf = body.get("csrf_token") or ""
        if csrf:
            c.headers["X-CSRF-Token"] = csrf
        token = body.get("access_token")
        if token:
            c.headers["Authorization"] = f"Bearer {token}"

        conv = c.post(f"{BASE}/api/v1/conversations", json={"title": "真实免费模型验收"})
        assert conv.status_code in (200, 201), conv.text[:300]
        conv_id = conv.json()["id"]
        out["conversation_id"] = conv_id

        for i, p in enumerate(PROMPTS, 1):
            res = stream_turn(c, conv_id, p)
            out["turns"].append({"round": i, "prompt": p, **res})
            print(f"[轮 {i}] 增量片段={res['chunks']} 字数={len(res['text'])} "
                  f"model={res['meta'] and res['meta'].get('model')} "
                  f"usage={res['usage']} errors={[e.get('message') for e in res['errors']]}")

        detail = c.get(f"{BASE}/api/v1/conversations/{conv_id}").json()
        msgs = detail["messages"]
        out["messages"] = [{"id": m["id"], "role": m["role"], "len": len(m["content"]),
                            "model_slug": m.get("model_slug")} for m in msgs]
        summary = c.get(f"{BASE}/api/v1/usage/summary").json()
        out["usage_summary"] = summary

        # 真实额度计数（厂商侧）
        or_key = os.environ.get("OPENROUTER_API_KEY")
        if or_key:
            k = httpx.get("https://openrouter.ai/api/v1/key",
                          headers={"Authorization": f"Bearer {or_key}"}, timeout=30).json()
            out["free_model_daily_requests"] = (k.get("data") or {}).get("free_model_daily_requests")
            out["usage_usd"] = (k.get("data") or {}).get("usage")

    out["checks"] = {
        "sse_delta_rounds": sum(1 for t in out["turns"] if t["chunks"] > 1),
        "real_text_all_rounds": all(len(t["text"]) > 0 for t in out["turns"]),
        "no_errors": all(not t["errors"] for t in out["turns"]),
        "db_messages": len(out["messages"]),
        "all_models_are_free_slug": {t["meta"]["model"] for t in out["turns"] if t["meta"]},
    }
    path = os.path.join(os.path.dirname(__file__), "..", "evidence",
                        "e2e-free-chat-real.json")
    with open(path, "w") as f:
        json.dump(out, f, ensure_ascii=False, indent=2, default=list)
    print("\nCHECKS:", json.dumps(out["checks"], ensure_ascii=False, default=list))
    print("round1 回答:", out["turns"][0]["text"][:200])
    print("round2 回答:", out["turns"][1]["text"][:200])
    print("round3 回答:", out["turns"][2]["text"][:200])
    print("usage_summary.by_model:", json.dumps(summary.get("by_model"), ensure_ascii=False)[:400])
    print("free_model_daily_requests:", out.get("free_model_daily_requests"),
          "usage_usd:", out.get("usage_usd"))
    print("evidence:", os.path.abspath(path))
    return 0 if (out["checks"]["real_text_all_rounds"] and out["checks"]["no_errors"]) else 1


if __name__ == "__main__":
    sys.exit(main())
