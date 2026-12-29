"""第八阶段（免费优先）：零价模型接入、免费优先路由、限流不切付费、用量如实记账。

真实 HTTP/SSE 打到本地 stub；这里验证的是"路由与安全边界"，真实厂商调用在
验收脚本 tools/free-model-live-check.py 里用真 Key 跑（不在 CI 里跑，避免消耗额度）。
"""

import json
import os

import pytest
from sqlalchemy import select

# 必须在 app 导入前设置：只配置 OpenRouter（免费变体）与 Groq（免费额度）两家
os.environ["OPENROUTER_API_KEY"] = "stub-key-openrouter"
os.environ["OPENROUTER_BASE_URL"] = "http://127.0.0.1:8899/v1"
os.environ["GROQ_API_KEY"] = "stub-key-groq"
os.environ["GROQ_BASE_URL"] = "http://127.0.0.1:8899/v1"
# 故意配一个付费厂商的 Key：用来证明"即使付费 Key 存在，自动路由也不会选它"
os.environ["OPENAI_API_KEY"] = "stub-key-openai"
os.environ["OPENAI_BASE_URL"] = "http://127.0.0.1:8899/v1"
for absent in ("DEEPSEEK_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "MOONSHOT_API_KEY"):
    os.environ.pop(absent, None)

from app.llm.registry import BY_SLUG, FREE_FIRST, MODELS, is_free_class  # noqa: E402
from app.llm.service import backup_for, pick_model  # noqa: E402
from app.models import ModelUsage  # noqa: E402
from tests.stub_provider import start  # noqa: E402


@pytest.fixture(scope="module", autouse=True)
def stub_server():
    server = start(8899)
    yield
    server.shutdown()


def _stream(client, headers, payload) -> list[dict]:
    events: list[dict] = []
    with client.stream("POST", "/api/v1/chat/stream", json=payload, headers=headers) as res:
        assert res.status_code == 200, res.read()
        for line in res.iter_lines():
            if line.startswith("data: "):
                events.append(json.loads(line[6:]))
    return events


def _conv(user, title="免费模型"):
    return user["client"].post("/api/v1/conversations", json={"title": title}, headers=user["w"]).json()["id"]


def test_free_models_are_marked_with_real_limits(user_factory):
    user = user_factory()
    body = user["client"].get("/api/v1/models").json()
    by_slug = {m["slug"]: m for m in body["models"]}
    # 零价免费模型必须存在、被标记零价，并带官方限流说明
    for slug in ("openrouter/free", "openrouter/glm-5.3-free", "openrouter/nemotron-3.5-lightning-free"):
        assert by_slug[slug]["zero_cost"] is True
        assert by_slug[slug]["free_tier"] is True
        assert "20 次/分钟" in by_slug[slug]["free_limits"]
    # Groq 免费额度模型：不是零价，但有官方免费额度，限流说明照抄官方
    assert by_slug["groq/gpt-oss-120b"]["free_tier"] is True
    assert "100 次/天" in by_slug["groq/gpt-oss-120b"]["free_limits"]
    # 可能计费的自动路由不能标成免费
    assert by_slug["openrouter/auto"]["zero_cost"] is False
    assert by_slug["openrouter/auto"]["free_tier"] is False
    # 付费模型一个都不能标成免费
    for slug in ("openai/gpt-4o", "deepseek/deepseek-chat", "moonshot/moonshot-v1-8k"):
        assert by_slug[slug]["zero_cost"] is False
        assert by_slug[slug]["free_tier"] is False
    # 厂商级免费口径也如实下发
    providers = {p["id"]: p for p in body["providers"]}
    assert "50 次/天" in providers["openrouter"]["free_limits"]
    assert providers["openrouter"]["configured"] is True


def test_model_registry_invariants():
    # 免费清单只能出现免费类模型，付费模型绝不进自动路由
    for slug in FREE_FIRST:
        spec = BY_SLUG[slug]
        assert is_free_class(spec), f"{slug} 不是免费类却进了 free-first 清单"
    paid = [m.slug for m in MODELS if not is_free_class(m)]
    assert paid, "应至少保留若干付费模型用于显式选择"
    assert not (set(paid) & set(FREE_FIRST))


def test_auto_route_prefers_free_even_when_paid_key_exists():
    route = pick_model("auto")
    assert route.spec.slug in FREE_FIRST
    assert is_free_class(route.spec)


def test_backup_never_crosses_to_paid():
    free_spec = BY_SLUG["openrouter/glm-5.3-free"]
    backup = backup_for(free_spec)
    if backup is not None:  # 只有配了另一家免费厂商才会给备用
        assert is_free_class(backup)
        assert backup.provider != free_spec.provider
    # 付费模型不给自动备用，避免产生未确认费用
    assert backup_for(BY_SLUG["openai/gpt-4o"]) is None


def test_free_chat_streams_and_saves_with_real_usage(user_factory):
    user = user_factory()
    cid = _conv(user)
    events = _stream(user["client"], user["w"],
                     {"conversation_id": cid, "content": "说一句问候", "model_slug": "openrouter/glm-5.3-free"})
    kinds = [e["type"] for e in events]
    assert kinds[0] == "meta" and "done" in kinds
    meta = events[0]
    assert meta["zero_cost"] is True and meta["paid"] is False
    text = "".join(e.get("text", "") for e in events if e["type"] == "delta")
    assert text.strip(), "必须真的收到流式内容"
    usage = next(e for e in events if e["type"] == "usage")
    assert usage["source"] == "provider"
    assert usage["prompt_tokens"] == 37 and usage["completion_tokens"] == 12

    # 落库：用户消息 + 助手消息 + 用量行
    detail = user["client"].get(f"/api/v1/conversations/{cid}", headers=user["w"]).json()
    rows = detail["messages"]
    roles = [m["role"] for m in rows]
    assert roles.count("user") == 1 and roles.count("assistant") == 1
    assert rows[-1]["content"] == text


def test_multi_turn_real_stream_keeps_context(user_factory):
    user = user_factory()
    cid = _conv(user, "多轮")
    for i in range(3):
        events = _stream(user["client"], user["w"],
                         {"conversation_id": cid, "content": f"第{i + 1}轮", "model_slug": "openrouter/free"})
        assert any(e["type"] == "delta" for e in events)
    detail = user["client"].get(f"/api/v1/conversations/{cid}", headers=user["w"]).json()
    rows = detail["messages"]
    assert len(rows) == 6  # 3 轮 × (用户 + 助手)


def test_quota_exhausted_reports_explicitly_without_paid_fallback(user_factory):
    user = user_factory()
    cid = _conv(user)
    events = _stream(user["client"], user["w"],
                     {"conversation_id": cid, "content": "[QUOTA] 触发限流", "model_slug": "openrouter/glm-5.3-free"})
    errors = [e for e in events if e["type"] == "error"]
    assert errors, events
    msg = errors[0]["message"]
    assert "免费额度" in msg and "不会自动切换到任何收费模型" in msg
    # 允许切到同级另一家免费厂商，但绝不允许切到任何付费模型
    fallbacks = [e for e in events if e["type"] == "meta" and e.get("fallback_from")]
    for fb in fallbacks:
        assert fb["model"] in FREE_FIRST, fb
        assert is_free_class(BY_SLUG[fb["model"]])
    # 失败也要如实记账，且不伪造 token
    usage = next(e for e in events if e["type"] == "usage") if any(e["type"] == "usage" for e in events) else None
    assert usage is None or usage["prompt_tokens"] in (None, 0)


def test_missing_usage_is_marked_not_faked(user_factory):
    user = user_factory()
    cid = _conv(user)
    events = _stream(user["client"], user["w"],
                     {"conversation_id": cid, "content": "[NOUSAGE] 无用量字段", "model_slug": "groq/gpt-oss-20b"})
    usage = next(e for e in events if e["type"] == "usage")
    assert usage["source"] == "missing"
    assert usage["prompt_tokens"] is None and usage["completion_tokens"] is None


def test_paid_models_still_require_confirmation(user_factory):
    user = user_factory()
    cid = _conv(user)
    res = user["client"].post("/api/v1/chat/stream",
                              json={"conversation_id": cid, "content": "你好", "model_slug": "openai/gpt-4o-mini"},
                              headers=user["w"])
    assert res.status_code == 402
    assert res.json()["detail"]["type"] == "payment_required"
