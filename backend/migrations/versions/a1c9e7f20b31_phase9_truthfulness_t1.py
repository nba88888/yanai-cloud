"""phase9 truthfulness T1: sources / evidence / answer_claims + 证据列扩展

Revision ID: a1c9e7f20b31
Revises: a7c4e1b9d2f6

纯新增 DDL：不加回填、不生成"伪来源"。历史 knowledge_files 六列全 NULL，
语义为"用户上传但未登记来源"（设计稿 §4.4）。
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "a1c9e7f20b31"
# 统一基线（product/unified）的单一 head 是第八阶段加固 a7c4e1b9d2f6，
# 原先挂到 f8a3d1c2b5e7 会让仓库出现两个 head，这里改挂到最新 head 保持线性。
down_revision = "a7c4e1b9d2f6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "sources",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("owner_key", sa.String(length=40), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=True),
        sa.Column("visibility", sa.String(length=8), nullable=False, server_default="private"),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("publisher", sa.String(length=120), nullable=True),
        sa.Column("title", sa.String(length=255), nullable=True),
        sa.Column("url", sa.Text(), nullable=True),
        sa.Column("url_sha256", sa.String(length=64), nullable=True),
        sa.Column("file_id", sa.Integer(), sa.ForeignKey("knowledge_files.id", ondelete="SET NULL"), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("content_sha256", sa.String(length=64), nullable=True),
        sa.Column("trust_level", sa.SmallInteger(), nullable=False, server_default="3"),
        sa.Column("source_status", sa.String(length=16), nullable=False, server_default="registered"),
        sa.Column("reachable_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("identity_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("valid_days", sa.Integer(), nullable=True),
        sa.Column("valid_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("date_unknown", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="active"),
        sa.Column("note", sa.String(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("trust_level BETWEEN 1 AND 5", name="ck_sources_trust_level"),
        sa.CheckConstraint("visibility IN ('private','public')", name="ck_sources_visibility"),
        sa.CheckConstraint("valid_days IS NULL OR valid_days >= 0", name="ck_sources_valid_days"),
        sa.CheckConstraint(
            "NOT (valid_days IS NOT NULL AND valid_until IS NOT NULL)", name="ck_sources_validity_exclusive"
        ),
        sa.CheckConstraint(
            "source_status IN ('registered','reachable','identity_verified')", name="ck_sources_source_status"
        ),
    )
    op.create_index(
        "ux_sources_owner_url",
        "sources",
        ["owner_key", "url_sha256"],
        unique=True,
        postgresql_where=sa.text("url_sha256 IS NOT NULL"),
    )
    op.create_index("ix_sources_owner_kind", "sources", ["owner_key", "kind"])
    op.create_index("ix_sources_user_id", "sources", ["user_id"])

    op.create_table(
        "evidence",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("message_id", sa.Integer(), sa.ForeignKey("messages.id", ondelete="CASCADE"), nullable=False),
        sa.Column("marker", sa.String(length=8), nullable=False),
        sa.Column("source_id", sa.BigInteger(), sa.ForeignKey("sources.id", ondelete="SET NULL"), nullable=True),
        sa.Column("file_id", sa.Integer(), sa.ForeignKey("knowledge_files.id", ondelete="SET NULL"), nullable=True),
        sa.Column("chunk_idx", sa.Integer(), nullable=True),
        sa.Column("quote", sa.Text(), nullable=False),
        sa.Column("locator", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("score", sa.Numeric(4, 3), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ux_evidence_message_marker", "evidence", ["message_id", "marker"], unique=True)
    op.create_index("ix_evidence_message", "evidence", ["message_id"])

    op.create_table(
        "answer_claims",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("message_id", sa.Integer(), sa.ForeignKey("messages.id", ondelete="CASCADE"), nullable=False),
        sa.Column("idx", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("claim_type", sa.String(length=16), nullable=False),
        sa.Column(
            "evidence_markers",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("verifier_status", sa.String(length=16), nullable=False, server_default="ok"),
        sa.Column("verifier_note", sa.String(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index(
        "ux_answer_claims_message_idx", "answer_claims", ["message_id", "idx"], unique=True
    )
    op.create_index("ix_answer_claims_message", "answer_claims", ["message_id"])

    op.add_column("knowledge_files", sa.Column("source_kind", sa.String(length=16), nullable=True))
    op.add_column("knowledge_files", sa.Column("source_publisher", sa.String(length=120), nullable=True))
    op.add_column("knowledge_files", sa.Column("source_url", sa.Text(), nullable=True))
    op.add_column("knowledge_files", sa.Column("published_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("knowledge_files", sa.Column("valid_until", sa.DateTime(timezone=True), nullable=True))
    op.add_column("knowledge_files", sa.Column("trust_level", sa.SmallInteger(), nullable=True))

    op.add_column("messages", sa.Column("truth_verdict", sa.String(length=20), nullable=True))


def downgrade() -> None:
    op.drop_column("messages", "truth_verdict")
    op.drop_column("knowledge_files", "trust_level")
    op.drop_column("knowledge_files", "valid_until")
    op.drop_column("knowledge_files", "published_at")
    op.drop_column("knowledge_files", "source_url")
    op.drop_column("knowledge_files", "source_publisher")
    op.drop_column("knowledge_files", "source_kind")

    op.drop_index("ix_answer_claims_message", table_name="answer_claims")
    op.drop_index("ux_answer_claims_message_idx", table_name="answer_claims")
    op.drop_table("answer_claims")

    op.drop_index("ix_evidence_message", table_name="evidence")
    op.drop_index("ux_evidence_message_marker", table_name="evidence")
    op.drop_table("evidence")

    op.drop_index("ix_sources_user_id", table_name="sources")
    op.drop_index("ix_sources_owner_kind", table_name="sources")
    op.drop_index("ux_sources_owner_url", table_name="sources")
    op.drop_table("sources")
