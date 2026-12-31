"""YAN FITNESS：健身与饮食统一数据中心的 9 张表 + 内置动作库灌库

* 全部表使用 fitness_ 前缀，与盐AI 其他表解耦，仅共用 users.id；
* 健康数据写入需要 fitness_profiles.consent_health 授权（业务层校验）；
* 动作库来自 app/fitness/library.py 的自有整理内容，不使用外部付费素材。

Revision ID: b7f1c9d24e60
Revises: e7b3c05d18f4
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "b7f1c9d24e60"
down_revision = "e7b3c05d18f4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "fitness_profiles",
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("height_cm", sa.Numeric(5, 1), nullable=True),
        sa.Column("birth_year", sa.Integer(), nullable=True),
        sa.Column("sex", sa.String(8), nullable=False, server_default="other"),
        sa.Column("activity_level", sa.String(12), nullable=False, server_default="light"),
        sa.Column("goal", sa.String(16), nullable=False, server_default="maintain"),
        sa.Column("target_weight_kg", sa.Numeric(5, 1), nullable=True),
        sa.Column("weekly_training_days", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("dietary_preference", sa.String(32), nullable=True),
        sa.Column("consent_health", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("consent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("sex IN ('male', 'female', 'other')", name="ck_fitness_profiles_sex"),
        sa.CheckConstraint("goal IN ('lose_fat', 'maintain', 'build_muscle')", name="ck_fitness_profiles_goal"),
        sa.CheckConstraint(
            "activity_level IN ('sedentary', 'light', 'moderate', 'high')",
            name="ck_fitness_profiles_activity",
        ),
    )

    op.create_table(
        "fitness_exercises",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("slug", sa.String(48), nullable=False, unique=True),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("muscle_group", sa.String(24), nullable=False),
        sa.Column("equipment", sa.String(24), nullable=False, server_default="自重"),
        sa.Column("difficulty", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("instructions", sa.Text(), nullable=False),
        sa.Column("common_mistakes", sa.Text(), nullable=True),
        sa.Column("video_url", sa.String(255), nullable=True),
        sa.Column("is_builtin", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )

    op.create_table(
        "fitness_measurements",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("measured_at", sa.Date(), nullable=False),
        sa.Column("weight_kg", sa.Numeric(5, 1), nullable=True),
        sa.Column("body_fat_pct", sa.Numeric(4, 1), nullable=True),
        sa.Column("waist_cm", sa.Numeric(5, 1), nullable=True),
        sa.Column("chest_cm", sa.Numeric(5, 1), nullable=True),
        sa.Column("hip_cm", sa.Numeric(5, 1), nullable=True),
        sa.Column("arm_cm", sa.Numeric(5, 1), nullable=True),
        sa.Column("thigh_cm", sa.Numeric(5, 1), nullable=True),
        sa.Column("note", sa.String(200), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_fitness_measurements_user_date", "fitness_measurements", ["user_id", "measured_at"])

    op.create_table(
        "fitness_plans",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("name", sa.String(64), nullable=False, server_default="我的训练计划"),
        sa.Column("goal", sa.String(16), nullable=False, server_default="maintain"),
        sa.Column("days_per_week", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("days", postgresql.JSONB(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_fitness_plans_user_active", "fitness_plans", ["user_id", "is_active"])

    op.create_table(
        "fitness_sessions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("plan_id", sa.Integer(), sa.ForeignKey("fitness_plans.id", ondelete="SET NULL"), nullable=True),
        sa.Column("day_index", sa.Integer(), nullable=True),
        sa.Column("title", sa.String(64), nullable=False, server_default="训练"),
        sa.Column("performed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("duration_min", sa.Integer(), nullable=True),
        sa.Column("rpe", sa.Integer(), nullable=True),
        sa.Column("notes", sa.String(300), nullable=True),
        sa.Column("status", sa.String(12), nullable=False, server_default="done"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_fitness_sessions_user_time", "fitness_sessions", ["user_id", "performed_at"])

    op.create_table(
        "fitness_set_logs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "session_id", sa.Integer(), sa.ForeignKey("fitness_sessions.id", ondelete="CASCADE"), nullable=False, index=True
        ),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("exercise_slug", sa.String(48), nullable=False),
        sa.Column("exercise_name", sa.String(64), nullable=False),
        sa.Column("set_no", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("weight_kg", sa.Numeric(6, 2), nullable=True),
        sa.Column("reps", sa.Integer(), nullable=True),
        sa.Column("rpe", sa.Numeric(3, 1), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_fitness_set_logs_session", "fitness_set_logs", ["session_id", "exercise_slug"])

    op.create_table(
        "fitness_meals",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("eaten_on", sa.Date(), nullable=False),
        sa.Column("meal_type", sa.String(12), nullable=False, server_default="lunch"),
        sa.Column("source", sa.String(12), nullable=False, server_default="manual"),
        sa.Column("photo_file_id", sa.Integer(), sa.ForeignKey("knowledge_files.id", ondelete="SET NULL"), nullable=True),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column("kcal", sa.Float(), nullable=False, server_default="0"),
        sa.Column("protein_g", sa.Float(), nullable=False, server_default="0"),
        sa.Column("carbs_g", sa.Float(), nullable=False, server_default="0"),
        sa.Column("fat_g", sa.Float(), nullable=False, server_default="0"),
        sa.Column("items", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("note", sa.String(200), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_fitness_meals_user_date", "fitness_meals", ["user_id", "eaten_on"])

    op.create_table(
        "fitness_nutrition_targets",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("target_date", sa.Date(), nullable=False),
        sa.Column("kcal", sa.Float(), nullable=False),
        sa.Column("protein_g", sa.Float(), nullable=False),
        sa.Column("carbs_g", sa.Float(), nullable=False),
        sa.Column("fat_g", sa.Float(), nullable=False),
        sa.Column("basis", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index(
        "ux_fitness_targets_user_date", "fitness_nutrition_targets", ["user_id", "target_date"], unique=True
    )

    op.create_table(
        "fitness_share_tokens",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("label", sa.String(48), nullable=False, server_default="YAN AI 只读共享"),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("scope", sa.String(64), nullable=False, server_default="summary"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ux_fitness_share_token_hash", "fitness_share_tokens", ["token_hash"], unique=True)

    # 灌入内置动作库（幂等：按 slug 冲突则跳过）
    from app.fitness.library import EXERCISES

    exercises = sa.table(
        "fitness_exercises",
        sa.column("slug", sa.String),
        sa.column("name", sa.String),
        sa.column("muscle_group", sa.String),
        sa.column("equipment", sa.String),
        sa.column("difficulty", sa.Integer),
        sa.column("instructions", sa.Text),
        sa.column("common_mistakes", sa.Text),
        sa.column("video_url", sa.String),
        sa.column("is_builtin", sa.Boolean),
    )
    rows = [{**item, "is_builtin": True, "video_url": item.get("video_url")} for item in EXERCISES]
    if rows:
        stmt = postgresql.insert(exercises).values(rows).on_conflict_do_nothing(index_elements=["slug"])
        op.get_bind().execute(stmt)


def downgrade() -> None:
    op.drop_table("fitness_share_tokens")
    op.drop_table("fitness_nutrition_targets")
    op.drop_table("fitness_meals")
    op.drop_table("fitness_set_logs")
    op.drop_table("fitness_sessions")
    op.drop_table("fitness_plans")
    op.drop_table("fitness_measurements")
    op.drop_table("fitness_exercises")
    op.drop_table("fitness_profiles")
