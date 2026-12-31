"""YAN FITNESS 业务服务：档案、测量、计划、训练记录、饮食记录、每日目标、复盘、导出与授权互通。"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import date, datetime, timedelta, timezone

from fastapi import HTTPException, status
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import settings
from app.fitness import engine
from app.fitness.library import FOODS
from app.fitness.models import (
    FitnessExercise,
    FitnessHealthSample,
    FitnessMeasurement,
    FitnessMeal,
    FitnessNutritionTarget,
    FitnessPlan,
    FitnessProfile,
    FitnessSession,
    FitnessSetLog,
    FitnessShareToken,
)
from app.models import User

DELETED_CONFIRM = "删除我的健身饮食数据"


def _today() -> date:
    return datetime.now(timezone.utc).date()


def get_profile(db: Session, user_id: int) -> FitnessProfile | None:
    return db.get(FitnessProfile, user_id)


def require_consent(db: Session, user_id: int) -> FitnessProfile:
    profile = get_profile(db, user_id)
    if profile is None or not profile.consent_health:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "健康数据需要你先在「身体档案」里明确授权后才能保存。授权前不会写入任何体重体脂等数据。",
        )
    return profile


def upsert_profile(db: Session, user_id: int, payload: dict) -> FitnessProfile:
    profile = get_profile(db, user_id)
    if profile is None:
        profile = FitnessProfile(user_id=user_id)
        db.add(profile)
    consent = payload.get("consent_health")
    if consent is True and not profile.consent_health:
        profile.consent_at = datetime.now(timezone.utc)
    if consent is not None:
        profile.consent_health = bool(consent)
    for field in (
        "height_cm",
        "birth_year",
        "sex",
        "activity_level",
        "goal",
        "target_weight_kg",
        "weekly_training_days",
        "dietary_preference",
    ):
        if field in payload and payload[field] is not None:
            setattr(profile, field, payload[field])
    db.commit()
    db.refresh(profile)
    return profile


def add_measurement(db: Session, user_id: int, payload: dict) -> FitnessMeasurement:
    require_consent(db, user_id)
    row = FitnessMeasurement(
        user_id=user_id,
        measured_at=payload.get("measured_at") or _today(),
        weight_kg=payload.get("weight_kg"),
        body_fat_pct=payload.get("body_fat_pct"),
        waist_cm=payload.get("waist_cm"),
        chest_cm=payload.get("chest_cm"),
        hip_cm=payload.get("hip_cm"),
        arm_cm=payload.get("arm_cm"),
        thigh_cm=payload.get("thigh_cm"),
        note=payload.get("note"),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def list_measurements(db: Session, user_id: int, limit: int = 90) -> list[FitnessMeasurement]:
    return list(
        db.scalars(
            select(FitnessMeasurement)
            .where(FitnessMeasurement.user_id == user_id)
            .order_by(FitnessMeasurement.measured_at.desc(), FitnessMeasurement.id.desc())
            .limit(limit)
        )
    )


def latest_weight(db: Session, user_id: int, profile: FitnessProfile | None = None) -> float | None:
    """当前体重只取真实测量记录。

    目标体重（`target_weight_kg`）是"想达到多少"，不是"现在多少"，绝不能拿来算基础代谢与营养目标，
    否则用户会在没称体重的情况下拿到一份按目标体重算出来的错误热量。
    """
    row = db.scalars(
        select(FitnessMeasurement)
        .where(FitnessMeasurement.user_id == user_id, FitnessMeasurement.weight_kg.is_not(None))
        .order_by(FitnessMeasurement.measured_at.desc(), FitnessMeasurement.id.desc())
        .limit(1)
    ).first()
    if row is not None:
        return float(row.weight_kg)
    return None


def latest_measurement(db: Session, user_id: int) -> FitnessMeasurement | None:
    return db.scalars(
        select(FitnessMeasurement)
        .where(FitnessMeasurement.user_id == user_id, FitnessMeasurement.weight_kg.is_not(None))
        .order_by(FitnessMeasurement.measured_at.desc(), FitnessMeasurement.id.desc())
        .limit(1)
    ).first()


def training_minutes_on(db: Session, user_id: int, day: date) -> tuple[int, int]:
    rows = db.scalars(
        select(FitnessSession).where(
            FitnessSession.user_id == user_id,
            FitnessSession.status != "skipped",
            FitnessSession.performed_at >= datetime.combine(day, datetime.min.time(), tzinfo=timezone.utc),
            FitnessSession.performed_at < datetime.combine(day + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc),
        )
    ).all()
    minutes = sum(r.duration_min or 0 for r in rows)
    rpe = max([r.rpe or 0 for r in rows], default=0) or 7
    return minutes, rpe


def ensure_target(db: Session, user_id: int, day: date | None = None) -> FitnessNutritionTarget:
    day = day or _today()
    existing = db.scalar(
        select(FitnessNutritionTarget).where(
            FitnessNutritionTarget.user_id == user_id, FitnessNutritionTarget.target_date == day
        )
    )
    if existing is not None:
        return existing
    profile = require_consent(db, user_id)
    weight = latest_weight(db, user_id, profile)
    if weight is None:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "还没有记录过当前体重：目标体重不能代替当前体重，请先在「进度」里记录一次体重，再生成营养目标。",
        )
    height = float(profile.height_cm or 0)
    if height <= 0:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "请先在身体档案里填写身高。")
    age = date.today().year - (profile.birth_year or (date.today().year - 30))
    minutes, rpe = training_minutes_on(db, user_id, day)
    result = engine.daily_nutrition_target(
        sex=profile.sex,
        weight_kg=weight,
        height_cm=height,
        age=max(age, 14),
        activity_level=profile.activity_level,
        goal=profile.goal,
        training_minutes=minutes,
        training_rpe=rpe,
    )
    row = FitnessNutritionTarget(
        user_id=user_id,
        target_date=day,
        kcal=result["kcal"],
        protein_g=result["protein_g"],
        carbs_g=result["carbs_g"],
        fat_g=result["fat_g"],
        basis=result["basis"],
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def rebuild_target(db: Session, user_id: int, day: date | None = None) -> FitnessNutritionTarget:
    """训练记录变化后重算当天目标（训练与饮食联动的落点）。"""
    day = day or _today()
    db.execute(
        delete(FitnessNutritionTarget).where(
            FitnessNutritionTarget.user_id == user_id, FitnessNutritionTarget.target_date == day
        )
    )
    db.commit()
    return ensure_target(db, user_id, day)


def list_exercises(db: Session, muscle_group: str | None = None) -> list[FitnessExercise]:
    stmt = select(FitnessExercise).order_by(FitnessExercise.muscle_group, FitnessExercise.difficulty)
    if muscle_group:
        stmt = stmt.where(FitnessExercise.muscle_group.like(f"%{muscle_group}%"))
    return list(db.scalars(stmt))


def generate_plan(
    db: Session, user_id: int, days_per_week: int | None = None, equipment: list[str] | None = None
) -> FitnessPlan:
    profile = require_consent(db, user_id)
    library = [
        {"slug": e.slug, "name": e.name, "muscle_group": e.muscle_group, "equipment": e.equipment, "difficulty": e.difficulty}
        for e in list_exercises(db)
    ]
    built = engine.build_plan(
        goal=profile.goal,
        days_per_week=days_per_week or profile.weekly_training_days or 3,
        equipment=equipment,
        exercises=library,
    )
    for old in db.scalars(select(FitnessPlan).where(FitnessPlan.user_id == user_id, FitnessPlan.is_active.is_(True))):
        old.is_active = False
    plan = FitnessPlan(
        user_id=user_id,
        name=built["name"],
        goal=built["goal"],
        days_per_week=built["days_per_week"],
        days=built["days"],
        is_active=True,
    )
    db.add(plan)
    db.commit()
    db.refresh(plan)
    return plan


def active_plan(db: Session, user_id: int) -> FitnessPlan | None:
    return db.scalars(
        select(FitnessPlan)
        .where(FitnessPlan.user_id == user_id, FitnessPlan.is_active.is_(True))
        .order_by(FitnessPlan.created_at.desc())
        .limit(1)
    ).first()


def start_session(db: Session, user_id: int, payload: dict) -> FitnessSession:
    require_consent(db, user_id)
    plan = active_plan(db, user_id)
    day_index = payload.get("day_index")
    title = payload.get("title")
    if not title and plan is not None and day_index:
        for day in plan.days or []:
            if day.get("day_index") == day_index:
                title = day.get("title")
                break
    row = FitnessSession(
        user_id=user_id,
        plan_id=plan.id if plan else None,
        day_index=day_index,
        title=(title or "训练")[:64],
        # 开始训练只建一条"进行中"记录；时长与强度在结束时由用户填写，
        # 否则会在还没练的时候就产生训练消耗，营养目标会被算多。
        duration_min=None,
        rpe=None,
        notes=payload.get("notes"),
        status="in_progress",
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def active_session(db: Session, user_id: int) -> FitnessSession | None:
    return db.scalars(
        select(FitnessSession)
        .where(FitnessSession.user_id == user_id, FitnessSession.status == "in_progress")
        .order_by(FitnessSession.performed_at.desc(), FitnessSession.id.desc())
        .limit(1)
    ).first()


def finish_session(db: Session, user_id: int, session_id: int, payload: dict) -> FitnessSession:
    """结束训练：写入真实时长与强度，再按训练量重算当天营养目标。"""
    session = db.get(FitnessSession, session_id)
    if session is None or session.user_id != user_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "训练记录不存在")
    if session.status == "done":
        raise HTTPException(status.HTTP_409_CONFLICT, "这次训练已经结束了，不能重复结束。")
    if session.status == "skipped":
        raise HTTPException(status.HTTP_409_CONFLICT, "这次训练已取消，不能再结束。")
    duration = payload.get("duration_min")
    if duration is None or int(duration) < 1:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "请填写这次训练的实际时长（分钟）。")
    if int(duration) > 600:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "单次训练时长超过 600 分钟，请检查是否填错。")
    rpe = payload.get("rpe")
    if rpe is not None and not (1 <= int(rpe) <= 10):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "训练强度请填 1-10。")
    session.duration_min = int(duration)
    session.rpe = int(rpe) if rpe is not None else 7
    if payload.get("notes") is not None:
        session.notes = str(payload["notes"])[:300]
    session.status = "done"
    db.commit()
    db.refresh(session)
    rebuild_target(db, user_id)
    return session


def skip_session(db: Session, user_id: int, session_id: int) -> FitnessSession:
    session = db.get(FitnessSession, session_id)
    if session is None or session.user_id != user_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "训练记录不存在")
    if session.status == "done":
        raise HTTPException(status.HTTP_409_CONFLICT, "已完成的训练不能取消。")
    session.status = "skipped"
    session.duration_min = None
    session.rpe = None
    db.commit()
    db.refresh(session)
    rebuild_target(db, user_id)
    return session


def add_set(db: Session, user_id: int, session_id: int, payload: dict) -> dict:
    session = db.get(FitnessSession, session_id)
    if session is None or session.user_id != user_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "训练记录不存在")
    slug = payload["exercise_slug"]
    exercise = db.scalar(select(FitnessExercise).where(FitnessExercise.slug == slug))
    if exercise is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "动作不存在，请从动作库里选择")
    set_no = payload.get("set_no") or (
        db.scalar(
            select(FitnessSetLog.id)
            .where(FitnessSetLog.session_id == session_id, FitnessSetLog.exercise_slug == slug)
            .order_by(FitnessSetLog.set_no.desc())
            .limit(1)
        )
        or 0
    ) + 1
    row = FitnessSetLog(
        session_id=session_id,
        user_id=user_id,
        exercise_slug=slug,
        exercise_name=exercise.name,
        set_no=int(set_no),
        weight_kg=payload.get("weight_kg"),
        reps=payload.get("reps"),
        rpe=payload.get("rpe"),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    history = [
        {"weight_kg": float(s.weight_kg or 0), "reps": int(s.reps or 0)}
        for s in db.scalars(
            select(FitnessSetLog)
            .where(FitnessSetLog.user_id == user_id, FitnessSetLog.exercise_slug == slug)
            .order_by(FitnessSetLog.created_at.asc(), FitnessSetLog.id.asc())
            .limit(20)
        )
    ]
    return {
        "id": row.id,
        "set_no": row.set_no,
        "exercise_name": row.exercise_name,
        "advice": engine.progression_advice(history),
    }


def session_detail(db: Session, user_id: int, session_id: int) -> dict:
    session = db.get(FitnessSession, session_id)
    if session is None or session.user_id != user_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "训练记录不存在")
    sets = db.scalars(
        select(FitnessSetLog).where(FitnessSetLog.session_id == session_id).order_by(FitnessSetLog.id)
    ).all()
    volume = sum(float(s.weight_kg or 0) * int(s.reps or 0) for s in sets)
    return {
        "id": session.id,
        "title": session.title,
        "performed_at": session.performed_at,
        "duration_min": session.duration_min,
        "rpe": session.rpe,
        "status": session.status,
        "notes": session.notes,
        "sets": [
            {
                "id": s.id,
                "exercise_slug": s.exercise_slug,
                "exercise_name": s.exercise_name,
                "set_no": s.set_no,
                "weight_kg": float(s.weight_kg) if s.weight_kg is not None else None,
                "reps": s.reps,
                "rpe": float(s.rpe) if s.rpe is not None else None,
            }
            for s in sets
        ],
        "volume_kg": round(volume),
    }


def list_sessions(db: Session, user_id: int, limit: int = 30) -> list[FitnessSession]:
    return list(
        db.scalars(
            select(FitnessSession)
            .where(FitnessSession.user_id == user_id)
            .order_by(FitnessSession.performed_at.desc(), FitnessSession.id.desc())
            .limit(limit)
        )
    )


def add_meal(db: Session, user_id: int, payload: dict) -> FitnessMeal:
    require_consent(db, user_id)
    row = FitnessMeal(
        user_id=user_id,
        eaten_on=payload.get("eaten_on") or _today(),
        meal_type=payload.get("meal_type") or "lunch",
        source=payload.get("source") or "manual",
        photo_file_id=payload.get("photo_file_id"),
        title=(payload.get("title") or "未命名餐次")[:120],
        kcal=float(payload.get("kcal") or 0),
        protein_g=float(payload.get("protein_g") or 0),
        carbs_g=float(payload.get("carbs_g") or 0),
        fat_g=float(payload.get("fat_g") or 0),
        items=payload.get("items") or [],
        note=payload.get("note"),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def day_nutrition(db: Session, user_id: int, day: date | None = None) -> dict:
    day = day or _today()
    meals = list(
        db.scalars(select(FitnessMeal).where(FitnessMeal.user_id == user_id, FitnessMeal.eaten_on == day).order_by(FitnessMeal.id))
    )
    totals = {
        "kcal": round(sum(m.kcal for m in meals)),
        "protein_g": round(sum(m.protein_g for m in meals)),
        "carbs_g": round(sum(m.carbs_g for m in meals)),
        "fat_g": round(sum(m.fat_g for m in meals)),
    }
    try:
        target = ensure_target(db, user_id, day)
        target_payload = {
            "kcal": target.kcal,
            "protein_g": target.protein_g,
            "carbs_g": target.carbs_g,
            "fat_g": target.fat_g,
            "basis": target.basis,
        }
        remaining = {
            "kcal": round(target.kcal - totals["kcal"]),
            "protein_g": round(target.protein_g - totals["protein_g"]),
        }
    except HTTPException as exc:
        # 还没记录当前体重时不能凭空造一个目标，但也不能因此阻止用户记录饮食。
        if exc.status_code != status.HTTP_400_BAD_REQUEST:
            raise
        target = None
        target_payload = None
        remaining = None
    return {
        "date": day.isoformat(),
        "meals": [
            {
                "id": m.id,
                "meal_type": m.meal_type,
                "title": m.title,
                "source": m.source,
                "kcal": m.kcal,
                "protein_g": m.protein_g,
                "carbs_g": m.carbs_g,
                "fat_g": m.fat_g,
                "items": m.items,
            }
            for m in meals
        ],
        "totals": totals,
        "target": target_payload,
        "remaining": remaining,
        "target_hint": (
            None
            if target_payload
            else "还没有当前体重记录，暂时无法生成营养目标；先记录一次体重即可自动生成。"
        ),
    }


def weekly_review(db: Session, user_id: int, week_start: date | None = None) -> dict:
    profile = require_consent(db, user_id)
    start = week_start or (_today() - timedelta(days=_today().weekday()))
    end = start + timedelta(days=6)
    sessions = db.scalars(
        select(FitnessSession).where(
            FitnessSession.user_id == user_id,
            FitnessSession.performed_at >= datetime.combine(start, datetime.min.time(), tzinfo=timezone.utc),
            FitnessSession.performed_at < datetime.combine(end + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc),
        )
    ).all()
    session_payload = []
    for s in sessions:
        sets = db.scalars(select(FitnessSetLog).where(FitnessSetLog.session_id == s.id)).all()
        session_payload.append(
            {
                "status": s.status,
                "duration_min": s.duration_min,
                "sets": [{"weight_kg": float(st.weight_kg or 0), "reps": st.reps or 0} for st in sets],
            }
        )
    meals = db.scalars(
        select(FitnessMeal).where(
            FitnessMeal.user_id == user_id, FitnessMeal.eaten_on >= start, FitnessMeal.eaten_on <= end
        )
    ).all()
    targets = db.scalars(
        select(FitnessNutritionTarget).where(
            FitnessNutritionTarget.user_id == user_id,
            FitnessNutritionTarget.target_date >= start,
            FitnessNutritionTarget.target_date <= end,
        )
    ).all()
    measurements = list(
        db.scalars(
            select(FitnessMeasurement)
            .where(FitnessMeasurement.user_id == user_id, FitnessMeasurement.measured_at >= start, FitnessMeasurement.measured_at <= end)
            .order_by(FitnessMeasurement.measured_at)
        )
    )
    return engine.weekly_review(
        week_start=start,
        sessions=session_payload,
        meals=[{"eaten_on": m.eaten_on.isoformat(), "kcal": m.kcal} for m in meals],
        targets=[{"target_date": t.target_date.isoformat(), "kcal": t.kcal} for t in targets],
        measurements=[{"weight_kg": float(m.weight_kg) if m.weight_kg is not None else None} for m in measurements],
        goal=profile.goal,
    )


def export_bundle(db: Session, user_id: int) -> dict:
    profile = get_profile(db, user_id)
    measurements = list_measurements(db, user_id, limit=2000)
    sessions = list_sessions(db, user_id, limit=2000)
    meals = list(
        db.scalars(select(FitnessMeal).where(FitnessMeal.user_id == user_id).order_by(FitnessMeal.eaten_on.desc()).limit(5000))
    )
    return {
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "profile": None
        if profile is None
        else {
            "height_cm": float(profile.height_cm) if profile.height_cm else None,
            "birth_year": profile.birth_year,
            "sex": profile.sex,
            "activity_level": profile.activity_level,
            "goal": profile.goal,
            "target_weight_kg": float(profile.target_weight_kg) if profile.target_weight_kg else None,
            "weekly_training_days": profile.weekly_training_days,
            "consent_health": profile.consent_health,
        },
        "measurements": [
            {
                "measured_at": m.measured_at.isoformat(),
                "weight_kg": float(m.weight_kg) if m.weight_kg is not None else None,
                "body_fat_pct": float(m.body_fat_pct) if m.body_fat_pct is not None else None,
                "waist_cm": float(m.waist_cm) if m.waist_cm is not None else None,
                "chest_cm": float(m.chest_cm) if m.chest_cm is not None else None,
                "hip_cm": float(m.hip_cm) if m.hip_cm is not None else None,
            }
            for m in measurements
        ],
        "sessions": [session_detail(db, user_id, s.id) for s in sessions],
        "meals": [
            {
                "eaten_on": m.eaten_on.isoformat(),
                "meal_type": m.meal_type,
                "title": m.title,
                "kcal": m.kcal,
                "protein_g": m.protein_g,
                "carbs_g": m.carbs_g,
                "fat_g": m.fat_g,
            }
            for m in meals
        ],
        "note": "以上为你在 YAN FITNESS 保存的全部健身与饮食数据，导出内容仅此一份，不含其他用户数据。",
    }


def delete_all(db: Session, user_id: int, confirm: str) -> dict:
    if (confirm or "").strip() != DELETED_CONFIRM:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"请输入确认口令「{DELETED_CONFIRM}」")
    counts = {}
    for model, name in (
        (FitnessSetLog, "sets"),
        (FitnessSession, "sessions"),
        (FitnessMeal, "meals"),
        (FitnessNutritionTarget, "targets"),
        (FitnessMeasurement, "measurements"),
        (FitnessPlan, "plans"),
        (FitnessProfile, "profile"),
    ):
        result = db.execute(delete(model).where(model.user_id == user_id))
        counts[name] = result.rowcount or 0
    db.commit()
    return {"ok": True, "deleted": counts, "message": "健身与饮食数据已删除，账号与其他 YAN AI 数据不受影响。"}


# ---------- 食物营养估算（真实计算，不伪造识别结果） ----------

_FOOD_INDEX = {f["slug"]: f for f in FOODS}


def food_catalog() -> list[dict]:
    return FOODS


def estimate_meal(items: list[dict]) -> dict:
    """按本地食物库与用户确认的份量做营养估算：拿不到条目就明确报错，不猜。"""
    if not items:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "请至少选择一个食物并填写份量（克）。")
    unknown = [i.get("slug") for i in items if i.get("slug") not in _FOOD_INDEX]
    if unknown:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "以下食物不在内置食物库里，无法估算：" + "、".join(str(u) for u in unknown) + "。可以改用「手动填写」记录。",
        )
    totals = {"kcal": 0.0, "protein_g": 0.0, "carbs_g": 0.0, "fat_g": 0.0}
    detail = []
    for item in items:
        grams = float(item.get("grams") or 0)
        if grams <= 0 or grams > 3000:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "份量需在 1-3000 克之间。")
        food = _FOOD_INDEX[item["slug"]]
        ratio = grams / 100
        row = {
            "slug": food["slug"],
            "name": food["name"],
            "grams": grams,
            "kcal": round(food["kcal"] * ratio, 1),
            "protein_g": round(food["protein_g"] * ratio, 1),
            "carbs_g": round(food["carbs_g"] * ratio, 1),
            "fat_g": round(food["fat_g"] * ratio, 1),
        }
        for key in totals:
            totals[key] += row[key]
        detail.append(row)
    return {
        "items": detail,
        "totals": {k: round(v, 1) for k, v in totals.items()},
        "disclaimer": "数值基于内置食物库按份量折算，属于估算；包装食品以外包装标注为准。",
    }


# ---------- 与 YAN AI 的安全互通 ----------


def _hash_token(raw: str) -> str:
    return hmac.new(settings.secret_key.encode(), raw.encode(), hashlib.sha256).hexdigest()


def issue_share_token(db: Session, user_id: int, label: str | None) -> dict:
    require_consent(db, user_id)
    raw = secrets.token_urlsafe(32)
    row = FitnessShareToken(
        user_id=user_id,
        label=(label or "YAN AI 只读共享")[:48],
        token_hash=_hash_token(raw),
        scope="summary",
    )
    db.add(row)
    db.commit()
    return {
        "token": raw,
        "label": row.label,
        "scope": row.scope,
        "message": "请把这串令牌填到 YAN AI 的健身数据连接里；它只能读取汇总数据，不能改也不能删。",
    }


def list_share_tokens(db: Session, user_id: int) -> list[dict]:
    rows = db.scalars(
        select(FitnessShareToken).where(FitnessShareToken.user_id == user_id).order_by(FitnessShareToken.id.desc())
    ).all()
    return [
        {
            "id": r.id,
            "label": r.label,
            "scope": r.scope,
            "created_at": r.created_at,
            "last_used_at": r.last_used_at,
            "revoked": r.revoked_at is not None,
        }
        for r in rows
    ]


def revoke_share_token(db: Session, user_id: int, token_id: int) -> dict:
    row = db.get(FitnessShareToken, token_id)
    if row is None or row.user_id != user_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "令牌不存在")
    row.revoked_at = datetime.now(timezone.utc)
    db.commit()
    return {"ok": True, "message": "已撤销，YAN AI 之后无法再读取。"}


def interop_summary(db: Session, raw_token: str) -> dict:
    """外部系统只读汇总：不含聊天内容、不含邮箱，只给训练与营养的关键数字。"""
    row = db.scalar(select(FitnessShareToken).where(FitnessShareToken.token_hash == _hash_token(raw_token or "")))
    if row is None or row.revoked_at is not None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "令牌无效或已被撤销")
    row.last_used_at = datetime.now(timezone.utc)
    db.commit()
    profile = get_profile(db, row.user_id)
    if profile is None or not profile.consent_health:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "用户尚未授权共享健康数据")
    weight = latest_weight(db, row.user_id, profile)
    review = weekly_review(db, row.user_id)
    return {
        "user_scope": "只读汇总",
        "goal": profile.goal,
        "latest_weight_kg": weight,
        "weekly": review,
        "disclaimer": "数据由用户主动授权共享；仅用于生成训练与饮食建议，不用于诊断。",
    }


APPLE_HEALTH_TYPES = {
    "HKQuantityTypeIdentifierBodyMass": ("weight_kg", "kg"),
    "HKQuantityTypeIdentifierBodyFatPercentage": ("body_fat_pct", "%"),
    "HKQuantityTypeIdentifierStepCount": ("steps", "count"),
    "HKQuantityTypeIdentifierActiveEnergyBurned": ("active_energy_kcal", "kcal"),
    "HKQuantityTypeIdentifierAppleExerciseTime": ("exercise_min", "min"),
}

_HEALTH_DATE_FORMATS = ("%Y-%m-%d %H:%M:%S %z", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S%z")


def _parse_health_time(raw: str) -> datetime | None:
    text = (raw or "").strip()
    for fmt in _HEALTH_DATE_FORMATS:
        try:
            parsed = datetime.strptime(text, fmt)
        except ValueError:
            continue
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed
    return None


def _open_health_xml(content: bytes):
    """Apple 健康导出可能是 export.zip，也可能是单个 export.xml。"""
    if content[:2] == b"PK":
        import io
        import zipfile

        try:
            archive = zipfile.ZipFile(io.BytesIO(content))
        except zipfile.BadZipFile as exc:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "压缩包损坏，请重新从 Apple 健康导出。") from exc
        names = [n for n in archive.namelist() if n.lower().endswith(".xml")]
        target = next((n for n in names if n.endswith("apple_health_export/export.xml")), None)
        target = target or next((n for n in names if n.endswith("export.xml")), None) or (names[0] if names else None)
        if target is None:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "压缩包里没有找到 export.xml。")
        return archive.open(target)
    return io.BytesIO(content)


def import_apple_health(db: Session, user_id: int, content: bytes, filename: str = "") -> dict:
    """导入 Apple 健康导出文件：只读所需样本，按外部 ID 去重，体重同时写进测量记录。"""
    import io
    import xml.etree.ElementTree as ET

    profile = require_consent(db, user_id)
    limit = settings.fitness_health_import_max_mb * 1024 * 1024
    if not content:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "文件是空的。")
    if len(content) > limit:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, f"文件超过 {settings.fitness_health_import_max_mb}MB。")

    stream = _open_health_xml(content) if content[:2] == b"PK" else io.BytesIO(content)
    counts: dict[str, int] = {}
    imported = 0
    skipped = 0
    measurements_created = 0
    existing = set(
        db.scalars(
            select(FitnessHealthSample.external_id).where(FitnessHealthSample.user_id == user_id)
        ).all()
    )
    weight_days: set[date] = set()
    try:
        for _event, elem in ET.iterparse(stream, events=("end",)):
            if elem.tag != "Record":
                continue
            raw_type = elem.attrib.get("type", "")
            mapped = APPLE_HEALTH_TYPES.get(raw_type)
            if mapped is None:
                elem.clear()
                continue
            sample_type, unit = mapped
            try:
                value = float(elem.attrib.get("value", ""))
            except ValueError:
                elem.clear()
                continue
            start_at = _parse_health_time(elem.attrib.get("startDate", ""))
            if start_at is None:
                elem.clear()
                continue
            external_id = elem.attrib.get("uuid") or f"{raw_type}:{elem.attrib.get('startDate','')}:{value}"
            external_id = external_id[:80]
            if external_id in existing:
                skipped += 1
                elem.clear()
                continue
            db.add(
                FitnessHealthSample(
                    user_id=user_id,
                    source="apple_health",
                    sample_type=sample_type,
                    start_at=start_at,
                    value=value,
                    unit=elem.attrib.get("unit", unit) or unit,
                    external_id=external_id,
                )
            )
            existing.add(external_id)
            counts[sample_type] = counts.get(sample_type, 0) + 1
            imported += 1
            if sample_type == "weight_kg" and 20 <= value <= 400:
                day = start_at.date()
                if day not in weight_days:
                    already = db.scalar(
                        select(FitnessMeasurement.id).where(
                            FitnessMeasurement.user_id == user_id,
                            FitnessMeasurement.weight_kg.is_not(None),
                            FitnessMeasurement.measured_at >= datetime.combine(day, datetime.min.time(), tzinfo=timezone.utc),
                            FitnessMeasurement.measured_at < datetime.combine(day + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc),
                        )
                    )
                    if already is None:
                        db.add(
                            FitnessMeasurement(
                                user_id=user_id,
                                weight_kg=value,
                                measured_at=start_at,
                                note="Apple 健康导入",
                            )
                        )
                        measurements_created += 1
                weight_days.add(day)
            elem.clear()
    except ET.ParseError as exc:
        db.rollback()
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "XML 解析失败，文件可能不完整。") from exc
    db.commit()
    if imported:
        rebuild_target(db, user_id)
    return {
        "source": "apple_health",
        "filename": filename[:120],
        "imported": imported,
        "skipped_duplicated": skipped,
        "by_type": counts,
        "measurements_created": measurements_created,
        "note": "只导入了体重、体脂、步数、活动能量、运动时长；其它健康数据没有读取。",
    }


def list_health_samples(db: Session, user_id: int, limit: int = 200) -> list[FitnessHealthSample]:
    return list(
        db.scalars(
            select(FitnessHealthSample)
            .where(FitnessHealthSample.user_id == user_id)
            .order_by(FitnessHealthSample.start_at.desc())
            .limit(min(max(limit, 1), 500))
        )
    )


def delete_health_samples(db: Session, user_id: int) -> int:
    result = db.execute(delete(FitnessHealthSample).where(FitnessHealthSample.user_id == user_id))
    db.commit()
    return int(result.rowcount or 0)
