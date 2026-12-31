"""第十五阶段：匿名身份跨设备迁移数据表

Revision ID: d5e1b7c94a27
Revises: c4d9a6b52e18
"""

from alembic import op
import sqlalchemy as sa

revision = "d5e1b7c94a27"
down_revision = "c4d9a6b52e18"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "device_transfer_requests",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("code_hash", sa.String(length=64), nullable=False),
        sa.Column("claim_hash", sa.String(length=64), nullable=False),
        sa.Column("device_name", sa.String(length=64), nullable=False, server_default="新设备"),
        sa.Column("platform", sa.String(length=16), nullable=False, server_default="unknown"),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="pending"),
        sa.Column("approved_by_user_id", sa.Integer(), nullable=True),
        sa.Column("session_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["approved_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["session_id"], ["user_sessions.id"], ondelete="SET NULL"),
    )
    op.create_index("ux_device_transfer_code_hash", "device_transfer_requests", ["code_hash"], unique=True)
    op.create_index(
        "ix_device_transfer_status_created", "device_transfer_requests", ["status", "created_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_device_transfer_status_created", table_name="device_transfer_requests")
    op.drop_index("ux_device_transfer_code_hash", table_name="device_transfer_requests")
    op.drop_table("device_transfer_requests")
