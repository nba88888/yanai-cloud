"""第十五阶段（第三轮）：设备迁移安全加固

* 迁移申请增加认领错误计数与批准尝试计数（防暴力猜测、可锁定）；
* 无结构变更，仅两列 + 无需回填（默认 0）。

Revision ID: e7b3c05d18f4
Revises: d5e1b7c94a27
"""

from alembic import op
import sqlalchemy as sa

revision = "e7b3c05d18f4"
down_revision = "d5e1b7c94a27"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "device_transfer_requests",
        sa.Column("claim_attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
    )
    op.add_column(
        "device_transfer_requests",
        sa.Column("approve_attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
    )


def downgrade() -> None:
    op.drop_column("device_transfer_requests", "approve_attempts")
    op.drop_column("device_transfer_requests", "claim_attempts")
