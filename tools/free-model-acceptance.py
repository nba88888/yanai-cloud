#!/usr/bin/env python3
"""第九阶段真实验收：对真实免费通道发起真实调用，并把证据落盘。

要求（不可降低）：
- 真的打到厂商的公开免费接口（Pollinations Classic，免密钥），不是本地 stub；
- 流式必须是逐块到达的 SSE；
- 消息必须真落库，用量 token 必须来自厂商返回的 usage；
- 免费通道限流时必须由平台明确报错，且不产生任何付费调用。

用法：python tools/free-model-acceptance.py
输出：evidence/free-models-<时间戳>.json + 终端摘要
"""

import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

BASE = os.environ.get("YANAI_BASE", "http://127.0.0.1:8000")
ROOT = Path(__file__).resolve().parent.parent
EVIDENCE = ROOT / "evidence"
EMAIL = f"free-accept-{int(time.time())}@example.com"
PASSWORD = "freeaccept2026"
MODEL = "pollinations/openai-fast"

report: dict = {"generated_at": datetime.now(timezone.utc).isoformat(), "base": BASE, "checks": []}


def check(name: str, ok: bool, detail, skipped: bool = False):
    report["checks"].append({"name": name, "ok": bool(ok), "skipped": skipped, "detail": detail})
    tag = "SKIP " if skipped else ("PASS " if ok else "FAIL ")
    print(tag + name + " -> " + json.dumps(detail, ensure_ascii=False)[:300])
    return ok


def sse(client: httpx.Client, headers: dict, payload: dict) -> tuple[int, list[dict], float]:
    events: list[dict] = []
    first_chunk_at = None
    started = time.monotonic()
    with client.stream("POST", "/api/v1/chat/stream", json=payload, headers=headers) as res:
        if res.status_code != 200:
            body = res.read().decode("utf-8", "ignore")
            return res.status_code, [{"type": "http_error", "body": body}], 0.0
        for line in res.iter_lines():
            if not line.startswith("data: "):
                continue
            evt = json.loads(line[6:])
            if first_chunk_at is None:
                first_chunk_at = time.monotonic() - started
            events.append(evt)
    return 200, events, first_chunk_at or 0.0


def main() -> int:
    client = httpx.Client(base_url=BASE, timeout=120.0)

    # 0) 服务在线
    health = client.get("/health").json()
    check("服务在线", health.get("ok") is True, health)

    # 1) 真实模型清单：免费条目与免密钥通道
    reg = client.post("/api/v1/auth/register", json={
        "email": EMAIL, "password": PASSWORD, "display_name": "免费验收"})
    assert reg.status_code == 201, reg.text
    data = reg.json()
    w = {"X-CSRF-Token": data["csrf_token"]}
    check("注册验收账号", True, {"user_id": data["user"]["id"]})

    models = client.get("/api/v1/models").json()
    by_slug = {m["slug"]: m for m in models["models"]}
    free_slugs = [s for s, m in by_slug.items() if m["free_tier"]]
    check("模型清单含免费条目", len(free_slugs) >= 8, {"free": free_slugs, "total": models["total_count"]})
    check("免密钥通道已就绪", by_slug[MODEL]["configured"] is True and by_slug[MODEL]["requires_key"] is False,
          by_slug[MODEL])

    # 直接打厂商公开免费接口，留存"真实满载/限流"的原始响应（不经平台改写）
    raw_limit = None
    try:
        rapid = []
        for i in range(4):
            r = httpx.post("https://text.pollinations.ai/openai", timeout=60.0,
                           json={"model": "openai-fast",
                                 "messages": [{"role": "user", "content": f"raw probe {time.time()}-{i}"}]})
            rapid.append({"status": r.status_code,
                          "retry_after": r.headers.get("retry-after"),
                          "body": r.text[:200]})
            if r.status_code != 200:
                break
        raw_limit = rapid[-1]
        report["raw_upstream_probe"] = rapid
    except Exception as exc:  # noqa: BLE001
        report["raw_upstream_probe"] = {"error": str(exc)}
    check("原始上游限流响应已取证（402/429/503 之一）",
          raw_limit is not None and raw_limit["status"] in (402, 429, 503),
          raw_limit or {},
          skipped=raw_limit is not None and raw_limit["status"] == 200)

    conv = client.post("/api/v1/conversations", json={"title": "免费模型真实验收"}, headers=w).json()
    cid = conv["id"]

    # 2) 第一次真实调用：auto 路由 → 免费通道，真实内容 + 逐块 SSE
    status, events, first = sse(client, w, {"conversation_id": cid, "content": "用两句话介绍你自己，并说明你现在是什么模型。"})
    meta = next((e for e in events if e["type"] == "meta"), {})
    deltas = [e for e in events if e["type"] == "delta"]
    text1 = "".join(e["text"] for e in deltas)
    usage = next((e for e in events if e["type"] == "usage"), {})
    errors = [e for e in events if e["type"] in ("error", "warning")]
    check("第一轮：HTTP 200 且走免费通道", status == 200 and meta.get("paid") is False and meta.get("model") == MODEL,
          {"status": status, "meta": meta})
    check("第一轮：真实内容非空", len(text1) >= 10, {"chars": len(text1), "text": text1[:200]})
    check("第一轮：SSE 逐块到达（块数>1）", len(deltas) > 1, {"chunks": len(deltas), "first_chunk_sec": round(first, 3)})
    check("第一轮：厂商返回真实 token 用量", (usage.get("prompt_tokens") or 0) > 0,
          {"prompt_tokens": usage.get("prompt_tokens"), "completion_tokens": usage.get("completion_tokens"),
           "source": usage.get("source")})
    check("第一轮：无错误事件", not errors, errors[:2])
    turn1 = {"text": text1, "usage": usage, "chunks": len(deltas)}

    # 3) 立刻发第二次：公开免费通道同一 IP 需间隔 45 秒 → 必须由平台明确报"额度/限流"
    status2, events2, _ = sse(client, w, {"conversation_id": cid, "content": "紧接着的第二个请求（用于验证限流提示）。"})
    err2 = next((e for e in events2 if e["type"] == "error"), {})
    msg2 = err2.get("message") or ""
    quota_word = any(k in msg2 for k in ("免费额度", "限流", "满载"))
    check("第二轮：限流/满载被平台明确讲清（未产生付费调用）",
          status2 == 200 and quota_word,
          {"status": status2, "error_message": msg2,
           "note": "本轮未触发限流时记 SKIP，不回填成通过"},
          skipped=(status2 == 200 and not msg2))
    limit_evidence = {"status": status2, "message": msg2}

    # 4) 等过一个官方 45 秒窗口后做多轮：同一对话带上下文
    print("等待 50 秒（官方免费通道同 IP 间隔 45 秒）…")
    time.sleep(50)
    status3, events3, first3 = sse(client, w, {"conversation_id": cid, "content": "我上一条问了你什么？只回答那一句问题的主题。"})
    text3 = "".join(e["text"] for e in events3 if e["type"] == "delta")
    usage3 = next((e for e in events3 if e["type"] == "usage"), {})
    errors3 = [e for e in events3 if e["type"] in ("error", "warning")]
    check("第三轮：多轮对话成功", status3 == 200 and len(text3) >= 5 and not errors3,
          {"chars": len(text3), "text": text3[:200], "errors": errors3[:1]})
    check("第三轮：真实 token 用量", (usage3.get("completion_tokens") or 0) > 0,
          {"prompt_tokens": usage3.get("prompt_tokens"), "completion_tokens": usage3.get("completion_tokens")})

    # 5) 落库核对：消息条数与内容、用量记录（直接查业务库）
    env = {}
    for line in (ROOT / "backend" / ".env").read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.strip().startswith("#"):
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    psql = "/usr/lib/postgresql/14/bin/psql"
    sql = (
        "SELECT (SELECT count(*) FROM messages WHERE conversation_id = {cid}) AS msgs, "
        "(SELECT count(*) FROM model_usage WHERE conversation_id = {cid}) AS usages, "
        "(SELECT coalesce(sum(prompt_tokens),0) FROM model_usage WHERE conversation_id = {cid}) AS pt, "
        "(SELECT coalesce(sum(completion_tokens),0) FROM model_usage WHERE conversation_id = {cid}) AS ct, "
        "(SELECT model_slug FROM messages WHERE conversation_id = {cid} AND role='assistant' ORDER BY id DESC LIMIT 1) AS last_model"
    ).format(cid=cid)
    dsn = env["DATABASE_URL"].replace("postgresql+psycopg", "postgresql").replace("postgresql+psycopg2", "postgresql")
    out = subprocess.run([psql, dsn, "-tAF", "|", "-c", sql],
                         capture_output=True, text=True)
    row = out.stdout.strip().split("|")
    db = {"msgs": int(row[0]), "usages": int(row[1]), "prompt_tokens": int(row[2]),
          "completion_tokens": int(row[3]), "last_model": row[4] if len(row) > 4 else None,
          "stderr": out.stderr.strip()[:200]}
    check("落库：多轮消息已保存（≥4 条）", db["msgs"] >= 4, db)
    check("落库：用量记录含真实 token", db["usages"] >= 2 and db["prompt_tokens"] > 0, db)
    check("落库：助手消息标注真实模型", db["last_model"] == MODEL, {"last_model": db["last_model"]})

    # 6) 费用确认：整个过程没有任何付费模型被调用
    usage_summary = client.get("/api/v1/usage/summary").json()
    slugs = [r["model_slug"] for r in usage_summary["by_model"]]
    check("费用：调用记录里没有付费模型", all(s in (MODEL,) for s in slugs), {"called": slugs})

    report.update({
        "account": EMAIL,
        "conversation_id": cid,
        "turn1": turn1,
        "limit_evidence": limit_evidence,
        "turn3": {"text": text3, "usage": usage3},
        "db": db,
        "called_models": slugs,
        "passed": sum(1 for c in report["checks"] if c["ok"] and not c["skipped"]),
        "failed": sum(1 for c in report["checks"] if not c["ok"] and not c["skipped"]),
        "skipped": sum(1 for c in report["checks"] if c["skipped"]),
    })
    EVIDENCE.mkdir(exist_ok=True)
    path = EVIDENCE / f"free-models-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n证据文件：{path}")
    print(f"结论：{report['passed']} 通过 / {report['failed']} 失败 / {report['skipped']} 跳过（未触发）")
    return 0 if report["failed"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
