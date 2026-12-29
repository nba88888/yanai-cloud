"""真实免费模型验收脚本（用真 Key 打真厂商，不是 stub）。

用法（Key 只从环境变量读，绝不打印明文）：
    cd backend
    OPENROUTER_API_KEY=*** .venv/bin/python ../tools/free-model-live-check.py
或先在 .env 里配置 OPENROUTER_API_KEY，再用 systemd/环境注入运行本服务后执行本脚本。

安全边界（本脚本自身也是一条调用入口，必须与主服务同一条白名单）：
- FREE_CHAIN 只允许 registry.FREE_ONLY_SLUGS 里的三个真实 :free 变体；
- 启动即校验整条链，任何一条不在白名单 → 直接退出，不发任何上游请求；
- try_model() 在调用 client 之前再核一次 spec，白名单之外一律拒绝；
- 永远不会调用付费模型，也不会读 FREE_ONLY_ENFORCED 之类的"放行开关"（服务端没有这个开关）。

策略差异（重要）：本脚本是**一次性真实验收**，每个模型最多一次 POST，失败即停、
不重试、不自动切换；生产服务的"最多 3 次 POST、同一模型最多 2 次、429 可受控切到另一免费模型"
是另一套策略（backend/app/llm/service.py 的 stream_model_controlled），两者互不影响。

做的事：
1) 调 OpenRouter /api/v1/key 读今天的免费模型请求用量（真实计数，地址走 base_url_for）
2) 按 FREE_CHAIN 顺序逐个真实流式调用，每个模型一次 POST、打印真实增量文本
3) 任一次失败（含 429）立即停止，不再尝试后面的模型，绝不切付费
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

from app.llm.client import (  # noqa: E402
    PaymentRequiredError, RateLimitError, UpstreamError, api_key_for, base_url_for, stream_chat,
)
from app.llm.registry import BY_SLUG, FREE_ONLY_SLUGS, ModelSpec, is_free_only  # noqa: E402

# 只允许白名单内的三个 :free 变体；顺序即验收顺序
FREE_CHAIN = [
    "openrouter/glm-5.3-free",
    "openrouter/nemotron-3.5-lightning-free",
    "openrouter/gemma-4-31b-free",
]


class WhitelistViolation(SystemExit):
    """脚本自身的白名单拦截：说明这条链路不会发出任何上游请求。"""


def resolve_chain(chain: list[str] | None = None) -> list[ModelSpec]:
    """把 slug 链解析成 spec 并逐个过白名单；任何一条不合规直接抛 WhitelistViolation。"""
    resolved: list[ModelSpec] = []
    for slug in (chain if chain is not None else FREE_CHAIN):
        spec = BY_SLUG.get(slug)
        if spec is None:
            raise WhitelistViolation(f"拒绝执行：{slug} 不在模型注册表中")
        if not is_free_only(spec):
            raise WhitelistViolation(
                f"拒绝执行：{slug}（上游 {spec.upstream_model}）不在本阶段 :free 白名单内，"
                f"只允许 {'/'.join(FREE_ONLY_SLUGS)}"
            )
        resolved.append(spec)
    return resolved


def mask(key: str | None) -> str:
    if not key:
        return "(未配置)"
    return f"{key[:6]}…{key[-4:]}" if len(key) > 12 else "***"


def key_status() -> dict:
    key = api_key_for("openrouter")
    if not key:
        return {"error": "OPENROUTER_API_KEY 未配置"}
    # 与主服务同一条地址构造逻辑：生产只能打官方 HTTPS，开发只允许回环，绝不硬编码绕过
    base = base_url_for("openrouter")
    with httpx.Client(timeout=20) as c:
        res = c.get(f"{base}/key", headers={"Authorization": f"Bearer {key}"})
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


async def try_model(spec: ModelSpec, prompt: str) -> dict:
    # 调用前最后一道检查：绝不允许白名单外的模型发出请求
    if not is_free_only(spec):
        raise WhitelistViolation(
            f"拒绝调用：{spec.slug}（上游 {spec.upstream_model}）不在 :free 白名单内"
        )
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
    except RateLimitError as exc:
        error = f"RATE_LIMITED(429): {exc.user_message}"
    except PaymentRequiredError as exc:
        error = f"PAYMENT_REQUIRED(402): {exc.user_message}"
    except UpstreamError as exc:
        error = f"{exc.kind}({exc.status}): {exc.user_message}"
    except Exception as exc:  # noqa: BLE001
        error = f"{type(exc).__name__}: {exc}"
    print()
    return {
        "slug": spec.slug,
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
    # 先校验整条链：不合规就在这里退出，后面任何 HTTP 都不会发生
    chain = resolve_chain()
    key = api_key_for("openrouter")
    print(f"OpenRouter Key：{mask(key)}")
    print(f"验收链（全部 :free）：" + " → ".join(s.slug for s in chain))
    status = key_status()
    print(f"账户额度状态：{json.dumps(status, ensure_ascii=False)}")
    prompt = "用两句话介绍你自己，并说明你是哪个模型。"
    runs = []
    for spec in chain:
        print(f"\n=== 真实调用 {spec.slug}（上游 {spec.upstream_model}，单次 POST）===")
        r = await try_model(spec, prompt)
        runs.append(r)
        print(f"结果：ok={r['ok']} 字数={r['chars']} 耗时={r['latency_ms']}ms "
              f"usage={r['usage']} 错误={r['error']}")
        if not r["ok"]:
            # 失败即停：不重试、不切到下一条免费模型，也不存在任何付费备用
            print(f"已停止：{spec.slug} 本次失败，后续模型不再尝试（不重试、不自动切换）。")
            break
    evidence = {
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "mode": "real-vendor-no-stub",
        "chain": [s.slug for s in chain],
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
