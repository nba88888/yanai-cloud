"""`[E#]` 契约解析：标记抽取、句子切分、降级链（§3.2 / §8）。"""

from __future__ import annotations

import re

from app.truthfulness.policy import CLAIM_TYPES, DOWNGRADE_CHAIN

MARKER_RE = re.compile(r"\[E(\d{1,2})\]")
SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？!?\n])")
MAX_SENTENCE_CHARS = 500


def extract_markers(text: str) -> list[str]:
    """按出现顺序返回 `E#` 标记（去重，保持首次出现顺序）。"""
    seen: list[str] = []
    for match in MARKER_RE.finditer(text or ""):
        marker = f"E{match.group(1)}"
        if marker not in seen:
            seen.append(marker)
    return seen


def strip_markers(text: str) -> str:
    return MARKER_RE.sub("", text or "").strip()


def split_sentences(text: str) -> list[str]:
    """按中英文句末标点切句；空段丢弃；单句超长截断到 500 字（DB 列宽约束）。"""
    parts = [seg.strip() for seg in SENTENCE_SPLIT_RE.split(text or "")]
    return [seg[:MAX_SENTENCE_CHARS] for seg in parts if seg]


def downgrade(claim_type: str, steps: int = 1) -> str:
    """只允许 literal_match → sourced → unverified 降级，永不上调。"""
    current = claim_type
    for _ in range(max(0, steps)):
        current = DOWNGRADE_CHAIN.get(current, current)
    return current


def assert_known_claim_type(claim_type: str) -> str:
    if claim_type not in CLAIM_TYPES:
        raise ValueError(f"非法 claim_type：{claim_type}")
    return claim_type
