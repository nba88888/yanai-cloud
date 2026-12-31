"""第十四阶段：访客身份 + 邮箱验证码/登录链接（在既有认证体系上扩展，不新建账号系统）

Revision ID: b3f7c2d81e4a
Revises: a1c9e7f20b31

变更要点：
* users.email / users.password_hash 允许为空（访客没有邮箱、没有密码），
  唯一约束保留：PostgreSQL 允许多行 NULL，不影响正式账号唯一性。
* users.is_guest 标记访客，访客升级正式账号时原地更新同一行，
  聊天、记忆、文件、设备等外键全部指向同一个 user_id，因此升级天然不丢数据。
* 新增 email_login_codes / email_magic_links 两张表，只存哈希，不存明文验证码/链接令牌。
"""

import sqlalchemy as sa
from alembic import op

revision = "b3f7c2d81e4a"
down_revision = "a1c9e7f20b31"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("users", "email", existing_type=sa.String(length=255), nullable=True)
    op.alter_column("users", "password_hash", existing_type=sa.String(length=255), nullable=True)
    op.add_column(
        "users",
        sa.Column("is_guest", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_index("ix_users_is_guest_created", "users", ["is_guest", "created_at"])

    op.create_table(
        "email_login_codes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("code_hash", sa.String(length=64), nullable=False),
        sa.Column("purpose", sa.String(length=16), nullable=False, server_default="login"),
        sa.Column("attempts", sa.SmallInteger(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("purpose IN ('login', 'upgrade')", name="ck_email_login_codes_purpose"),
        sa.CheckConstraint("attempts >= 0", name="ck_email_login_codes_attempts"),
    )
    op.create_index("ix_email_login_codes_email_created", "email_login_codes", ["email", "created_at"])
    op.create_index("ix_email_login_codes_expires", "email_login_codes", ["expires_at"])

    op.create_table(
        "email_magic_links",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ux_email_magic_links_token_hash", "email_magic_links", ["token_hash"], unique=True)
    op.create_index("ix_email_magic_links_email_created", "email_magic_links", ["email", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_email_magic_links_email_created", table_name="email_magic_links")
    op.drop_index("ux_email_magic_links_token_hash", table_name="email_magic_links")
    op.drop_table("email_magic_links")
    op.drop_index("ix_email_login_codes_expires", table_name="email_login_codes")
    op.drop_index("ix_email_login_codes_email_created", table_name="email_login_codes")
    op.drop_table("email_login_codes")
    op.drop_index("ix_users_is_guest_created", table_name="users")
    op.drop_column("users", "is_guest")
    # 回滚前先把访客行清理掉，否则 email/password_hash 的 NOT NULL 无法恢复
    op.execute("DELETE FROM users WHERE email IS NULL OR password_hash IS NULL")
    op.alter_column("users", "password_hash", existing_type=sa.String(length=255), nullable=False)
    op.alter_column("users", "email", existing_type=sa.String(length=255), nullable=False)
