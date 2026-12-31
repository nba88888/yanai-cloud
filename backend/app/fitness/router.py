"""YAN FITNESS 接口：统一账号（复用 YAN AI 登录）、统一身体档案、训练与饮食一套数据中心。"""

from __future__ import annotations

from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, File, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import get_current_user
from app.fitness import service, vision
from app.models import User

router = APIRouter(prefix="/api/v1/fitness", tags=["fitness"])


class ProfileIn(BaseModel):
    height_cm: float | None = Field(default=None, ge=80, le=250)
    birth_year: int | None = Field(default=None, ge=1900, le=2020)
    sex: Literal["male", "female", "other"] | None = None
    activity_level: Literal["sedentary", "light", "moderate", "high"] | None = None
    goal: Literal["lose_fat", "maintain", "build_muscle"] | None = None
    target_weight_kg: float | None = Field(default=None, ge=25, le=300)
    weekly_training_days: int | None = Field(default=None, ge=1, le=7)
    dietary_preference: str | None = Field(default=None, max_length=32)
    consent_health: bool | None = None


class MeasurementIn(BaseModel):
    measured_at: date | None = None
    weight_kg: float | None = Field(default=None, ge=25, le=300)
    body_fat_pct: float | None = Field(default=None, ge=3, le=60)
    waist_cm: float | None = Field(default=None, ge=30, le=200)
    chest_cm: float | None = Field(default=None, ge=30, le=200)
    hip_cm: float | None = Field(default=None, ge=30, le=200)
    arm_cm: float | None = Field(default=None, ge=10, le=80)
    thigh_cm: float | None = Field(default=None, ge=20, le=100)
    note: str | None = Field(default=None, max_length=200)


class PlanIn(BaseModel):
    days_per_week: int | None = Field(default=None, ge=1, le=6)
    equipment: list[str] | None = None


class SessionIn(BaseModel):
    day_index: int | None = None
    title: str | None = Field(default=None, max_length=64)
    duration_min: int | None = Field(default=None, ge=5, le=300)
    rpe: int | None = Field(default=None, ge=1, le=10)
    notes: str | None = Field(default=None, max_length=300)


class FinishIn(BaseModel):
    duration_min: int = Field(ge=1, le=600)
    rpe: int | None = Field(default=None, ge=1, le=10)
    notes: str | None = Field(default=None, max_length=300)


class SetIn(BaseModel):
    exercise_slug: str = Field(max_length=48)
    weight_kg: float | None = Field(default=None, ge=0, le=500)
    reps: int | None = Field(default=None, ge=0, le=100)
    rpe: float | None = Field(default=None, ge=1, le=10)
    set_no: int | None = Field(default=None, ge=1, le=20)


class MealIn(BaseModel):
    eaten_on: date | None = None
    meal_type: Literal["breakfast", "lunch", "dinner", "snack"] = "lunch"
    source: Literal["manual", "photo"] = "manual"
    photo_file_id: int | None = None
    title: str = Field(max_length=120)
    kcal: float = Field(ge=0, le=5000)
    protein_g: float = Field(default=0, ge=0, le=500)
    carbs_g: float = Field(default=0, ge=0, le=800)
    fat_g: float = Field(default=0, ge=0, le=300)
    items: list[dict] = Field(default_factory=list)
    note: str | None = Field(default=None, max_length=200)


class DeleteIn(BaseModel):
    confirm: str = Field(max_length=40)


class ShareIn(BaseModel):
    label: str | None = Field(default=None, max_length=48)


def _profile_out(profile) -> dict | None:
    if profile is None:
        return None
    return {
        "height_cm": float(profile.height_cm) if profile.height_cm is not None else None,
        "birth_year": profile.birth_year,
        "sex": profile.sex,
        "activity_level": profile.activity_level,
        "goal": profile.goal,
        "target_weight_kg": float(profile.target_weight_kg) if profile.target_weight_kg is not None else None,
        "weekly_training_days": profile.weekly_training_days,
        "dietary_preference": profile.dietary_preference,
        "consent_health": profile.consent_health,
        "consent_at": profile.consent_at,
    }


@router.get("/overview")
def overview(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    profile = service.get_profile(db, user.id)
    plan = service.active_plan(db, user.id)
    weight = service.latest_weight(db, user.id, profile)
    target = None
    if profile is not None and profile.consent_health and weight is not None:
        target = {k: v for k, v in service.day_nutrition(db, user.id).items() if k in ("date", "totals", "target", "remaining")}
    return {
        "profile": _profile_out(profile),
        "active_plan": None
        if plan is None
        else {
            "id": plan.id,
            "name": plan.name,
            "goal": plan.goal,
            "days_per_week": plan.days_per_week,
            "days": plan.days,
        },
        "latest_weight_kg": weight,
        "today": target,
        "billing_enabled": False,
        "message": "YAN FITNESS 当前全部功能免费，没有任何订阅或扣费。",
    }


@router.get("/profile")
def get_profile(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    return {"profile": _profile_out(service.get_profile(db, user.id))}


@router.put("/profile")
def put_profile(
    payload: ProfileIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> dict:
    profile = service.upsert_profile(db, user.id, payload.model_dump(exclude_unset=True))
    return {"profile": _profile_out(profile)}


@router.post("/measurements", status_code=201)
def add_measurement(
    payload: MeasurementIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> dict:
    row = service.add_measurement(db, user.id, payload.model_dump(exclude_unset=True))
    return {"id": row.id, "measured_at": row.measured_at.isoformat(), "message": "已记录，趋势会在「进度」里更新。"}


@router.get("/measurements")
def measurements(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    rows = service.list_measurements(db, user.id)
    return {
        "items": [
            {
                "id": r.id,
                "measured_at": r.measured_at.isoformat(),
                "weight_kg": float(r.weight_kg) if r.weight_kg is not None else None,
                "body_fat_pct": float(r.body_fat_pct) if r.body_fat_pct is not None else None,
                "waist_cm": float(r.waist_cm) if r.waist_cm is not None else None,
                "chest_cm": float(r.chest_cm) if r.chest_cm is not None else None,
                "hip_cm": float(r.hip_cm) if r.hip_cm is not None else None,
                "arm_cm": float(r.arm_cm) if r.arm_cm is not None else None,
                "thigh_cm": float(r.thigh_cm) if r.thigh_cm is not None else None,
                "note": r.note,
            }
            for r in rows
        ]
    }


@router.get("/exercises")
def exercises(
    muscle_group: str | None = Query(default=None, max_length=24),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    rows = service.list_exercises(db, muscle_group)
    return {
        "items": [
            {
                "slug": e.slug,
                "name": e.name,
                "muscle_group": e.muscle_group,
                "equipment": e.equipment,
                "difficulty": e.difficulty,
                "instructions": e.instructions,
                "common_mistakes": e.common_mistakes,
                "video_url": e.video_url,
            }
            for e in rows
        ]
    }


@router.post("/plans", status_code=201)
def create_plan(payload: PlanIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    plan = service.generate_plan(db, user.id, payload.days_per_week, payload.equipment)
    return {"id": plan.id, "name": plan.name, "days_per_week": plan.days_per_week, "days": plan.days}


@router.get("/plans/active")
def get_active_plan(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    plan = service.active_plan(db, user.id)
    if plan is None:
        return {"plan": None, "message": "还没有训练计划，可以在「训练」页生成一份。"}
    return {
        "plan": {
            "id": plan.id,
            "name": plan.name,
            "goal": plan.goal,
            "days_per_week": plan.days_per_week,
            "days": plan.days,
            "created_at": plan.created_at,
        }
    }


@router.post("/sessions", status_code=201)
def create_session(
    payload: SessionIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> dict:
    row = service.start_session(db, user.id, payload.model_dump(exclude_unset=True))
    return {
        "id": row.id,
        "title": row.title,
        "status": row.status,
        "performed_at": row.performed_at,
        "message": "训练已开始记录，练完记得补上时长与强度。",
    }


@router.get("/sessions")
def sessions(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    rows = service.list_sessions(db, user.id)
    return {
        "items": [
            {
                "id": r.id,
                "title": r.title,
                "performed_at": r.performed_at,
                "duration_min": r.duration_min,
                "rpe": r.rpe,
                "status": r.status,
            }
            for r in rows
        ]
    }


@router.get("/sessions/active")
def active_session(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    row = service.active_session(db, user.id)
    if row is None:
        return {"active": None}
    detail = service.session_detail(db, user.id, row.id)
    return {"active": detail}


@router.get("/sessions/{session_id}")
def session_detail(
    session_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> dict:
    return service.session_detail(db, user.id, session_id)


@router.post("/sessions/{session_id}/finish")
def finish_session(
    session_id: int,
    payload: FinishIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    row = service.finish_session(db, user.id, session_id, payload.model_dump())
    return {
        "id": row.id,
        "status": row.status,
        "duration_min": row.duration_min,
        "rpe": row.rpe,
        "message": "训练已结束，今天的营养目标已按实际训练量重算。",
    }


@router.post("/sessions/{session_id}/skip")
def skip_session(
    session_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> dict:
    row = service.skip_session(db, user.id, session_id)
    return {"id": row.id, "status": row.status}


@router.post("/sessions/{session_id}/sets", status_code=201)
def add_set(
    session_id: int,
    payload: SetIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    return service.add_set(db, user.id, session_id, payload.model_dump(exclude_unset=True))


@router.post("/meals", status_code=201)
def add_meal(payload: MealIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    row = service.add_meal(db, user.id, payload.model_dump(exclude_unset=True))
    day = service.day_nutrition(db, user.id, row.eaten_on)
    return {"id": row.id, "date": day["date"], "totals": day["totals"], "target": day["target"], "remaining": day["remaining"]}


class FoodItemIn(BaseModel):
    slug: str = Field(max_length=48)
    grams: float = Field(gt=0, le=3000)


class EstimateIn(BaseModel):
    items: list[FoodItemIn] = Field(default_factory=list)


@router.get("/foods")
def foods(user: User = Depends(get_current_user)) -> dict:
    return {"items": service.food_catalog(), "note": "内置常见食物库（每 100g 营养），拍照后勾选食物与份量即可算出这一餐的营养。"}


@router.post("/nutrition/estimate")
def estimate(payload: EstimateIn, user: User = Depends(get_current_user)) -> dict:
    return service.estimate_meal([i.model_dump() for i in payload.items])


@router.get("/nutrition")
def nutrition(
    day: date | None = Query(default=None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    return service.day_nutrition(db, user.id, day)


@router.get("/nutrition/target")
def nutrition_target(
    day: date | None = Query(default=None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    target = service.ensure_target(db, user.id, day)
    return {
        "date": target.target_date.isoformat(),
        "kcal": target.kcal,
        "protein_g": target.protein_g,
        "carbs_g": target.carbs_g,
        "fat_g": target.fat_g,
        "basis": target.basis,
    }


@router.get("/summary/weekly")
def weekly(
    week_start: date | None = Query(default=None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    return service.weekly_review(db, user.id, week_start)


@router.get("/export")
def export(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    return service.export_bundle(db, user.id)


@router.delete("/data")
def delete_all(
    payload: DeleteIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> dict:
    return service.delete_all(db, user.id, payload.confirm)


@router.post("/share-tokens", status_code=201)
def create_share_token(
    payload: ShareIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> dict:
    return service.issue_share_token(db, user.id, payload.label)


@router.get("/share-tokens")
def share_tokens(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    return {"items": service.list_share_tokens(db, user.id)}


@router.delete("/share-tokens/{token_id}")
def revoke_share_token(
    token_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> dict:
    return service.revoke_share_token(db, user.id, token_id)


@router.get("/interop/summary")
def interop_summary(token: str = Query(min_length=16, max_length=200), db: Session = Depends(get_db)) -> dict:
    """给 YAN AI 主平台（或用户授权的其他系统）的只读汇总接口。"""
    return service.interop_summary(db, token)


@router.get("/capabilities")
def capabilities(user: User = Depends(get_current_user)) -> dict:
    """如实报告当前能力：哪些真做了、哪些还没接入。"""
    return vision.capabilities()


@router.post("/nutrition/recognize")
async def recognize_meal(
    file: UploadFile = File(...), user: User = Depends(get_current_user)
) -> dict:
    """AI 食物图片识别：真实调用已配置的视觉模型，只返回候选，需用户确认份量后才记账。"""
    content = await file.read()
    result = vision.analyze_food_image(content, (file.content_type or "").lower())
    return {"image_name": (file.filename or "")[:120], **result}


@router.post("/vision/pose-analysis")
def pose_analysis(user: User = Depends(get_current_user)) -> dict:
    """姿态识别尚未接入模型，这里明确返回未实现，不做假识别演示。"""
    return vision.pose_analysis()


@router.post("/health/import", status_code=201)
async def health_import(
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    content = await file.read()
    return service.import_apple_health(db, user.id, content, file.filename or "")


@router.get("/health/samples")
def health_samples(
    limit: int = Query(default=200, ge=1, le=500),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    rows = service.list_health_samples(db, user.id, limit)
    return {
        "items": [
            {
                "sample_type": r.sample_type,
                "start_at": r.start_at,
                "value": r.value,
                "unit": r.unit,
                "source": r.source,
            }
            for r in rows
        ]
    }


@router.delete("/health/samples")
def health_delete(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    return {"deleted": service.delete_health_samples(db, user.id)}
