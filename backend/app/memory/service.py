"""长期记忆服务：入库、去重合并、检索、注入、审计。"""

from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher

from sqlalchemy import or_, select
from sqlalchemy.orm import Session as OrmSession

from app.memory.extractor import CATEGORY_LABEL, Candidate, normalize
from app.models import Memory, MemoryAudit, MemorySetting

MAX_MEMORIES_PER_MESSAGE = 5


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def get_settings(db: OrmSession, user_id: int) -> MemorySetting:
    row = db.get(MemorySetting, user_id)
    if row is None:
        row = MemorySetting(user_id=user_id)
        db.add(row)
        db.commit()
        db.refresh(row)
    return row


def audit(db: OrmSession, user_id: int, memory_id: int | None, action: str, detail: str | None = None) -> None:
    db.add(MemoryAudit(user_id=user_id, memory_id=memory_id, action=action, detail=(detail or "")[:255] or None))
    db.commit()


def _similar(a: str, b: str) -> bool:
    na, nb = normalize(a), normalize(b)
    if not na or not nb:
        return False
    if na in nb or nb in na:
        return True
    return SequenceMatcher(None, na, nb).ratio() >= 0.86


def find_similar(db: OrmSession, user_id: int, category: str, content: str) -> Memory | None:
    stmt = select(Memory).where(
        Memory.user_id == user_id,
        Memory.category == category,
        Memory.status.in_(("active", "pending_consent")),
    )
    for row in db.scalars(stmt):
        if _similar(row.content, content):
            return row
    return None


def merge_into(db: OrmSession, target: Memory, candidate: Candidate, conversation_id: int | None,
               message_id: int | None) -> Memory:
    """同义记忆合并：保留原记忆，累加来源次数，更新置信度与时间。"""
    target.merged_count += 1
    target.confidence = max(target.confidence, candidate.confidence)
    target.importance = max(target.importance, 4 if candidate.confidence >= 0.8 else 3)
    if conversation_id and not target.source_conversation_id:
        target.source_conversation_id = conversation_id
    if message_id and not target.source_message_id:
        target.source_message_id = message_id
    target.updated_at = utcnow()
    db.commit()
    db.refresh(target)
    return target


def save_candidate(
    db: OrmSession,
    user_id: int,
    candidate: Candidate,
    conversation_id: int | None = None,
    message_id: int | None = None,
    respect_settings: bool = True,
) -> tuple[str, Memory | None]:
    """返回 (动作, 记忆)。动作：created / merged / pending_consent / skipped。"""
    settings = get_settings(db, user_id)
    if respect_settings and not settings.auto_memory_enabled:
        return "skipped", None

    sensitive = candidate.sensitive
    if sensitive and (respect_settings and not settings.sensitive_auto_save):
        # 敏感信息未经明确同意：只进待授权队列，不进入检索
        existing = find_similar(db, user_id, candidate.category, candidate.content)
        if existing is not None:
            return "merged", existing
        row = Memory(
            user_id=user_id,
            category=candidate.category,
            title=candidate.title,
            content=candidate.content,
            importance=4,
            source_type="auto",
            source_conversation_id=conversation_id,
            source_message_id=message_id,
            source_excerpt=candidate.content[:255],
            confidence=candidate.confidence,
            status="pending_consent",
            sensitive=True,
            sensitive_kind=candidate.sensitive_kind,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        audit(db, user_id, row.id, "pending_consent", candidate.sensitive_kind)
        return "pending_consent", row

    existing = find_similar(db, user_id, candidate.category, candidate.content)
    if existing is not None:
        merge_into(db, existing, candidate, conversation_id, message_id)
        return "merged", existing

    row = Memory(
        user_id=user_id,
        category=candidate.category,
        title=candidate.title,
        content=candidate.content,
        importance=4 if sensitive else (4 if candidate.confidence >= 0.8 else 3),
        source_type="auto",
        source_conversation_id=conversation_id,
        source_message_id=message_id,
        source_excerpt=candidate.content[:255],
        confidence=candidate.confidence,
        status="active",
        sensitive=sensitive,
        sensitive_kind=candidate.sensitive_kind,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    audit(db, user_id, row.id, "created", f"{candidate.category}:{candidate.confidence}")
    return "created", row


def save_from_message(db: OrmSession, user_id: int, conversation_id: int, message_id: int,
                      text: str, candidates: list[Candidate]) -> list[dict]:
    results = []
    for cand in candidates[:MAX_MEMORIES_PER_MESSAGE]:
        action, row = save_candidate(db, user_id, cand, conversation_id, message_id)
        if row is not None:
            results.append({
                "action": action,
                "id": row.id,
                "category": row.category,
                "category_label": CATEGORY_LABEL.get(row.category, row.category),
                "title": row.title,
                "status": row.status,
            })
    return results


# ---------------- 检索 ----------------

def _tokens(text: str) -> set[str]:
    tokens: set[str] = set()
    cleaned = normalize(text)
    for i in range(len(cleaned) - 1):
        pair = cleaned[i : i + 2]
        if pair.strip():
            tokens.add(pair)
    for word in normalize(text).split():
        if len(word) >= 2:
            tokens.add(word)
    return tokens


def retrieve(db: OrmSession, user_id: int, query: str, limit: int = 6, max_chars: int = 1200) -> list[Memory]:
    """按关键词重合度 + 重要度 + 新近度打分，只取 top-k，绝不把全部记忆塞进上下文。"""
    tokens = _tokens(query)
    if not tokens:
        stmt = select(Memory).where(
            Memory.user_id == user_id, Memory.status == "active"
        ).order_by(Memory.importance.desc(), Memory.updated_at.desc()).limit(limit)
        return list(db.scalars(stmt))

    like_clauses = [Memory.content.ilike(f"%{tok}%") for tok in list(tokens)[:12]]
    like_clauses += [Memory.title.ilike(f"%{tok}%") for tok in list(tokens)[:6]]
    stmt = select(Memory).where(
        Memory.user_id == user_id,
        Memory.status == "active",
        or_(*like_clauses),
    ).limit(200)
    rows = list(db.scalars(stmt))

    now = utcnow()
    scored: list[tuple[float, Memory]] = []
    for row in rows:
        row_tokens = _tokens(row.content + " " + row.title)
        overlap = len(tokens & row_tokens)
        if overlap == 0:
            continue
        updated = row.updated_at if row.updated_at.tzinfo else row.updated_at.replace(tzinfo=timezone.utc)
        recency = max(0.0, 1.0 - (now - updated).days / 180.0)
        score = overlap * 2.0 + row.importance * 0.35 + recency * 0.8 + row.retrieval_count * 0.05
        scored.append((score, row))
    scored.sort(key=lambda item: item[0], reverse=True)

    picked: list[Memory] = []
    budget = max_chars
    for _, row in scored:
        cost = len(row.content) + 12
        if cost > budget and picked:
            break
        picked.append(row)
        budget -= cost
        if len(picked) >= limit:
            break

    if picked:
        for row in picked:
            row.retrieval_count += 1
            row.last_retrieved_at = now
        db.commit()
    return picked


def build_memory_context(db: OrmSession, user_id: int, query: str) -> tuple[str, list[dict]]:
    """生成注入模型的记忆片段（带来源标签），同时返回给前端展示"用了哪几条"。"""
    settings = get_settings(db, user_id)
    rows = retrieve(db, user_id, query, max_chars=settings.max_inject_chars)
    if not rows:
        return "", []
    lines = []
    used = []
    for row in rows:
        label = CATEGORY_LABEL.get(row.category, row.category)
        lines.append(f"- [{label}] {row.content}")
        used.append({"id": row.id, "category": row.category, "title": row.title})
    header = (
        "以下是该用户长期记忆中心里与当前问题相关的记录（由系统按相关度检索，不是全部历史聊天）。"
        "仅在确实相关时使用，不要生硬复述；与用户当前说法冲突时以当前说法为准："
    )
    return header + "\n" + "\n".join(lines), used
