"""phase8 devices: 配对码、设备、任务队列（设备任务中心）

Revision ID: f8a3d1c2b5e7
Revises: d7e2a1b9c4f3
"""

import sqlalchemy as sa
from alembic import op

revision = "f8a3d1c2b5e7"
down_revision = "d7e2a1b9c4f3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "device_pair_codes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("code_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_device_pair_codes_user_created", "device_pair_codes", ["user_id", "created_at"])
    op.create_index("ux_device_pair_codes_hash", "device_pair_codes", ["code_hash"], unique=True)

    op.create_table(
        "device_agents",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("platform", sa.String(length=32), nullable=True),
        sa.Column("agent_version", sa.String(length=32), nullable=True),
        sa.Column("capabilities", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_device_agents_user", "device_agents", ["user_id", "revoked_at"])
    op.create_index("ux_device_agents_token", "device_agents", ["token_hash"], unique=True)

    op.create_table(
        "device_tasks",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("task_uid", sa.String(length=32), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("device_id", sa.Integer(), sa.ForeignKey("device_agents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False, server_default=""),
        sa.Column("payload", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("risk", sa.String(length=8), nullable=False, server_default="read"),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="queued"),
        sa.Column("result", sa.Text(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("exit_code", sa.Integer(), nullable=True),
        sa.Column("approval_note", sa.String(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("queued_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_device_tasks_user_created", "device_tasks", ["user_id", "created_at"])
    op.create_index("ix_device_tasks_device_status", "device_tasks", ["device_id", "status"])
    op.create_index("ux_device_tasks_uid", "device_tasks", ["task_uid"], unique=True)


def downgrade() -> None:
    op.drop_table("device_tasks")
    op.drop_table("device_agents")
    op.drop_table("device_pair_codes")
