"""YAN FITNESS 数据模型：健身与饮食共用一套账号、身体档案与数据中心。

设计原则：
* 全部表以 `fitness_` 前缀独立命名，和盐AI 主平台其他表解耦，但共用 `users.id` 作为唯一账号；
* 健康数据属于敏感数据：写入前必须有用户明确授权（`FitnessProfile.consent_health`）；
* 训练与营养共用一份"每日目标"（`FitnessNutritionTarget`），训练量变化会反过来调整当天营养目标；
* 与 YAN AI 的互通只通过用户主动签发的只读令牌（`FitnessShareToken`），默认不开放。
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    func,
    text as sa_text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class FitnessProfile(Base):
    __tablename__ = "fitness_profiles"
    __table_args__ = (
        CheckConstraint("sex IN ('male', 'female', 'other')", name="ck_fitness_profiles_sex"),
        CheckConstraint(
            "goal IN ('lose_fat', 'maintain', 'build_muscle')", name="ck_fitness_profiles_goal"
        ),
        CheckConstraint(
            "activity_level IN ('sedentary', 'light', 'moderate', 'high')",
            name="ck_fitness_profiles_activity",
        ),
    )

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    height_cm: Mapped[float | None] = mapped_column(Numeric(5, 1), nullable=True)
    birth_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sex: Mapped[str] = mapped_column(String(8), nullable=False, default="other")
    activity_level: Mapped[str] = mapped_column(String(12), nullable=False, default="light")
    goal: Mapped[str] = mapped_column(String(16), nullable=False, default="maintain")
    target_weight_kg: Mapped[float | None] = mapped_column(Numeric(5, 1), nullable=True)
    weekly_training_days: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    dietary_preference: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # 健康数据授权：没有这张"同意"就不允许写入体重体脂等敏感数据
    consent_health: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=sa_text("false")
    )
    consent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class FitnessMeasurement(Base):
    __tablename__ = "fitness_measurements"
    __table_args__ = (Index("ix_fitness_measurements_user_date", "user_id", "measured_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    measured_at: Mapped[date] = mapped_column(Date, nullable=False)
    weight_kg: Mapped[float | None] = mapped_column(Numeric(5, 1), nullable=True)
    body_fat_pct: Mapped[float | None] = mapped_column(Numeric(4, 1), nullable=True)
    waist_cm: Mapped[float | None] = mapped_column(Numeric(5, 1), nullable=True)
    chest_cm: Mapped[float | None] = mapped_column(Numeric(5, 1), nullable=True)
    hip_cm: Mapped[float | None] = mapped_column(Numeric(5, 1), nullable=True)
    arm_cm: Mapped[float | None] = mapped_column(Numeric(5, 1), nullable=True)
    thigh_cm: Mapped[float | None] = mapped_column(Numeric(5, 1), nullable=True)
    note: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class FitnessExercise(Base):
    """内置动作库：中文名、目标肌群、器械、要点与常见错误（不依赖任何外部付费素材）。"""

    __tablename__ = "fitness_exercises"

    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(48), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    muscle_group: Mapped[str] = mapped_column(String(24), nullable=False)
    equipment: Mapped[str] = mapped_column(String(24), nullable=False, default="自重")
    difficulty: Mapped[int] = mapped_column(Integer, nullable=False, default=1)  # 1 入门 2 进阶 3 高级
    instructions: Mapped[str] = mapped_column(Text, nullable=False)
    common_mistakes: Mapped[str | None] = mapped_column(Text, nullable=True)
    video_url: Mapped[str | None] = mapped_column(String(255), nullable=True)
    is_builtin: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class FitnessPlan(Base):
    __tablename__ = "fitness_plans"
    __table_args__ = (Index("ix_fitness_plans_user_active", "user_id", "is_active"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False, default="我的训练计划")
    goal: Mapped[str] = mapped_column(String(16), nullable=False, default="maintain")
    days_per_week: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    # [{"day_index":1,"title":"上肢推","focus":"胸/肩/三头","exercises":[{"slug":..,"name":..,"sets":3,"reps":"8-12"}]}]
    days: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class FitnessSession(Base):
    __tablename__ = "fitness_sessions"
    __table_args__ = (Index("ix_fitness_sessions_user_time", "user_id", "performed_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    plan_id: Mapped[int | None] = mapped_column(ForeignKey("fitness_plans.id", ondelete="SET NULL"), nullable=True)
    day_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    title: Mapped[str] = mapped_column(String(64), nullable=False, default="训练")
    performed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    duration_min: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rpe: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 主观强度 1-10
    notes: Mapped[str | None] = mapped_column(String(300), nullable=True)
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="done")  # done/skipped
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class FitnessSetLog(Base):
    __tablename__ = "fitness_set_logs"
    __table_args__ = (Index("ix_fitness_set_logs_session", "session_id", "exercise_slug"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(
        ForeignKey("fitness_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    exercise_slug: Mapped[str] = mapped_column(String(48), nullable=False)
    exercise_name: Mapped[str] = mapped_column(String(64), nullable=False)
    set_no: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    weight_kg: Mapped[float | None] = mapped_column(Numeric(6, 2), nullable=True)
    reps: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rpe: Mapped[float | None] = mapped_column(Numeric(3, 1), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class FitnessMeal(Base):
    __tablename__ = "fitness_meals"
    __table_args__ = (Index("ix_fitness_meals_user_date", "user_id", "eaten_on"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    eaten_on: Mapped[date] = mapped_column(Date, nullable=False)
    meal_type: Mapped[str] = mapped_column(String(12), nullable=False, default="lunch")  # breakfast/lunch/dinner/snack
    source: Mapped[str] = mapped_column(String(12), nullable=False, default="manual")  # manual/photo
    photo_file_id: Mapped[int | None] = mapped_column(
        ForeignKey("knowledge_files.id", ondelete="SET NULL"), nullable=True
    )
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    kcal: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    protein_g: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    carbs_g: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    fat_g: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    items: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    note: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class FitnessNutritionTarget(Base):
    __tablename__ = "fitness_nutrition_targets"
    __table_args__ = (Index("ux_fitness_targets_user_date", "user_id", "target_date", unique=True),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    target_date: Mapped[date] = mapped_column(Date, nullable=False)
    kcal: Mapped[float] = mapped_column(Float, nullable=False)
    protein_g: Mapped[float] = mapped_column(Float, nullable=False)
    carbs_g: Mapped[float] = mapped_column(Float, nullable=False)
    fat_g: Mapped[float] = mapped_column(Float, nullable=False)
    basis: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class FitnessShareToken(Base):
    """给 YAN AI 主平台等外部系统的只读互通令牌：用户主动签发、可随时撤销。"""

    __tablename__ = "fitness_share_tokens"
    __table_args__ = (Index("ux_fitness_share_token_hash", "token_hash", unique=True),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    label: Mapped[str] = mapped_column(String(48), nullable=False, default="YAN AI 只读共享")
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    scope: Mapped[str] = mapped_column(String(64), nullable=False, default="summary")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class FitnessHealthSample(Base):
    """外部健康数据（Apple 健康等）导入的原始样本：按 external_id 去重，只做只读汇总用途。"""

    __tablename__ = "fitness_health_samples"
    __table_args__ = (
        Index("ux_fitness_health_sample_ext", "user_id", "external_id", unique=True),
        Index("ix_fitness_health_sample_user_time", "user_id", "start_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    source: Mapped[str] = mapped_column(String(24), nullable=False, default="apple_health")
    sample_type: Mapped[str] = mapped_column(String(48), nullable=False)
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    value: Mapped[float] = mapped_column(Float, nullable=False)
    unit: Mapped[str] = mapped_column(String(16), nullable=False)
    external_id: Mapped[str] = mapped_column(String(80), nullable=False)
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
