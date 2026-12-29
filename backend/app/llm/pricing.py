"""费用预估：只有配置了价目表才给金额；绝不凭猜测编一个价格。

价目表文件（默认 backend/pricing.json，可用 MODEL_PRICING_FILE 指定）：
{
  "openai/gpt-4o": {"input_usd_per_1m": 2.5, "output_usd_per_1m": 10.0,
                    "source": "厂商官网 2026-xx-xx", "note": "参考价，可能变动"}
}
"""

import json
import os
from pathlib import Path

from app.llm.registry import ModelSpec

_DEFAULT_PATH = Path(__file__).resolve().parent.parent.parent / "pricing.json"


def load_pricing() -> dict[str, dict]:
    path = Path(os.environ.get("MODEL_PRICING_FILE", _DEFAULT_PATH))
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def price_for(slug: str) -> dict | None:
    return load_pricing().get(slug)


def estimate_tokens(text: str) -> int:
    """粗估 token 数（中英混合按约 1.8 字符/token），仅用于费用预估，结果会标注"粗估"。"""
    return max(1, int(len(text) / 1.8) + 1)


def estimate_cost(spec: ModelSpec, prompt_chars: int, max_output_tokens: int = 1024) -> dict:
    """返回 {available, input_tokens, output_tokens, usd, note}。

    没有配置价目表时 available=False，绝不返回一个编造的金额。
    """
    prompt_tokens = max(1, int(prompt_chars / 1.8) + 1)
    price = price_for(spec.slug)
    if not price:
        return {
            "available": False,
            "input_tokens": prompt_tokens,
            "output_tokens": max_output_tokens,
            "usd": None,
            "note": "未配置该模型的价目表，无法预估金额（不会编造价格）。",
            "source": None,
        }
    usd = (
        prompt_tokens / 1_000_000 * float(price.get("input_usd_per_1m", 0))
        + max_output_tokens / 1_000_000 * float(price.get("output_usd_per_1m", 0))
    )
    return {
        "available": True,
        "input_tokens": prompt_tokens,
        "output_tokens": max_output_tokens,
        "usd": round(usd, 6),
        "note": "按字符数粗估 token，再乘以配置的官方参考价；实际费用以厂商账单为准。",
        "source": price.get("source"),
    }
