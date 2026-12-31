"""第十五阶段：创始人（唯一超级管理员）角色与服务权限地基

* users.role：'user' / 'admin' / 'founder'，默认 'user'；
* 只给角色一个字段，不硬编码任何账号或密码，创始人通过一次性初始化接口获得角色；
* 其他管理员只是 'admin'，权限永远低于 'founder'，且由创始人授予/撤销。

Revision ID: c4d9a6b52e18
Revises: b3f7c2d81e4a
"""

from alembic import op
import sqlalchemy as sa

revision = "c4d9a6b52e18"
down_revision = "b3f7c2d81e4a"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("role", sa.String(length=16), nullable=False, server_default=sa.text("'user'")),
    )
    op.create_check_constraint(
        "ck_users_role",
        "users",
        "role IN ('user', 'admin', 'founder')",
    )
    op.create_index("ix_users_role", "users", ["role"])
    # 全库最多一个创始人：用部分唯一索引从数据库层兜住，避免并发初始化出现两个超管
    op.create_index(
        "ux_users_single_founder",
        "users",
        ["role"],
        unique=True,
        postgresql_where=sa.text("role = 'founder'"),
    )


def downgrade() -> None:
    op.drop_index("ux_users_single_founder", table_name="users")
    op.drop_index("ix_users_role", table_name="users")
    op.drop_constraint("ck_users_role", "users", type_="check")
    op.drop_column("users", "role")
