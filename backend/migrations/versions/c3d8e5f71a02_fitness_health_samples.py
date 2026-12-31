"""YAN FITNESS：外部健康数据样本表（Apple 健康导出导入）

* 只存用户授权后导入的体重/体脂/步数/活动能量/运动时长样本；
* 以 (user_id, external_id) 唯一约束保证重复导入不产生重复记录。

Revision ID: c3d8e5f71a02
Revises: b7f1c9d24e60
"""

from alembic import op
import sqlalchemy as sa

revision = "c3d8e5f71a02"
down_revision = "b7f1c9d24e60"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "fitness_health_samples",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("source", sa.String(24), nullable=False, server_default="apple_health"),
        sa.Column("sample_type", sa.String(48), nullable=False),
        sa.Column("start_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("value", sa.Float(), nullable=False),
        sa.Column("unit", sa.String(16), nullable=False),
        sa.Column("external_id", sa.String(80), nullable=False),
        sa.Column(
            "imported_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index(
        "ux_fitness_health_sample_ext",
        "fitness_health_samples",
        ["user_id", "external_id"],
        unique=True,
    )
    op.create_index(
        "ix_fitness_health_sample_user_time",
        "fitness_health_samples",
        ["user_id", "start_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_fitness_health_sample_user_time", table_name="fitness_health_samples")
    op.drop_index("ux_fitness_health_sample_ext", table_name="fitness_health_samples")
    op.drop_table("fitness_health_samples")
