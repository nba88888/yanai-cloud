"""verifier v0：机械字面校验（§3.1 / §3.2）。

能做的事只有四件：标记是否存在、引文是否是真实切片（子串或相似度）、断言里的
数字/日期是否出现在其引文里、来源时效与引文冲突。
**不能**证明"引文语义上支持该断言"，因此 `literal_match` 只表示字面一致。

模型自己写出的引文（claimed_quotes）只用于比对，永不落库、永不展示。
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from app.truthfulness.contract import (
    extract_markers,
    split_sentences,
    strip_markers,
)
from app.truthfulness.policy import DOWNGRADE_CHAIN

QUOTE_MIN_SIM = 0.85
MAX_CLAIM_CHARS = 500

INFERENCE_WORDS = ("因此", "可见", "说明", "由此可见", "据此", "所以", "推断", "综上")
FORECAST_WORDS = ("预计", "预测", "估计", "可能", "或许", "如果", "区间", "大概", "有望")

NUMBER_RE = re.compile(r"(?<![\w.])(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*(万元|亿元|%|％|万|亿|元|度|岁|人|次|天|小时|分钟)?")
DATE_RE = re.compile(r"(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})日?")
CN_DIGITS = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
CN_UNITS = {"十": 10, "百": 100, "千": 1000}
CN_SECTIONS = {"万": 10_000, "亿": 100_000_000}
CN_NUM_RE = re.compile(r"[零〇一二两三四五六七八九十百千万亿]{2,}")
UNIT_ALIAS = {"％": "%", "%": "%", "万元": "万元", "亿元": "亿元", "万": "万", "亿": "亿", "元": "元"}


@dataclass(frozen=True)
class ClaimDecision:
    text: str
    claim_type: str
    verifier_status: str  # ok | downgraded | rejected
    verifier_note: str | None
    markers: tuple[str, ...]

    @property
    def rejected(self) -> bool:
        return self.verifier_status == "rejected"


@dataclass
class VerifyOutcome:
    text: str
    claims: list[ClaimDecision] = field(default_factory=list)

    @property
    def rejected_claims(self) -> int:
        return sum(1 for claim in self.claims if claim.rejected)


def _normalize(text: str) -> str:
    """NFKC + 去空白 + 全角标点归一，用于字面比对。"""
    normalized = unicodedata.normalize("NFKC", text or "")
    normalized = normalized.replace("“", '"').replace("”", '"').replace("‘", "'").replace("’", "'")
    return re.sub(r"\s+", "", normalized)


def _chinese_to_int(token: str) -> int | None:
    """支持"一百二十""三千五百""十二"等常见写法；无法解释返回 None。"""
    total, section, number = 0, 0, 0
    for char in token:
        if char in CN_DIGITS:
            number = CN_DIGITS[char]
        elif char in CN_UNITS:
            number = (number or 1) * CN_UNITS[char]
            section += number
            number = 0
        elif char in CN_SECTIONS:
            section = (section + number) * CN_SECTIONS[char]
            total += section
            section, number = 0, 0
        else:
            return None
    return total + section + number


def number_tokens(text: str) -> set[tuple[str, str]]:
    """抽取 (数值, 单位) 集合：去千分位、中文数字转阿拉伯、全角百分号归一。"""
    normalized = unicodedata.normalize("NFKC", text or "").replace(",", "").replace("，", "")
    tokens: set[tuple[str, str]] = set()
    for match in NUMBER_RE.finditer(normalized):
        value, unit = match.group(1).replace(",", ""), match.group(2) or ""
        try:
            value = str(float(value)).rstrip("0").rstrip(".") if "." in value else str(int(float(value)))
        except ValueError:  # pragma: no cover - 正则已保证可解析
            continue
        tokens.add((value, UNIT_ALIAS.get(unit, unit)))
    for match in CN_NUM_RE.finditer(normalized):
        parsed = _chinese_to_int(match.group(0))
        if parsed is None:
            continue
        tokens.add((str(parsed), ""))
        if "万" in match.group(0):
            tokens.add((str(parsed), "万"))
    return tokens


def date_tokens(text: str) -> set[str]:
    normalized = unicodedata.normalize("NFKC", text or "")
    dates: set[str] = set()
    for match in DATE_RE.finditer(normalized):
        year, month, day = (int(part) for part in match.groups())
        dates.add(f"{year:04d}-{month:02d}-{day:02d}")
    return dates


def _quote_is_real(claimed: str, real_quote: str, sim_threshold: float) -> bool:
    claimed_norm, real_norm = _normalize(claimed), _normalize(real_quote)
    if not claimed_norm or not real_norm:
        return False
    if claimed_norm in real_norm:
        return True
    return SequenceMatcher(None, claimed_norm, real_norm).ratio() >= sim_threshold


def _classify_without_markers(cleaned: str, base_label: str) -> str:
    if any(word in cleaned for word in FORECAST_WORDS):
        return "forecast"
    if any(word in cleaned for word in INFERENCE_WORDS):
        return "inference"
    if base_label in {"general", "creative"}:
        return "model_knowledge"
    return "unverified"


def _downgrade_note(claim_type: str) -> str:
    return DOWNGRADE_CHAIN.get(claim_type, claim_type)


def verify_answer(
    *,
    answer_text: str,
    evidence_quotes: dict[str, str],
    claimed_quotes: dict[str, str] | None = None,
    base_label: str = "general",
    sim_threshold: float = QUOTE_MIN_SIM,
    stale_markers: frozenset[str] | set[str] | None = None,
) -> VerifyOutcome:
    """逐句产出 claim 判定。`evidence_quotes` 必须是本次真实注入的 E1..En 原文。"""
    claimed = claimed_quotes or {}
    stale = set(stale_markers or ())
    outcome = VerifyOutcome(text=answer_text or "")

    for sentence in split_sentences(answer_text):
        markers = extract_markers(sentence)
        valid_markers = tuple(marker for marker in markers if marker in evidence_quotes)
        cleaned = strip_markers(sentence)[:MAX_CLAIM_CHARS]
        if not cleaned:
            continue

        if not valid_markers:
            if markers:  # 引用了不存在的编号：删标记并降级
                outcome.claims.append(
                    ClaimDecision(cleaned, "unverified", "rejected", "cite_not_found", ())
                )
            else:
                claim_type = _classify_without_markers(cleaned, base_label)
                status = "ok" if claim_type == "model_knowledge" else "downgraded"
                outcome.claims.append(ClaimDecision(cleaned, claim_type, status, None, ()))
            continue

        claim_type, status, note = "sourced", "ok", None

        # 1) 模型自带引文必须能在真实切片里找到（子串或相似度 ≥ 阈值）
        for marker in valid_markers:
            if marker in claimed and not _quote_is_real(claimed[marker], evidence_quotes[marker], sim_threshold):
                claim_type, status, note = "unverified", "rejected", "quote_mismatch"
                break

        # 2) 数字/日期必须在引文里（数字集合包含关系）
        if note is None:
            cited_text = " ".join(evidence_quotes[marker] for marker in valid_markers)
            missing_numbers = number_tokens(cleaned) - number_tokens(cited_text)
            missing_dates = date_tokens(cleaned) - date_tokens(cited_text)
            if missing_numbers or missing_dates:
                claim_type, status, note = "unverified", "rejected", "number_mismatch"

        # 3) 多来源冲突：同一断言引用多条数字互斥的切片，必须显式标注而不是静默择一
        if note is None and len(valid_markers) >= 2:
            cited_numbers = [number_tokens(evidence_quotes[marker]) for marker in valid_markers]
            if any(numbers != cited_numbers[0] for numbers in cited_numbers[1:]):
                claim_type, status, note = "sourced", "downgraded", "contradiction"

        # 4) 来源过期
        if note is None and any(marker in stale for marker in valid_markers):
            claim_type, status, note = "sourced", "downgraded", "stale_source"

        # 5) 全部通过 → 只升到 sourced → literal_match（语义是否支持仍未判定）
        if note is None:
            claim_type, status = "literal_match", "ok"

        outcome.claims.append(ClaimDecision(cleaned, claim_type, status, note, valid_markers))

    return outcome


def verify_with_fallback(**kwargs) -> VerifyOutcome:
    """verifier 自身抛错时：整答降为 unverified（§9 降级矩阵），不得让请求 500。"""
    answer_text = kwargs.get("answer_text", "")
    try:
        return verify_answer(**kwargs)
    except Exception:  # noqa: BLE001 - 校验器故障不能拖垮回答
        claims = [
            ClaimDecision(sentence[:MAX_CLAIM_CHARS], "unverified", "downgraded", None, ())
            for sentence in split_sentences(answer_text)
        ]
        return VerifyOutcome(text=answer_text or "", claims=claims)
