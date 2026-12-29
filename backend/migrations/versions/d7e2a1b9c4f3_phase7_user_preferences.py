"""phase7 user preferences（主题与壁纸）

Revision ID: d7e2a1b9c4f3
Revises: c6d1f0a6e5b1
"""

import sqlalchemy as sa
from alembic import op

revision = "d7e2a1b9c4f3"
down_revision = "c6d1f0a6e5b1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "user_preferences",
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("theme", sa.String(length=32), nullable=False, server_default="deep-space"),
        sa.Column("wallpaper", sa.String(length=32), nullable=False, server_default="nebula"),
        sa.Column("custom_wallpaper", sa.String(length=120), nullable=True),
        sa.Column("brightness", sa.Integer(), nullable=False, server_default="100"),
        sa.Column("blur", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("transparency", sa.Integer(), nullable=False, server_default="30"),
        sa.Column("sidebar_collapsed", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("user_preferences")
