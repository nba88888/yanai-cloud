"""真实免费模型验收脚本（用真 Key 打真厂商，不是 stub）。

用法（Key 只从环境变量读，绝不打印明文）：
    cd backend
    OPENROUTER_API_KEY=*** .venv/bin/python ../tools/free-model-live-check.py
或先在 .env 里配置 OPENROUTER_API_KEY，再用 systemd/环境注入运行本服务后执行本脚本。

做的事：
1) 调 OpenRouter /api/v1/key 读今天的免费模型请求用量（真实计数）
2) 用 app.llm.client 真实流式调用 openrouter/glm-5.3-free，打印真实增量文本
3) 轮询 fallback：glm 失败时自动落到 nemotron（同为免费变体），失败就报错不切付费
4) 落一份 evidence JSON：模型、耗时、真实 usage（厂商没给就标 missing）
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

import httpx  # noqa: E402

from app.llm.client import FreeQuotaError, api_key_for, stream_chat  # noqa: E402
from app.llm.registry import BY_SLUG  # noqa: E402

FREE_CHAIN = ["openrouter/glm-5.3-free", "openrouter/nemotron-3.5-lightning-free", "openrouter/free"]


def mask(key: str | None) -> str:
    if not key:
        return "(未配置)"
    return f"{key[:6]}…{key[-4:]}" if len(key) > 12 else "***"


def key_status() -> dict:
    key = api_key_for("openrouter")
    if not key:
        return {"error": "OPENROUTER_API_KEY 未配置"}
    with httpx.Client(timeout=20) as c:
        res = c.get("https://openrouter.ai/api/v1/key", headers={"Authorization": f"Bearer {key}"})
    if res.status_code >= 400:
        return {"error": f"HTTP {res.status_code}", "body": res.text[:200]}
    data = res.json().get("data") or {}
    return {
        "label": data.get("label"),
        "usage_usd": data.get("usage"),
        "limit_usd": data.get("limit"),
        "free_model_daily_requests": data.get("free_model_daily_requests"),
        "is_free_tier": data.get("is_free_tier"),
    }


async def try_model(slug: str, prompt: str) -> dict:
    spec = BY_SLUG[slug]
    started = time.monotonic()
    parts: list[str] = []
    usage = {"prompt_tokens": None, "completion_tokens": None, "source": "missing"}
    raw_model = None
    error = None
    try:
        async for chunk in stream_chat(spec, [{"role": "user", "content": prompt}]):
            if chunk.delta:
                parts.append(chunk.delta)
                print(chunk.delta, end="", flush=True)
            if chunk.done:
                usage = {"prompt_tokens": chunk.usage.prompt_tokens,
                         "completion_tokens": chunk.usage.completion_tokens,
                         "source": chunk.usage.source}
                raw_model = chunk.raw_model
    except FreeQuotaError as exc:
        error = f"FREE_QUOTA: {exc.message}"
    except Exception as exc:  # noqa: BLE001
        error = f"{type(exc).__name__}: {exc}"
    print()
    return {
        "slug": slug,
        "upstream_model": spec.upstream_model,
        "ok": bool(parts) and error is None,
        "chars": sum(len(p) for p in parts),
        "text": "".join(parts),
        "usage": usage,
        "raw_model": raw_model,
        "latency_ms": int((time.monotonic() - started) * 1000),
        "error": error,
    }


async def main() -> int:
    key = api_key_for("openrouter")
    print(f"OpenRouter Key：{mask(key)}")
    status = key_status()
    print(f"账户额度状态：{json.dumps(status, ensure_ascii=False)}")
    prompt = "用两句话介绍你自己，并说明你是哪个模型。"
    runs = []
    for slug in FREE_CHAIN:
        print(f"\n=== 真实调用 {slug} ===")
        r = await try_model(slug, prompt)
        runs.append(r)
        print(f"结果：ok={r['ok']} 字数={r['chars']} 耗时={r['latency_ms']}ms "
              f"usage={r['usage']} 错误={r['error']}")
        if r["ok"]:
            break
    evidence = {
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "mode": "real-vendor-no-stub",
        "key_masked": mask(key),
        "key_status": status,
        "prompt": prompt,
        "runs": runs,
        "verdict": "real_call_ok" if runs and runs[-1]["ok"] else "real_call_failed",
        "note": "usage.source=missing 表示厂商未返回 usage，已如实标记，未伪造 token 数。",
    }
    out = ROOT / "evidence" / f"free-model-live-{datetime.now(timezone.utc):%Y%m%d-%H%M%S}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n证据已写入：{out}")
    print(f"结论：{evidence['verdict']}")
    return 0 if evidence["verdict"] == "real_call_ok" else 2


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
