"""免费阶段的用量计量与额度保护。

原则（对应用户确定的商业化原则）：
* 初期免费，但每个用户每天的模型 Token、存储、文件数、记忆条数都有上限；
* 额度用完只做"友好拒绝 + 明日自动恢复"，绝不自动购买、升级或产生付费调用；
* 计量按用户维度统计，数据来自真实调用记录（model_usage）与真实存储（knowledge_files/memories）；
* 这里不实现计费，只把"底层权益与计量"打好地基，未来收费直接在此扩展。
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import KnowledgeFile, Memory, ModelUsage

FREE_TIER = {
    # 每天免费 Token 上限（提示+补全合计）
    "daily_tokens": 120_000,
    "daily_calls": 300,
    # 累计存储与文件数
    "storage_bytes": 500 * 1024 * 1024,
    "file_count": 200,
    "memory_items": 2_000,
    "conversations": 500,
}


def _today_start() -> datetime:
    now = datetime.now(timezone.utc)
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


def daily_model_usage(db: Session, user_id: int) -> dict:
    start = _today_start()
    calls, prompt, completion = db.execute(
        select(
            func.count(ModelUsage.id),
            func.coalesce(func.sum(ModelUsage.prompt_tokens), 0),
            func.coalesce(func.sum(ModelUsage.completion_tokens), 0),
        ).where(ModelUsage.user_id == user_id, ModelUsage.created_at >= start)
    ).one()
    return {
        "date": start.date().isoformat(),
        "calls": int(calls or 0),
        "prompt_tokens": int(prompt or 0),
        "completion_tokens": int(completion or 0),
        "tokens": int(prompt or 0) + int(completion or 0),
    }


def storage_usage(db: Session, user_id: int) -> dict:
    files, size = db.execute(
        select(func.count(KnowledgeFile.id), func.coalesce(func.sum(KnowledgeFile.size_bytes), 0)).where(
            KnowledgeFile.user_id == user_id
        )
    ).one()
    memories = db.scalar(select(func.count(Memory.id)).where(Memory.user_id == user_id)) or 0
    return {"files": int(files or 0), "bytes": int(size or 0), "memories": int(memories)}


def usage_snapshot(db: Session, user_id: int) -> dict:
    daily = daily_model_usage(db, user_id)
    store = storage_usage(db, user_id)
    return {
        "tier": "free",
        "billing_enabled": False,  # 当前阶段不收费，也不存在自动扣费
        "daily": {
            **daily,
            "limit_tokens": FREE_TIER["daily_tokens"],
            "limit_calls": FREE_TIER["daily_calls"],
            "remaining_tokens": max(FREE_TIER["daily_tokens"] - daily["tokens"], 0),
            "remaining_calls": max(FREE_TIER["daily_calls"] - daily["calls"], 0),
        },
        "storage": {
            **store,
            "limit_bytes": FREE_TIER["storage_bytes"],
            "limit_files": FREE_TIER["file_count"],
            "limit_memories": FREE_TIER["memory_items"],
            "remaining_bytes": max(FREE_TIER["storage_bytes"] - store["bytes"], 0),
        },
    }


def is_unlimited(db: Session, user_id: int) -> bool:
    """创始人终身免费：不受免费额度限制，但仍照常记录真实用量供内部成本统计。"""
    from app.models import User

    role = db.scalar(select(User.role).where(User.id == user_id))
    return role == "founder"


def chat_budget_problem(db: Session, user_id: int) -> str | None:
    """聊天前的额度闸门：返回中文原因表示拒绝，返回 None 表示放行。

    注意：这里只读计量数据，不发起任何模型调用，也不会触发任何付费行为。
    """
    if is_unlimited(db, user_id):
        return None
    daily = daily_model_usage(db, user_id)
    if daily["calls"] >= FREE_TIER["daily_calls"]:
        return "今天的免费对话次数已用完，明天 0 点自动恢复。当前不会产生任何费用。"
    if daily["tokens"] >= FREE_TIER["daily_tokens"]:
        return "今天的免费额度已用完，明天 0 点自动恢复。当前不会产生任何费用。"
    return None


def upload_budget_problem(db: Session, user_id: int, extra_bytes: int) -> str | None:
    if is_unlimited(db, user_id):
        return None
    store = storage_usage(db, user_id)
    if store["files"] >= FREE_TIER["file_count"]:
        return "免费文件数量已达上限，可先删除不再需要的文件再上传。"
    if store["bytes"] + extra_bytes > FREE_TIER["storage_bytes"]:
        return "免费存储空间已达上限，可先删除部分文件再上传。"
    return None
