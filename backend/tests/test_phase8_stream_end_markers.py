"""Phase 8：流式协议的"正常结束标记"必须真实存在。

覆盖两类适配器（全部打本机 stub，绝不真实调用厂商）：
- openai_compat：只有收到 [DONE] 才算正常结束；
- anthropic：只有收到 message_stop 才算正常结束。

每种协议各覆盖三种情形：
1) 正常结束（有结束标记）→ done=True，内容完整；
2) EOF 截断（无内容、无结束标记）→ UpstreamOutcomeUnknown，绝不出 done=True；
3) 部分内容后中断（有内容、无结束标记）→ 已输出的内容保留，但按中断处理，不得伪装成功。

另联动 service：截断后不得重试、不得切换模型；已输出部分内容时抛 PartialStreamError。
"""

import asyncio
import os

import pytest

from app.llm import client as llm_client  # noqa: E402
from app.llm import service as svc  # noqa: E402
from app.llm.client import StreamChunk, UpstreamOutcomeUnknown  # noqa: E402
from app.llm.registry import BY_SLUG  # noqa: E402
from app.llm.service import PartialStreamError  # noqa: E402
from tests.stub_provider import start  # noqa: E402

OPENAI_SLUG = "openrouter/glm-5.3-free"
ANTHROPIC_SLUG = "anthropic/claude-3-5-haiku"

OPENAI_PARTIAL = "前半段没说完"
ANTHROPIC_PARTIAL = "前半段"


@pytest.fixture(scope="module", autouse=True)
def stub_server():
    # 只在模块内临时改环境变量：绝不在 import 期覆盖其它测试文件用的 8899 stub
    mp = pytest.MonkeyPatch()
    mp.setenv("ENVIRONMENT", "development")        # 只允许回环地址覆盖（fail-closed 规则不变）
    mp.setenv("OPENROUTER_API_KEY", "stub-key-openrouter")
    mp.setenv("OPENROUTER_BASE_URL", "http://127.0.0.1:8903/v1")
    mp.setenv("ANTHROPIC_API_KEY", "stub-key-anthropic")
    mp.setenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:8903")
    try:
        server = start(8903)
    except OSError:
        yield
        mp.undo()
        return
    yield
    server.shutdown()
    mp.undo()


@pytest.fixture()
def anthropic_allowed(monkeypatch):
    """Anthropic 模型不在免费白名单里，这里只临时放开白名单闸，专测协议解析。

    不改任何环境变量、不动 registry，也不影响其它测试文件（monkeypatch 自动还原）。
    """
    monkeypatch.setattr(llm_client, "is_free_only", lambda spec: True)


def _collect(spec, content: str) -> list[StreamChunk]:
    chunks: list[StreamChunk] = []

    async def run():
        async for chunk in llm_client.stream_chat(
            spec, [{"role": "user", "content": content}], timeout=10.0
        ):
            chunks.append(chunk)

    asyncio.run(run())
    return chunks


def _collect_until_error(spec, content: str) -> tuple[list[StreamChunk], Exception]:
    chunks: list[StreamChunk] = []
    error: Exception | None = None

    async def run():
        nonlocal error
        try:
            async for chunk in llm_client.stream_chat(
                spec, [{"role": "user", "content": content}], timeout=10.0
            ):
                chunks.append(chunk)
        except Exception as exc:  # noqa: BLE001 - 测试需要拿到原始异常类型
            error = exc

    asyncio.run(run())
    assert error is not None, "缺少结束标记时必须抛异常，不允许静默结束"
    return chunks, error


# ---------------- openai_compat ----------------

def test_openai_normal_stream_requires_done_marker():
    chunks = _collect(BY_SLUG[OPENAI_SLUG], "正常问一句")
    text = "".join(c.delta for c in chunks)
    assert text == "你好，我是stub 模型（真实 SSE 流）"
    assert chunks[-1].done is True, "收到 [DONE] 后才允许 done=True"
    assert chunks[-1].usage.source == "provider"


def test_openai_eof_without_done_is_interrupted():
    chunks, error = _collect_until_error(BY_SLUG[OPENAI_SLUG], "[OPENAI_EOF_EMPTY]")
    assert chunks == [], "没有任何内容"
    assert isinstance(error, UpstreamOutcomeUnknown)
    assert error.outcome == "outcome_unknown"
    assert "[DONE]" in error.detail and "EOF" in error.detail


def test_openai_partial_then_eof_keeps_text_but_not_done():
    chunks, error = _collect_until_error(BY_SLUG[OPENAI_SLUG], "[OPENAI_EOF_PARTIAL]")
    assert "".join(c.delta for c in chunks) == OPENAI_PARTIAL
    assert not any(c.done for c in chunks), "截断流绝不允许出现 done=True"
    assert isinstance(error, UpstreamOutcomeUnknown)


# ---------------- anthropic ----------------

def test_anthropic_normal_stream_requires_message_stop(anthropic_allowed):
    chunks = _collect(BY_SLUG[ANTHROPIC_SLUG], "正常问一句")
    assert "".join(c.delta for c in chunks) == "前半段后半段"
    assert chunks[-1].done is True, "收到 message_stop 后才允许 done=True"
    assert (chunks[-1].usage.prompt_tokens, chunks[-1].usage.completion_tokens) == (23, 8)
    assert chunks[-1].usage.source == "provider"


def test_anthropic_eof_without_message_stop_is_interrupted(anthropic_allowed):
    chunks, error = _collect_until_error(BY_SLUG[ANTHROPIC_SLUG], "[ANTHROPIC_EOF_EMPTY]")
    assert chunks == []
    assert isinstance(error, UpstreamOutcomeUnknown)
    assert "message_stop" in error.detail and "EOF" in error.detail


def test_anthropic_partial_then_eof_keeps_text_but_not_done(anthropic_allowed):
    chunks, error = _collect_until_error(BY_SLUG[ANTHROPIC_SLUG], "[ANTHROPIC_EOF_PARTIAL]")
    assert "".join(c.delta for c in chunks) == ANTHROPIC_PARTIAL
    assert not any(c.done for c in chunks)
    assert isinstance(error, UpstreamOutcomeUnknown)


# ---------------- service：截断后不重试、不切换 ----------------

def test_service_partial_truncation_never_retries_or_switches():
    trace = svc.CallTrace()
    chunks = []

    async def run():
        async for chunk in svc.stream_model_controlled(
            BY_SLUG[OPENAI_SLUG], [{"role": "user", "content": "[OPENAI_EOF_PARTIAL]"}], trace
        ):
            chunks.append(chunk)

    with pytest.raises(PartialStreamError) as info:
        asyncio.run(run())

    assert "".join(c.delta for c in chunks) == OPENAI_PARTIAL
    assert info.value.emitted_chars == len(OPENAI_PARTIAL)
    assert trace.posts == 1, "已输出内容后中断，不得再发第二次 POST"
    assert trace.switched_from is None, "不得切换到其它模型"
    assert trace.records[0].outcome == "outcome_unknown"
    assert trace.records[0].switched is False


def test_service_empty_truncation_is_outcome_unknown_no_retry():
    trace = svc.CallTrace()

    async def run():
        async for _ in svc.stream_model_controlled(
            BY_SLUG[OPENAI_SLUG], [{"role": "user", "content": "[OPENAI_EOF_EMPTY]"}], trace
        ):
            pass

    with pytest.raises(UpstreamOutcomeUnknown) as info:
        asyncio.run(run())

    assert info.value.outcome == "outcome_unknown"
    assert trace.posts == 1, "结果未知不重试"
    assert trace.switched_from is None
    assert trace.records[0].outcome == "outcome_unknown"
