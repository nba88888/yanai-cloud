"""判定口径常量：唯一取值集合，避免各处自造字符串。"""

from __future__ import annotations

# 七类断言（§3.2）。注意：没有 `verified`，v2 的旧名已废弃，不得再出现。
CLAIM_TYPES: frozenset[str] = frozenset(
    {
        "literal_match",
        "sourced",
        "model_knowledge",
        "inference",
        "forecast",
        "unverified",
        "unanswerable",
    }
)

# 只允许降级：literal_match → sourced → unverified
DOWNGRADE_CHAIN: dict[str, str] = {
    "literal_match": "sourced",
    "sourced": "unverified",
}

# 回答级判定（落 messages.truth_verdict，§4.5）
VERDICTS: frozenset[str] = frozenset(
    {
        "ok",
        "sourced_unverified",
        "insufficient",
        "unverified",
        "retrieval_failed",
        "retrieval_timeout",
        "no_retrieval_channel",
    }
)

# 来源登记状态（§4.6）：T1 只可能出现 registered
SOURCE_STATUSES: tuple[str, ...] = ("registered", "reachable", "identity_verified")
SOURCE_STATUS_LABELS: dict[str, str] = {
    "registered": "用户登记，未核验",
    "reachable": "链接可访问（不代表内容权威）",
    "identity_verified": "来源身份已核验（当前版本不会出现此标签）",
}
# 未登记来源的文件兜底标签（§4.6 第 4 条）
UNREGISTERED_DOC_LABEL = "你上传的文件，未登记来源"

TRUST_LEVEL_MIN = 1
TRUST_LEVEL_MAX = 5
# trust_level 只是用户自评优先级，禁止渲染为"权威度"
TRUST_LEVEL_MEANING = "用户自评优先级（用于排序），不是权威认证"

SOURCE_KINDS: tuple[str, ...] = ("official", "paper", "news", "database", "doc")
# 时效敏感的 kind：published_at 缺失必须 date_unknown（§5.3）
TIMELINESS_SENSITIVE_KINDS: frozenset[str] = frozenset({"news", "database"})

VERIFIER_STATUSES: frozenset[str] = frozenset({"ok", "downgraded", "rejected"})
VERIFIER_NOTES: tuple[str, ...] = (
    "cite_not_found",
    "quote_mismatch",
    "number_mismatch",
    "stale_source",
    "contradiction",
    "date_unknown",
)


def is_claim_type(value: str) -> bool:
    return value in CLAIM_TYPES


def is_verdict(value: str) -> bool:
    return value in VERDICTS
