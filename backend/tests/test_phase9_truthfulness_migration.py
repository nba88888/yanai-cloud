"""T1 迁移测试：T-MIG-01..03（真实跑在 Alembic 迁移后的库上）。"""

from __future__ import annotations

from sqlalchemy import inspect, text


def _inspector(engine):
    return inspect(engine)


def _single_alembic_head() -> str:
    from pathlib import Path

    from alembic.config import Config
    from alembic.script import ScriptDirectory

    backend = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend / "migrations"))
    heads = ScriptDirectory.from_config(cfg).get_heads()
    assert len(heads) == 1, f"迁移脚本必须只有一个 head，当前是 {heads}"
    return heads[0]


def test_mig_01_tables_and_columns(engine):
    insp = _inspector(engine)
    tables = set(insp.get_table_names())
    assert {"sources", "evidence", "answer_claims"} <= tables

    source_columns = {col["name"] for col in insp.get_columns("sources")}
    assert {
        "owner_key",
        "visibility",
        "source_status",
        "reachable_at",
        "identity_checked_at",
        "valid_days",
        "valid_until",
        "expires_at",
        "date_unknown",
        "trust_level",
        "url_sha256",
    } <= source_columns

    kf_columns = {col["name"] for col in insp.get_columns("knowledge_files")}
    assert {
        "source_kind",
        "source_publisher",
        "source_url",
        "published_at",
        "valid_until",
        "trust_level",
    } <= kf_columns

    message_columns = {col["name"] for col in insp.get_columns("messages")}
    assert "truth_verdict" in message_columns

    indexes = {idx["name"] for idx in insp.get_indexes("sources")}
    assert "ux_sources_owner_url" in indexes
    assert "ix_sources_owner_kind" in indexes


def test_mig_01_check_constraints_exist(engine):
    with engine.begin() as conn:
        names = {
            row[0]
            for row in conn.execute(
                text(
                    "SELECT conname FROM pg_constraint WHERE conrelid = 'sources'::regclass AND contype = 'c'"
                )
            )
        }
    assert {
        "ck_sources_trust_level",
        "ck_sources_visibility",
        "ck_sources_valid_days",
        "ck_sources_validity_exclusive",
        "ck_sources_source_status",
    } <= names


def test_mig_02_downgrade_roundtrip_is_covered_by_fixture(engine):
    """会话级 fixture 已执行 downgrade base → upgrade head；这里确认 head 是唯一版本。"""
    with engine.begin() as conn:
        version = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    # 不写死版本号：从 Alembic 脚本目录动态取当前唯一 head，未来新增迁移不会让这条测试失效
    assert version == _single_alembic_head()


def test_mig_03_legacy_rows_readable(engine):
    with engine.begin() as conn:
        user_id = conn.execute(
            text(
                "INSERT INTO users (email, password_hash, display_name) "
                "VALUES ('legacy@example.com', 'x', '旧用户') RETURNING id"
            )
        ).scalar_one()
        file_id = conn.execute(
            text(
                "INSERT INTO knowledge_files (user_id, filename, stored_name, ext, mime, size_bytes, sha256, "
                "status, text_chars, chunk_count, injection_flags, text_content) "
                "VALUES (:uid, 'old.pdf', 'r1.pdf', 'pdf', 'application/pdf', 10, '', 'ready', 0, 0, 0, '') "
                "RETURNING id"
            ),
            {"uid": user_id},
        ).scalar_one()
        row = conn.execute(
            text(
                "SELECT source_kind, source_publisher, source_url, published_at, valid_until, trust_level "
                "FROM knowledge_files WHERE id = :fid"
            ),
            {"fid": file_id},
        ).one()
        assert list(row) == [None, None, None, None, None, None]
        verdict = conn.execute(
            text("SELECT truth_verdict FROM messages WHERE id = -1")
        ).scalar_one_or_none()
        assert verdict is None  # 早于迁移的历史消息（此处为空集）不因新列报错

        conv_id = conn.execute(
            text("INSERT INTO conversations (user_id, title) VALUES (:uid, '旧会话') RETURNING id"),
            {"uid": user_id},
        ).scalar_one()
        conn.execute(
            text(
                "INSERT INTO messages (conversation_id, role, content) VALUES (:cid, 'assistant', '旧回答')"
            ),
            {"cid": conv_id},
        )
        null_verdict = conn.execute(
            text("SELECT truth_verdict FROM messages WHERE conversation_id = :cid"), {"cid": conv_id}
        ).scalar_one()
        assert null_verdict is None
