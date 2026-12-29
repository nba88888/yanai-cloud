"""模型注册表：只描述真实厂商与真实模型，不把一个模型包装成多个。

免费策略（第九阶段）：
- free_tier=True 表示该模型在厂商官方文档里确有免费额度，且**不会**被路由到付费模型。
- free_tier=False 的模型一律按付费处理，调用前必须用户确认（confirm_paid）。
- 免费优先路由只从 free_tier=True 的条目里挑，绝不"因为免费模型挂了就自动切付费"。
- requires_key=False 的厂商不需要任何密钥（官方公开的匿名免费接口），
  这类条目的 configured 状态为真，但它同样受官方限流，限流时如实报错。

每个免费条目的额度依据写在 note 里，出处见 docs/FREE-MODEL-CATALOG.md。
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class ModelSpec:
    slug: str            # 内部唯一标识，provider/model
    label: str           # 展示名
    provider: str
    provider_label: str
    upstream_model: str  # 调用厂商时真正传的 model 字符串
    adapter: str         # openai_compat / anthropic
    free_tier: bool      # 是否有官方免费额度（不承诺永久免费）
    note: str = ""


PROVIDERS: dict[str, dict] = {
    "openai": {
        "label": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "key_env": "OPENAI_API_KEY",
        "adapter": "openai_compat",
        "requires_key": True,
        "docs": "https://platform.openai.com/docs",
    },
    "anthropic": {
        "label": "Anthropic",
        "base_url": "https://api.anthropic.com",
        "key_env": "ANTHROPIC_API_KEY",
        "adapter": "anthropic",
        "requires_key": True,
        "docs": "https://docs.anthropic.com",
    },
    "google": {
        "label": "Google Gemini",
        # Gemini 官方提供 OpenAI 兼容端点
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "key_env": "GEMINI_API_KEY",
        "adapter": "openai_compat",
        "requires_key": True,
        "docs": "https://ai.google.dev/gemini-api/docs",
    },
    "deepseek": {
        "label": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "key_env": "DEEPSEEK_API_KEY",
        "adapter": "openai_compat",
        "requires_key": True,
        "docs": "https://api-docs.deepseek.com",
    },
    "moonshot": {
        "label": "Kimi（Moonshot）",
        "base_url": "https://api.moonshot.cn/v1",
        "key_env": "MOONSHOT_API_KEY",
        "adapter": "openai_compat",
        "requires_key": True,
        "docs": "https://platform.moonshot.cn/docs",
    },
    "openrouter": {
        "label": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "key_env": "OPENROUTER_API_KEY",
        "adapter": "openai_compat",
        "requires_key": True,
        "docs": "https://openrouter.ai/docs",
    },
    "groq": {
        "label": "Groq",
        "base_url": "https://api.groq.com/openai/v1",
        "key_env": "GROQ_API_KEY",
        "adapter": "openai_compat",
        "requires_key": True,
        "docs": "https://console.groq.com/docs",
    },
    "pollinations": {
        "label": "Pollinations（免密钥）",
        # 官方 Classic 文本接口的 OpenAI 兼容端点：免费、无需注册、按 IP 限流
        "base_url": "https://text.pollinations.ai/openai",
        "key_env": "",
        "adapter": "openai_compat",
        "requires_key": False,
        "docs": "https://github.com/pollinations/pollinations/blob/master/APIDOCS.md",
    },
}

MODELS: list[ModelSpec] = [
    # —— 付费模型（free_tier=False，必须确认费用）——
    ModelSpec("openai/gpt-4o-mini", "GPT-4o mini", "openai", "OpenAI", "gpt-4o-mini", "openai_compat", False),
    ModelSpec("openai/gpt-4o", "GPT-4o", "openai", "OpenAI", "gpt-4o", "openai_compat", False),
    ModelSpec("anthropic/claude-3-5-haiku", "Claude 3.5 Haiku", "anthropic", "Anthropic", "claude-3-5-haiku-latest", "anthropic", False),
    ModelSpec("deepseek/deepseek-chat", "DeepSeek Chat", "deepseek", "DeepSeek", "deepseek-chat", "openai_compat", False),
    ModelSpec("moonshot/moonshot-v1-8k", "Kimi moonshot-v1-8k", "moonshot", "Kimi", "moonshot-v1-8k", "openai_compat", False),
    ModelSpec(
        "openrouter/auto", "OpenRouter 自动选择", "openrouter", "OpenRouter", "openrouter/auto",
        "openai_compat", False,
        "付费风险：openrouter/auto 的路由由 OpenRouter 决定、可能落到付费模型，故按付费处理，调用前须确认",
    ),
    ModelSpec(
        "groq/llama-3-3-70b", "Llama 3.3 70B（Groq）", "groq", "Groq", "llama-3.3-70b-versatile",
        "openai_compat", False,
        "2026-12-29 核查：Groq 模型页把 llama-3.3-70b-versatile 标为 Enterprise/Contact Sales，不在免费计划内，按付费处理",
    ),

    # —— OpenRouter 免费变体（ID 以 :free 结尾，2026-12-29 官方 /models 接口 pricing 为 0）——
    ModelSpec(
        "openrouter/free", "OpenRouter 免费路由", "openrouter", "OpenRouter", "openrouter/free",
        "openai_compat", True,
        "只路由到 :free 模型；官方限流 20 次/分，日上限 50 次（未充值满 10 信用点）",
    ),
    ModelSpec(
        "openrouter/glm-5.3-free", "GLM 5.3（免费）", "openrouter", "OpenRouter", "z-ai/glm-5.3:free",
        "openai_compat", True,
        "上下文 1,048,576；免费变体 20 次/分、50 次/日（未充值）",
    ),
    ModelSpec(
        "openrouter/nemotron-lightning-free", "Nemotron 3.5 Lightning（免费）", "openrouter", "OpenRouter",
        "nvidia/nemotron-3.5-lightning:free", "openai_compat", True,
        "上下文 1,000,000；免费变体 20 次/分、50 次/日（未充值）",
    ),
    ModelSpec(
        "openrouter/gemma-4-31b-free", "Gemma 4 31B（免费）", "openrouter", "OpenRouter",
        "google/gemma-4-31b-it:free", "openai_compat", True,
        "上下文 262,144；免费变体 20 次/分、50 次/日（未充值）",
    ),

    # —— Groq 免费计划模型（Free 计划 10 RPM / 100 RPD / 8K TPM / 200K TPD）——
    ModelSpec(
        "groq/gpt-oss-120b", "GPT-OSS 120B（Groq 免费）", "groq", "Groq", "openai/gpt-oss-120b",
        "openai_compat", True,
        "Groq Free 计划：10 RPM / 100 RPD / 8K TPM / 200K TPD",
    ),
    ModelSpec(
        "groq/gpt-oss-20b", "GPT-OSS 20B（Groq 免费）", "groq", "Groq", "openai/gpt-oss-20b",
        "openai_compat", True,
        "Groq Free 计划：10 RPM / 100 RPD / 8K TPM / 200K TPD",
    ),

    # —— Google Gemini 免费额度 ——
    ModelSpec(
        "google/gemini-2.0-flash", "Gemini 2.0 Flash", "google", "Google Gemini", "gemini-2.0-flash",
        "openai_compat", True, "官方有免费额度，额度随账号变化",
    ),

    # —— 免密钥免费通道（无需注册、无需 Key，按 IP 限流）——
    ModelSpec(
        "pollinations/openai-fast", "Nemotron 3.5 Lightning（免密钥）", "pollinations", "Pollinations（免密钥）",
        "openai-fast", "openai_compat", True,
        "官方 Classic API：免费、无需注册；同一 IP 同时只允许 1 个请求、间隔 ≥45 秒、每天 ≤100 次（UTC 0 点重置），超限返回 402/429 + Retry-After",
    ),
]

BY_SLUG = {m.slug: m for m in MODELS}

# 免费优先路由顺序：OpenRouter 免费变体 → Groq 免费计划 → Gemini → 免密钥通道
FREE_ROUTE_PRIORITY: list[str] = [
    "openrouter/free",
    "openrouter/nemotron-lightning-free",
    "openrouter/glm-5.3-free",
    "openrouter/gemma-4-31b-free",
    "groq/gpt-oss-120b",
    "groq/gpt-oss-20b",
    "google/gemini-2.0-flash",
    "pollinations/openai-fast",
]


def models_for(provider: str) -> list[ModelSpec]:
    return [m for m in MODELS if m.provider == provider]


def free_models() -> list[ModelSpec]:
    """只有官方确有免费额度、且不会被路由到付费模型的条目。"""
    return [BY_SLUG[slug] for slug in FREE_ROUTE_PRIORITY]


def requires_key(provider: str) -> bool:
    return bool(PROVIDERS[provider].get("requires_key", True))
