"""phase8 设备任务中心加固：执行次数、超时截止、令牌轮换时间

Revision ID: a7c4e1b9d2f6
Revises: f8a3d1c2b5e7
Create Date: 2026-12-31 01:20:00.000000
"""

import sqlalchemy as sa
from alembic import op

revision = "a7c4e1b9d2f6"
down_revision = "f8a3d1c2b5e7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # risk 从 read/write 两级扩到 read/write/destructive
    op.alter_column(
        "device_tasks",
        "risk",
        existing_type=sa.String(length=8),
        type_=sa.String(length=16),
        existing_nullable=False,
    )
    op.add_column(
        "device_tasks",
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "device_tasks",
        sa.Column("deadline_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_device_tasks_running_deadline",
        "device_tasks",
        ["status", "deadline_at"],
        unique=False,
    )
    op.add_column(
        "device_agents",
        sa.Column("token_rotated_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("device_agents", "token_rotated_at")
    op.drop_index("ix_device_tasks_running_deadline", table_name="device_tasks")
    op.drop_column("device_tasks", "deadline_at")
    op.drop_column("device_tasks", "attempts")
    op.alter_column(
        "device_tasks",
        "risk",
        existing_type=sa.String(length=16),
        type_=sa.String(length=8),
        existing_nullable=False,
    )
