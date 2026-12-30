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
    },
    "groq": {
        "label": "Groq",
        "base_url": "https://api.groq.com/openai/v1",
        "key_env": "GROQ_API_KEY",
        "adapter": "openai_compat",
        "docs": "https://console.groq.com/docs",
    },
}

MODELS: list[ModelSpec] = [
    ModelSpec("openai/gpt-4o-mini", "GPT-4o mini", "openai", "OpenAI", "gpt-4o-mini", "openai_compat", False),
    ModelSpec("openai/gpt-4o", "GPT-4o", "openai", "OpenAI", "gpt-4o", "openai_compat", False),
    ModelSpec("anthropic/claude-3-5-haiku", "Claude 3.5 Haiku", "anthropic", "Anthropic", "claude-3-5-haiku-latest", "anthropic", False),
    ModelSpec("google/gemini-2.0-flash", "Gemini 2.0 Flash", "google", "Google Gemini", "gemini-2.0-flash", "openai_compat", True, "官方有免费额度，额度随账号变化"),
    ModelSpec("deepseek/deepseek-chat", "DeepSeek Chat", "deepseek", "DeepSeek", "deepseek-chat", "openai_compat", False),
    ModelSpec("moonshot/moonshot-v1-8k", "Kimi moonshot-v1-8k", "moonshot", "Kimi", "moonshot-v1-8k", "openai_compat", False),
    ModelSpec("openrouter/auto", "OpenRouter 自动选择", "openrouter", "OpenRouter", "openrouter/auto", "openai_compat", False, "路由由 OpenRouter 决定，可能命中付费模型，因此按付费模型处理，需用户确认"),
    ModelSpec("groq/llama-3-3-70b", "Llama 3.3 70B（Groq）", "groq", "Groq", "llama-3.3-70b-versatile", "openai_compat", True, "Groq 免费额度受限流约束"),
]

BY_SLUG = {m.slug: m for m in MODELS}


def models_for(provider: str) -> list[ModelSpec]:
    return [m for m in MODELS if m.provider == provider]
