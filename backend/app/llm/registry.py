"""模型注册表：只描述真实厂商与真实模型，不把一个模型包装成多个。"""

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
    zero_cost: bool = False   # 变体本身零价（OpenRouter :free），不产生账单
    free_limits: str = ""     # 官方免费额度/限流的原话摘要，如实照抄


PROVIDERS: dict[str, dict] = {
    "openai": {
        "label": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "key_env": "OPENAI_API_KEY",
        "adapter": "openai_compat",
        "docs": "https://platform.openai.com/docs",
    },
    "anthropic": {
        "label": "Anthropic",
        "base_url": "https://api.anthropic.com",
        "key_env": "ANTHROPIC_API_KEY",
        "adapter": "anthropic",
        "docs": "https://docs.anthropic.com",
    },
    "google": {
        "label": "Google Gemini",
        # Gemini 官方提供 OpenAI 兼容端点
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "key_env": "GEMINI_API_KEY",
        "adapter": "openai_compat",
        "docs": "https://ai.google.dev/gemini-api/docs",
    },
    "deepseek": {
        "label": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "key_env": "DEEPSEEK_API_KEY",
        "adapter": "openai_compat",
        "docs": "https://api-docs.deepseek.com",
    },
    "moonshot": {
        "label": "Kimi（Moonshot）",
        "base_url": "https://api.moonshot.cn/v1",
        "key_env": "MOONSHOT_API_KEY",
        "adapter": "openai_compat",
        "docs": "https://platform.moonshot.cn/docs",
    },
    "openrouter": {
        "label": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "key_env": "OPENROUTER_API_KEY",
        "adapter": "openai_compat",
        "docs": "https://openrouter.ai/docs",
        # 来源：https://openrouter.ai/docs/api/reference/limits（2026-12-29 核对）
        "free_limits": "免费变体（ID 以 :free 结尾）20 次/分钟、50 次/天；曾充值满 $10 后为 1000 次/天。无需绑卡，失败的请求也计入当日次数。",
        "free_docs": "https://openrouter.ai/docs/api/reference/limits",
    },
    "groq": {
        "label": "Groq",
        "base_url": "https://api.groq.com/openai/v1",
        "key_env": "GROQ_API_KEY",
        "adapter": "openai_compat",
        "docs": "https://console.groq.com/docs",
        # 来源：Groq 官方 Rate Limits（2026-12-14 生效口径）
        "free_limits": "免费额度：每个免费模型 10 次/分钟、100 次/天、8000 tokens/分钟、200000 tokens/天，无需绑卡。",
        "free_docs": "https://console.groq.com/docs/rate-limits",
    },
}

OR_FREE_LIMITS = "20 次/分钟、50 次/天（未充值）"
GROQ_FREE_LIMITS = "10 次/分钟、100 次/天、200000 tokens/天"

MODELS: list[ModelSpec] = [
    # ---- 零价免费模型（OpenRouter :free，官方接口实测 pricing.prompt=0 且 completion=0）----
    ModelSpec("openrouter/free", "OpenRouter 免费路由", "openrouter", "OpenRouter",
              "openrouter/free", "openai_compat", True,
              "官方免费模型路由：自动选一个免费模型，绝不路由到收费模型", True, OR_FREE_LIMITS),
    ModelSpec("openrouter/glm-5.3-free", "GLM 5.3（免费）", "openrouter", "OpenRouter",
              "z-ai/glm-5.3:free", "openai_compat", True,
              "厂商免费变体，1M 上下文；可用性随时可能变化", True, OR_FREE_LIMITS),
    ModelSpec("openrouter/nemotron-3.5-lightning-free", "Nemotron 3.5 Lightning（免费）", "openrouter", "OpenRouter",
              "nvidia/nemotron-3.5-lightning:free", "openai_compat", True,
              "厂商免费变体，1M 上下文，速度快", True, OR_FREE_LIMITS),
    ModelSpec("openrouter/gemma-4-31b-free", "Gemma 4 31B（免费·多模态）", "openrouter", "OpenRouter",
              "google/gemma-4-31b-it:free", "openai_compat", True,
              "厂商免费变体，支持文本+图片+视频输入（后续图片/视频阶段使用）", True, OR_FREE_LIMITS),
    # ---- Groq 免费额度（无卡；免费计划内不产生账单）----
    ModelSpec("groq/gpt-oss-120b", "GPT-OSS 120B（Groq 免费额度）", "groq", "Groq",
              "openai/gpt-oss-120b", "openai_compat", True,
              "Groq 免费计划内可用，超限流直接报错，不会产生费用", False, GROQ_FREE_LIMITS),
    ModelSpec("groq/gpt-oss-20b", "GPT-OSS 20B（Groq 免费额度）", "groq", "Groq",
              "openai/gpt-oss-20b", "openai_compat", True,
              "同上，响应更快、额度同规格", False, GROQ_FREE_LIMITS),
    # ---- Gemini：有官方免费额度，但本阶段不作为前置条件 ----
    ModelSpec("google/gemini-2.0-flash", "Gemini 2.0 Flash", "google", "Google Gemini",
              "gemini-2.0-flash", "openai_compat", True,
              "官方有免费额度，额度随账号与地区变化；本阶段不作前置", False, "免费额度以 AI Studio 控制台为准"),
    # ---- 收费模型：默认不自动使用，必须显式选择并确认费用 ----
    ModelSpec("openai/gpt-4o-mini", "GPT-4o mini", "openai", "OpenAI", "gpt-4o-mini", "openai_compat", False,
              "付费模型，必须显式选择并确认费用"),
    ModelSpec("openai/gpt-4o", "GPT-4o", "openai", "OpenAI", "gpt-4o", "openai_compat", False,
              "付费模型，必须显式选择并确认费用"),
    ModelSpec("anthropic/claude-3-5-haiku", "Claude 3.5 Haiku", "anthropic", "Anthropic",
              "claude-3-5-haiku-latest", "anthropic", False, "付费模型，必须显式选择并确认费用"),
    ModelSpec("deepseek/deepseek-chat", "DeepSeek Chat", "deepseek", "DeepSeek", "deepseek-chat", "openai_compat",
              False, "付费模型（需充值），必须显式选择并确认费用"),
    ModelSpec("moonshot/moonshot-v1-8k", "Kimi moonshot-v1-8k", "moonshot", "Kimi", "moonshot-v1-8k",
              "openai_compat", False, "付费模型，必须显式选择并确认费用"),
    ModelSpec("openrouter/auto", "OpenRouter 自动选择（可能计费）", "openrouter", "OpenRouter",
              "openrouter/auto", "openai_compat", False,
              "该路由可能选中付费模型并计费，因此按付费模型处理，必须显式确认"),
]

BY_SLUG = {m.slug: m for m in MODELS}

# 免费优先的自动路由顺序：只用零价/免费额度模型，绝不掺入付费模型
FREE_FIRST = [
    "openrouter/free",
    "openrouter/glm-5.3-free",
    "openrouter/nemotron-3.5-lightning-free",
    "groq/gpt-oss-120b",
    "groq/gpt-oss-20b",
    "google/gemini-2.0-flash",
]


def is_free_class(spec: ModelSpec) -> bool:
    """零价变体，或有官方免费额度的模型。"""
    return bool(spec.zero_cost or spec.free_tier)


def models_for(provider: str) -> list[ModelSpec]:
    return [m for m in MODELS if m.provider == provider]
