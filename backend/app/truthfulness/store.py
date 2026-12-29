"""证据/断言的落库与读取（T1 只提供读写原语，聊天主链路接入在 T2）。"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AnswerClaim, Evidence, KnowledgeFile, Message, Source
from app.truthfulness.policy import SOURCE_STATUS_LABELS, UNREGISTERED_DOC_LABEL

MAX_QUOTE_CHARS = 400


def add_evidence(
    db: Session,
    *,
    message_id: int,
    marker: str,
    quote: str,
    source_id: int | None = None,
    file_id: int | None = None,
    chunk_idx: int | None = None,
    locator: dict | None = None,
    score: float | None = None,
) -> Evidence:
    """quote 只接受真实切片文本；超长截断到 400 字（列宽约束）。"""
    row = Evidence(
        message_id=message_id,
        marker=marker,
        source_id=source_id,
        file_id=file_id,
        chunk_idx=chunk_idx,
        quote=(quote or "")[:MAX_QUOTE_CHARS],
        locator=locator,
        score=score,
    )
    db.add(row)
    return row


def add_claims(db: Session, *, message_id: int, claims) -> list[AnswerClaim]:
    rows: list[AnswerClaim] = []
    for idx, claim in enumerate(claims):
        row = AnswerClaim(
            message_id=message_id,
            idx=idx,
            text=claim.text[:4000],
            claim_type=claim.claim_type,
            evidence_markers=list(claim.markers),
            verifier_status=claim.verifier_status,
            verifier_note=claim.verifier_note,
        )
        db.add(row)
        rows.append(row)
    return rows


def _source_brief(row: Source | None) -> dict | None:
    if row is None:
        return None
    return {
        "id": row.id,
        "kind": row.kind,
        "title": row.title,
        "publisher": row.publisher,
        "url": row.url,
        # 登记 ≠ 真实：状态原样透出 + 固定文案，前端不得自行改写
        "source_status": row.source_status,
        "source_status_label": SOURCE_STATUS_LABELS.get(row.source_status, SOURCE_STATUS_LABELS["registered"]),
        "trust_level": row.trust_level,
        "trust_level_meaning": "用户自评优先级，不是权威认证",
        "date_unknown": row.date_unknown,
        "expires_at": row.expires_at,
        "status": row.status,
    }


def load_message_truth(db: Session, *, user_id: int, message_id: int) -> dict | None:
    """读一条助手消息的证据与断言；非本人 / 不存在统一返回 None（API 层转 404）。"""
    message = db.get(Message, message_id)
    if message is None:
        return None
    conversation = message.conversation
    if conversation is None or conversation.user_id != user_id:
        return None

    evidence_rows = db.execute(
        select(Evidence).where(Evidence.message_id == message_id).order_by(Evidence.marker)
    ).scalars().all()
    claim_rows = db.execute(
        select(AnswerClaim).where(AnswerClaim.message_id == message_id).order_by(AnswerClaim.idx)
    ).scalars().all()

    file_ids = {row.file_id for row in evidence_rows if row.file_id is not None}
    files = {
        row.id: row
        for row in db.execute(select(KnowledgeFile).where(KnowledgeFile.id.in_(file_ids))).scalars()
    } if file_ids else {}
    source_ids = {row.source_id for row in evidence_rows if row.source_id is not None}
    sources = {
        row.id: row
        for row in db.execute(select(Source).where(Source.id.in_(source_ids))).scalars()
    } if source_ids else {}

    return {
        "message_id": message_id,
        "truth_verdict": message.truth_verdict,
        "claims": [
            {
                "idx": row.idx,
                "text": row.text,
                "claim_type": row.claim_type,
                "evidence_markers": list(row.evidence_markers or []),
                "verifier_status": row.verifier_status,
                "verifier_note": row.verifier_note,
            }
            for row in claim_rows
        ],
        "evidence": [
            {
                "marker": row.marker,
                "quote": row.quote,
                "chunk_idx": row.chunk_idx,
                "score": float(row.score) if row.score is not None else None,
                "file": (
                    {
                        "id": files[row.file_id].id,
                        "filename": files[row.file_id].filename,
                        # 未登记来源的文件不得渲染成官方资料（§4.6 第 4 条）
                        "source_label": UNREGISTERED_DOC_LABEL,
                    }
                    if row.file_id in files
                    else None
                ),
                "source": _source_brief(sources.get(row.source_id)),
            }
            for row in evidence_rows
        ],
    }
