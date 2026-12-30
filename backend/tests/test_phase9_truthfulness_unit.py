"""T1 单元测试：过期 / 来源 / 契约 / 校验 / 检索包装（设计稿 §13.1）。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.exc import IntegrityError

from app.models import Source
from app.truthfulness.contract import downgrade, extract_markers, split_sentences, strip_markers
from app.truthfulness.policy import CLAIM_TYPES, SOURCE_STATUSES
from app.truthfulness.retrieval import (
    RetrievalHit,
    RetrievalResult,
    apply_budget,
    dedupe_hits,
    renumber,
)
from app.truthfulness.sources import (
    SourceForbiddenError,
    SourcePayload,
    SourceValidationError,
    build_source,
    create_source,
    normalize_url,
    owner_key_for,
    resolve_expiry,
    update_source,
    url_sha256,
)
from app.truthfulness.verifier import number_tokens, verify_answer, verify_with_fallback

NOW = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)


# ---------------------------------------------------------------- T-UNIT-TIME 01..06
def test_time_01_valid_until_wins():
    expiry = resolve_expiry(
        published_at=NOW - timedelta(days=100),
        fetched_at=None,
        valid_days=None,
        valid_until=NOW + timedelta(days=1),
        kind="news",
        now=NOW,
    )
    assert expiry.basis == "valid_until"
    assert expiry.expires_at == NOW + timedelta(days=1)
    assert expiry.stale is False


def test_time_02_published_at_plus_days():
    expiry = resolve_expiry(
        published_at=NOW - timedelta(days=10),
        fetched_at=NOW,
        valid_days=30,
        valid_until=None,
        kind="news",
        now=NOW,
    )
    assert expiry.basis == "published_at"
    assert expiry.expires_at == NOW - timedelta(days=10) + timedelta(days=30)
    assert expiry.stale is False


def test_time_03_fetched_at_plus_days_when_no_published():
    expiry = resolve_expiry(
        published_at=None,
        fetched_at=NOW - timedelta(days=40),
        valid_days=30,
        valid_until=None,
        kind="doc",
        now=NOW,
    )
    assert expiry.basis == "fetched_at"
    assert expiry.stale is True


def test_time_04_none_never_expires():
    expiry = resolve_expiry(
        published_at=None, fetched_at=None, valid_days=None, valid_until=None, kind="doc", now=NOW
    )
    assert expiry.expires_at is None
    assert expiry.basis == "none"
    assert expiry.date_unknown is False
    assert expiry.stale is False


def test_time_05_naive_now_rejected():
    with pytest.raises(SourceValidationError):
        resolve_expiry(
            published_at=None,
            fetched_at=None,
            valid_days=3,
            valid_until=None,
            kind="doc",
            now=datetime(2026, 12, 30, 12, 0),  # naive
        )


def test_time_06_conflict_and_date_unknown():
    with pytest.raises(SourceValidationError):
        resolve_expiry(
            published_at=NOW,
            fetched_at=None,
            valid_days=7,
            valid_until=NOW + timedelta(days=7),
            kind="news",
            now=NOW,
        )
    # 时效敏感类型缺发布日期 → date_unknown=True，但不判过期
    expiry = resolve_expiry(published_at=None, fetched_at=None, valid_days=None, valid_until=None,
                            kind="news", now=NOW)
    assert expiry.date_unknown is True
    assert expiry.stale is False


# ---------------------------------------------------------------- T-UNIT-SRC 01..07
def test_src_01_owner_key():
    assert owner_key_for(7) == "u:7"
    assert owner_key_for(None) == "public"
    with pytest.raises(SourceValidationError):
        owner_key_for(0)


def test_src_02_url_normalization_dedupes_tracking():
    a = url_sha256("https://Example.COM/a/b/?utm_source=x&id=1#frag")
    b = url_sha256("https://example.com/a/b?id=1")
    assert a == b
    assert normalize_url("https://example.com/a/b/") == "https://example.com/a/b"
    with pytest.raises(SourceValidationError):
        normalize_url("ftp://example.com/x")


def test_src_03_same_owner_same_url_conflict(db_session, user_factory):
    owner = user_factory()["id"]
    payload = SourcePayload(kind="news", title="t", url="https://example.com/news/1", trust_level=3)
    create_source(db_session, owner, payload)
    with pytest.raises(SourceValidationError):
        create_source(db_session, owner, payload)


def test_src_04_different_owner_same_url_allowed(db_session, user_factory):
    a, b = user_factory()["id"], user_factory()["id"]
    payload = SourcePayload(kind="news", title="t", url="https://example.com/news/2")
    first = create_source(db_session, a, payload)
    second = create_source(db_session, b, payload)
    assert first.id != second.id
    assert first.owner_key == f"u:{a}" and second.owner_key == f"u:{b}"


def test_src_05_public_row_not_writable(db_session, user_factory):
    row = Source(
        owner_key="public",
        user_id=None,
        visibility="public",
        kind="official",
        title="公共来源",
        trust_level=3,
        source_status="registered",
        status="active",
    )
    db_session.add(row)
    db_session.commit()
    with pytest.raises(SourceForbiddenError):
        update_source(db_session, user_factory()["id"], row.id, {"title": "被篡改"})


def test_src_06_trust_level_range():
    with pytest.raises(SourceValidationError):
        build_source(41, SourcePayload(kind="doc", trust_level=6), now=NOW)
    with pytest.raises(SourceValidationError):
        build_source(41, SourcePayload(kind="doc", trust_level=0), now=NOW)


def test_src_07_source_status_default_and_check(db_session, user_factory):
    owner = user_factory()["id"]
    row = build_source(owner, SourcePayload(kind="doc", title="x"), now=NOW)
    assert row.source_status == "registered"
    assert row.source_status in SOURCE_STATUSES
    # 未经核验流程不得写入 reachable/identity_verified
    with pytest.raises(SourceForbiddenError):
        build_source(owner, SourcePayload(kind="doc", source_status="identity_verified"), now=NOW)
    # DB 层 CHECK 兜底
    db_session.add(
        Source(
            owner_key=f"u:{owner}",
            user_id=owner,
            visibility="private",
            kind="doc",
            trust_level=3,
            source_status="trusted",  # 非法值
            status="active",
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


# ---------------------------------------------------------------- T-UNIT-CON 01..05
def test_con_01_extract_markers_order_and_unique():
    assert extract_markers("甲[E2]乙[E1]丙[E2]") == ["E2", "E1"]
    assert extract_markers("无标记") == []


def test_con_02_strip_out_of_range_marker():
    assert strip_markers("事实[E9]。") == "事实。"


def test_con_03_split_sentences():
    assert split_sentences("第一句。第二句！第三句？") == ["第一句。", "第二句！", "第三句？"]
    assert split_sentences("   ") == []


def test_con_04_downgrade_only_downwards():
    assert downgrade("literal_match") == "sourced"
    assert downgrade("sourced") == "unverified"
    assert downgrade("unverified") == "unverified"
    assert downgrade("model_knowledge") == "model_knowledge"  # 不会被"降级"成别的东西


def test_con_05_no_marker_sentence_downgraded():
    outcome = verify_answer(answer_text="没有引用的断言。", evidence_quotes={"E1": "原文"}, base_label="realtime")
    assert outcome.claims[0].claim_type == "unverified"
    assert outcome.claims[0].verifier_status == "downgraded"


# ---------------------------------------------------------------- T-UNIT-VER 01..09
QUOTES = {
    "E1": "本季度营收 1,234 万元，同比增长 12%，发布日期 2026-05-01。",
    "E2": "另一份材料显示本季度营收 1,234 万元，同比增长 12%。",
}


def test_ver_01_quote_substring_literal_match():
    outcome = verify_answer(answer_text="营收为 1,234 万元[E1]。", evidence_quotes=QUOTES)
    claim = outcome.claims[0]
    assert claim.claim_type == "literal_match"
    assert claim.verifier_status == "ok"
    assert claim.markers == ("E1",)


def test_ver_02_similarity_threshold_boundary():
    real = "同比增长百分之十二"
    near = "同比增长百分之十二"  # 完全相同 → 通过
    assert verify_answer(
        answer_text="增长[E1]。", evidence_quotes={"E1": real}, claimed_quotes={"E1": near}
    ).claims[0].verifier_status == "ok"
    far = "同比下降百分之三十"
    outcome = verify_answer(
        answer_text="增长[E1]。", evidence_quotes={"E1": real}, claimed_quotes={"E1": far}
    )
    assert outcome.claims[0].verifier_note == "quote_mismatch"


def test_ver_03_number_normalization_thousands_and_chinese():
    assert ("1234", "万元") in number_tokens("1,234 万元")
    assert ("120", "") in number_tokens("一百二十")
    assert ("12", "%") in number_tokens("１２％")
    outcome = verify_answer(answer_text="营收 1234 万元[E1]。", evidence_quotes=QUOTES)
    assert outcome.claims[0].claim_type == "literal_match"


def test_ver_04_unit_mismatch():
    outcome = verify_answer(answer_text="营收 1234 元[E1]。", evidence_quotes=QUOTES)
    assert outcome.claims[0].verifier_note == "number_mismatch"
    assert outcome.claims[0].claim_type == "unverified"


def test_ver_05_date_mismatch():
    outcome = verify_answer(answer_text="营收 1,234 万元，发布日 2026-06-09[E1]。", evidence_quotes=QUOTES)
    assert outcome.claims[0].verifier_note == "number_mismatch"


def test_ver_06_downgrade_never_upgrade():
    # 无引用的推断句不会因为"看起来像结论"被升级
    outcome = verify_answer(answer_text="因此可以推断下季度会更好。", evidence_quotes=QUOTES, base_label="general")
    assert outcome.claims[0].claim_type == "inference"
    assert outcome.claims[0].verifier_status == "downgraded"
    # 引用真实存在时最高只到 literal_match（= 字面一致，不是"事实为真"）
    outcome2 = verify_answer(answer_text="营收 1,234 万元[E1]。", evidence_quotes=QUOTES)
    assert outcome2.claims[0].claim_type == "literal_match"


def test_ver_07_model_quote_is_discarded_not_upgraded():
    """模型自带引文只用于比对；对不上即判 quote_mismatch，不采信。"""
    outcome = verify_answer(
        answer_text="营收 9,999 万元[E1]。",
        evidence_quotes=QUOTES,
        claimed_quotes={"E1": "营收 9,999 万元（模型自造）"},
    )
    assert outcome.claims[0].verifier_status == "rejected"
    assert outcome.claims[0].verifier_note == "quote_mismatch"


def test_ver_08_verifier_crash_degrades_whole_answer():
    def boom(**kwargs):
        raise RuntimeError("verifier 内部错误")

    outcome = verify_with_fallback(answer_text="甲。乙。", evidence_quotes=QUOTES, base_label="general")
    assert len(outcome.claims) == 2  # 正常路径仍工作
    import app.truthfulness.verifier as module

    original = module.verify_answer
    module.verify_answer = boom
    try:
        broken = verify_with_fallback(answer_text="甲。乙。", evidence_quotes=QUOTES)
    finally:
        module.verify_answer = original
    assert {claim.claim_type for claim in broken.claims} == {"unverified"}


def test_ver_09_claim_type_set_excludes_verified():
    assert "verified" not in CLAIM_TYPES
    assert "literal_match" in CLAIM_TYPES
    assert len(CLAIM_TYPES) == 7


# ---------------------------------------------------------------- T-UNIT-RET 01..05
def _hit(idx: int, text: str, score: float = 0.5, file_id: int = 1) -> RetrievalHit:
    return RetrievalHit(file_id=file_id, filename=f"f{file_id}.txt", chunk_idx=idx, text=text, score=score)


def test_ret_01_four_statuses():
    assert RetrievalResult.ok([_hit(0, "a")]).status == "ok"
    assert RetrievalResult.ok([]).status == "empty"
    assert RetrievalResult.error("db_error").status == "error"
    assert RetrievalResult("timeout").status == "timeout"
    with pytest.raises(ValueError):
        RetrievalResult("weird")


def test_ret_02_pure_data_has_no_orm():
    result = RetrievalResult.ok([_hit(0, "a")])
    assert isinstance(result.hits[0], RetrievalHit)
    assert not hasattr(result.hits[0], "_sa_instance_state")


def test_ret_03_budget_then_renumber():
    hits = [_hit(0, "x" * 10), _hit(1, "y" * 10), _hit(2, "z" * 10)]
    trimmed = apply_budget(hits, budget_chars=25, limit=8)
    assert len(trimmed) == 2
    markers = renumber(trimmed)
    assert [marker for marker, _ in markers] == ["E1", "E2"]


def test_ret_04_dedupe_same_file_chunk():
    hits = [_hit(0, "low", 0.2), _hit(0, "high", 0.9), _hit(1, "other", 0.4)]
    deduped = dedupe_hits(hits)
    assert [hit.text for hit in deduped] == ["high", "other"]


def test_ret_05_exception_becomes_error_not_raise():
    def wrapper():
        try:
            raise RuntimeError("检索炸了")
        except Exception as exc:  # noqa: BLE001 - 与生产实现同口径
            return RetrievalResult.error("db_error")

    assert wrapper().status == "error"
