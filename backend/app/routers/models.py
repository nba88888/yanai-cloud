from fastapi import APIRouter
from sqlalchemy import func, select

from app.deps import CurrentUser, DbSession
from app.llm.registry import MODELS
from app.llm.service import model_catalog, provider_catalog
from app.models import ModelUsage

router = APIRouter(prefix="/api/v1", tags=["models"])


def _paid(spec) -> bool:
    """有官方免费额度的模型按"免费优先"处理；其余一律视为付费，需确认。"""
    return not spec.free_tier


@router.get("/models")
def list_models(user: CurrentUser):
    catalog = model_catalog()
    return {
        "models": catalog,
        "providers": provider_catalog(),
        "configured_count": sum(1 for m in catalog if m["configured"]),
        "total_count": len(catalog),
        "note": "未配置 Key 的模型标记为未连接，不会发起任何请求。",
    }


@router.get("/usage/limits")
def usage_limits(db: DbSession, user: CurrentUser):
    """免费额度与当前用量（只读计量，不涉及计费）。"""
    from app.quota import usage_snapshot

    return usage_snapshot(db, user.id)


@router.get("/usage/summary")
def usage_summary(db: DbSession, user: CurrentUser):
    rows = db.execute(
        select(
            ModelUsage.model_slug,
            func.count(ModelUsage.id),
            func.coalesce(func.sum(ModelUsage.prompt_tokens), 0),
            func.coalesce(func.sum(ModelUsage.completion_tokens), 0),
            func.avg(ModelUsage.latency_ms),
        )
        .where(ModelUsage.user_id == user.id)
        .group_by(ModelUsage.model_slug)
    ).all()
    by_model = [
        {
            "model_slug": slug,
            "calls": calls,
            "prompt_tokens": int(prompt),
            "completion_tokens": int(completion),
            "avg_latency_ms": int(avg) if avg else None,
        }
        for slug, calls, prompt, completion, avg in rows
    ]
    recent = db.execute(
        select(ModelUsage)
        .where(ModelUsage.user_id == user.id)
        .order_by(ModelUsage.created_at.desc())
        .limit(20)
    ).scalars().all()
    return {
        "by_model": by_model,
        "recent": [
            {
                "model_slug": r.model_slug,
                "provider": r.provider,
                "status": r.status,
                "prompt_tokens": r.prompt_tokens,
                "completion_tokens": r.completion_tokens,
                "usage_source": r.usage_source,
                "latency_ms": r.latency_ms,
                "fallback_from": r.fallback_from,
                "created_at": r.created_at,
                "error": r.error,
            }
            for r in recent
        ],
        "cost_note": "费用按各厂商价目表计算；平台不内置价格表，避免给出未经核实的金额，只记录真实 token 数。",
        "model_count": len(MODELS),
    }
