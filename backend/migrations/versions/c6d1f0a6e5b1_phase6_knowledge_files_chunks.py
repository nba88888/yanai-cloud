"""phase6 knowledge files chunks

Revision ID: c6d1f0a6e5b1
Revises: b1be196a7eab
"""

import sqlalchemy as sa
from alembic import op

revision = "c6d1f0a6e5b1"
down_revision = "b1be196a7eab"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "knowledge_files",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("stored_name", sa.String(length=120), nullable=False),
        sa.Column("ext", sa.String(length=12), nullable=False),
        sa.Column("mime", sa.String(length=120), nullable=False, server_default="application/octet-stream"),
        sa.Column("size_bytes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("sha256", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="pending"),
        sa.Column("error", sa.String(length=255), nullable=True),
        sa.Column("text_chars", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("chunk_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("page_count", sa.Integer(), nullable=True),
        sa.Column("injection_flags", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("injection_note", sa.String(length=255), nullable=True),
        sa.Column("text_content", sa.Text(), nullable=False, server_default=""),
        sa.Column("analysis", sa.Text(), nullable=True),
        sa.Column("analyzed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_knowledge_files_user_id", "knowledge_files", ["user_id"])
    op.create_index("ix_knowledge_files_user_created", "knowledge_files", ["user_id", "created_at"])

    op.create_table(
        "knowledge_chunks",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "file_id",
            sa.Integer(),
            sa.ForeignKey("knowledge_files.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("idx", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("tokens", sa.Text(), nullable=False, server_default=""),
    )
    op.create_index("ix_knowledge_chunks_file_idx", "knowledge_chunks", ["file_id", "idx"])
    op.create_index("ix_knowledge_chunks_user", "knowledge_chunks", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_knowledge_chunks_user", table_name="knowledge_chunks")
    op.drop_index("ix_knowledge_chunks_file_idx", table_name="knowledge_chunks")
    op.drop_table("knowledge_chunks")
    op.drop_index("ix_knowledge_files_user_created", table_name="knowledge_files")
    op.drop_index("ix_knowledge_files_user_id", table_name="knowledge_files")
    op.drop_table("knowledge_files")
