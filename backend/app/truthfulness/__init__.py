"""真实性机制（truthfulness）——T1 骨架。

模块划分（设计稿 §14）：
    policy     —— 常量与判定口径（断言类型、verdict、来源状态）
    sources    —— 来源登记、URL 归一化、过期计算（单一函数）
    retrieval  —— 检索结果纯数据包装（T2 接入聊天主链路）
    contract   —— `[E#]` 契约解析与降级链
    verifier   —— 机械字面校验 v0
    store      —— 证据/断言的落库与读取

硬口径：`literal_match` 只表示"引文真实且字面一致"，**不等于事实为真**；
仓库内不得再用 `verified` 作为 claim_type 取值。
"""

from app.truthfulness.contract import (
    CLAIM_TYPES,
    DOWNGRADE_CHAIN,
    extract_markers,
    split_sentences,
)
from app.truthfulness.policy import (
    SOURCE_STATUSES,
    SOURCE_STATUS_LABELS,
    VERDICTS,
    is_claim_type,
    is_verdict,
)
from app.truthfulness.sources import Expiry, owner_key_for, resolve_expiry, url_sha256

__all__ = [
    "CLAIM_TYPES",
    "DOWNGRADE_CHAIN",
    "SOURCE_STATUSES",
    "SOURCE_STATUS_LABELS",
    "VERDICTS",
    "Expiry",
    "extract_markers",
    "is_claim_type",
    "is_verdict",
    "owner_key_for",
    "resolve_expiry",
    "split_sentences",
    "url_sha256",
]
