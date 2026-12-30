"""T1 接口与安全边界测试（§12 / §13.2 T-SEC-01..04、T-INT-12 的 T1 部分）。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.models import AnswerClaim, Conversation, Evidence, Message, Source

FORBIDDEN_WORDS = ("已认证", "官方认证", "可信来源", "已验证")


@pytest.fixture()
def user(user_factory):
    return user_factory()


def test_sources_create_defaults_registered(user):
    res = user["client"].post(
        "/api/v1/sources",
        json={"kind": "news", "title": "样例报道", "url": "https://example.com/a?utm_source=x", "trust_level": 4},
        headers=user["w"],
    )
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["source_status"] == "registered"
    assert body["source_status_label"] == "用户登记，未核验"
    assert body["trust_level_meaning"] == "用户自评优先级，不是权威认证"
    assert body["stale"] is False
    assert body["date_unknown"] is True  # kind=news 且无 published_at


def test_sources_forbidden_wording_absent(user):
    user["client"].post(
        "/api/v1/sources",
        json={"kind": "official", "title": "某部门公告", "url": "https://example.org/b"},
        headers=user["w"],
    )
    listed = user["client"].get("/api/v1/sources").json()
    serialized = str(listed)
    for word in FORBIDDEN_WORDS:
        assert word not in serialized, word
    assert listed["items"][0]["source_status"] == "registered"


def test_sources_reject_fake_verified_status(user):
    res = user["client"].post(
        "/api/v1/sources",
        json={"kind": "paper", "url": "https://example.net/p", "source_status": "identity_verified"},
        headers=user["w"],
    )
    # schema 层不接受该字段时也不会被静默当成 registered 通过校验
    assert res.status_code in (403, 422)
    if res.status_code == 422:
        patched = user["client"].post(
            "/api/v1/sources", json={"kind": "paper", "url": "https://example.net/p"}, headers=user["w"]
        )
        assert patched.status_code == 201
        target = patched.json()["id"]
        res2 = user["client"].patch(
            f"/api/v1/sources/{target}", json={"source_status": "identity_verified"}, headers=user["w"]
        )
        assert res2.status_code == 403


def test_patch_recomputes_expires_at(user):
    created = user["client"].post(
        "/api/v1/sources",
        json={
            "kind": "news",
            "url": "https://example.com/c",
            "published_at": "2026-01-01T00:00:00Z",
            "valid_days": 10,
        },
        headers=user["w"],
    ).json()
    assert created["expires_at"].startswith("2026-01-11")
    patched = user["client"].patch(
        f"/api/v1/sources/{created['id']}", json={"valid_days": 40}, headers=user["w"]
    ).json()
    assert patched["expires_at"].startswith("2026-02-10")
    assert patched["stale"] is True  # 2026-02-10 已经早于当前时间


def test_patch_validity_conflict_400(user):
    created = user["client"].post(
        "/api/v1/sources",
        json={"kind": "doc", "url": "https://example.com/d", "valid_days": 5},
        headers=user["w"],
    ).json()
    res = user["client"].patch(
        f"/api/v1/sources/{created['id']}",
        json={"valid_until": (datetime.now(timezone.utc) + timedelta(days=3)).isoformat()},
        headers=user["w"],
    )
    assert res.status_code == 400


def test_delete_is_soft(user):
    created = user["client"].post(
        "/api/v1/sources", json={"kind": "doc", "url": "https://example.com/e"}, headers=user["w"]
    ).json()
    res = user["client"].delete(f"/api/v1/sources/{created['id']}", headers=user["w"])
    assert res.status_code == 200
    assert res.json()["status"] == "blocked"


def test_sec_01_cross_user_same_url(db_session, user_factory):
    a, b = user_factory(), user_factory()
    payload = {"kind": "news", "url": "https://example.com/shared"}
    ra = a["client"].post("/api/v1/sources", json=payload, headers=a["w"])
    rb = b["client"].post("/api/v1/sources", json=payload, headers=b["w"])
    assert ra.status_code == 201 and rb.status_code == 201
    assert ra.json()["id"] != rb.json()["id"]
    # 互相看不到对方的 private 行
    assert all(item["id"] != ra.json()["id"] for item in b["client"].get("/api/v1/sources").json()["items"])


def test_sec_02_public_row_not_writable_by_user(db_session, user_factory):
    public = Source(
        owner_key="public",
        user_id=None,
        visibility="public",
        kind="official",
        title="公共样例",
        url="https://gov.example/x",
        trust_level=3,
        source_status="registered",
        status="active",
    )
    db_session.add(public)
    db_session.commit()
    user = user_factory()
    patch = user["client"].patch(f"/api/v1/sources/{public.id}", json={"title": "改"}, headers=user["w"])
    delete = user["client"].delete(f"/api/v1/sources/{public.id}", headers=user["w"])
    assert patch.status_code == 403
    assert delete.status_code == 403
    db_session.expire_all()
    assert db_session.get(Source, public.id).title == "公共样例"
    assert db_session.get(Source, public.id).status == "active"


def test_sec_04_labels_have_no_authentication_claim(user):
    user["client"].post(
        "/api/v1/sources", json={"kind": "doc", "title": "内部资料", "url": "https://example.com/f"},
        headers=user["w"],
    )
    body = user["client"].get("/api/v1/sources").json()
    text = str(body)
    for word in FORBIDDEN_WORDS:
        assert word not in text, word


def test_int_12_evidence_cross_tenant_404(db_session, user_factory):
    a, b = user_factory(), user_factory()
    conversation = Conversation(user_id=a["id"], title="A 的会话")
    db_session.add(conversation)
    db_session.commit()
    message = Message(conversation_id=conversation.id, role="assistant", content="答案[E1]")
    db_session.add(message)
    db_session.commit()

    own = a["client"].get(f"/api/v1/evidence/messages/{message.id}")
    other = b["client"].get(f"/api/v1/evidence/messages/{message.id}")
    missing = a["client"].get("/api/v1/evidence/messages/999999")
    assert own.status_code == 200
    assert other.status_code == 404
    assert missing.status_code == 404
    assert own.json()["verdict"] is None  # T1 还没有聊天接入，truth_verdict 保持 NULL
    assert own.json()["claims"] == [] and own.json()["evidence"] == []


def test_evidence_payload_shape(db_session, user_factory):
    user = user_factory()
    conversation = Conversation(user_id=user["id"], title="带证据的会话")
    db_session.add(conversation)
    db_session.commit()
    message = Message(
        conversation_id=conversation.id, role="assistant", content="营收 1,234 万元[E1]", truth_verdict="ok"
    )
    db_session.add(message)
    db_session.commit()

    source = Source(
        owner_key=f"u:{user['id']}",
        user_id=user["id"],
        visibility="private",
        kind="news",
        title="财报",
        url="https://example.com/report",
        trust_level=4,
        source_status="registered",
        status="active",
    )
    db_session.add(source)
    db_session.commit()

    db_session.add(
        Evidence(message_id=message.id, marker="E1", source_id=source.id, quote="营收 1,234 万元", score=0.83)
    )
    db_session.add(
        AnswerClaim(
            message_id=message.id,
            idx=0,
            text="营收 1,234 万元",
            claim_type="literal_match",
            evidence_markers=["E1"],
            verifier_status="ok",
        )
    )
    db_session.commit()

    body = user["client"].get(f"/api/v1/evidence/messages/{message.id}").json()
    assert body["verdict"] == "ok"
    assert body["claims"][0]["claim_type"] == "literal_match"
    assert body["evidence"][0]["quote"] == "营收 1,234 万元"
    assert body["evidence"][0]["source"]["source_status"] == "registered"
    assert body["evidence"][0]["source"]["source_status_label"] == "用户登记，未核验"
    for word in FORBIDDEN_WORDS:
        assert word not in str(body), word


def _make_file(db_session, user_id: int, name: str = "报表.txt") -> int:
    from app.models import KnowledgeFile

    row = KnowledgeFile(
        user_id=user_id,
        filename=name,
        stored_name="r1.txt",
        ext="txt",
        mime="text/plain",
        size_bytes=10,
        sha256="",
        status="ready",
        text_chars=4,
        chunk_count=1,
        injection_flags=0,
        text_content="营收数据",
    )
    db_session.add(row)
    db_session.commit()
    return row.id


def test_sources_reject_cross_user_file_id(db_session, user_factory):
    a, b = user_factory(), user_factory()
    a_file = _make_file(db_session, a["id"])

    # B 想把自己的来源挂到 A 的文件上：拒绝，且不区分"不存在"与"不属于你"
    cross = b["client"].post(
        "/api/v1/sources", json={"kind": "doc", "title": "蹭别人的文件", "file_id": a_file}, headers=b["w"]
    )
    assert cross.status_code == 400
    assert "不属于当前账号" in cross.json()["detail"]
    ghost = b["client"].post(
        "/api/v1/sources", json={"kind": "doc", "file_id": 999999}, headers=b["w"]
    )
    assert ghost.status_code == 400
    assert ghost.json()["detail"] == cross.json()["detail"]

    # 本人挂本人文件：允许
    own = a["client"].post(
        "/api/v1/sources", json={"kind": "doc", "title": "我的报表", "file_id": a_file}, headers=a["w"]
    )
    assert own.status_code == 201
    assert own.json()["file_id"] == a_file

    # PATCH 把已有来源改挂到别人的文件：同样拒绝，且库内 file_id 不变
    target = b["client"].post(
        "/api/v1/sources", json={"kind": "doc", "url": "https://example.com/g"}, headers=b["w"]
    ).json()
    patched = b["client"].patch(
        f"/api/v1/sources/{target['id']}", json={"file_id": a_file}, headers=b["w"]
    )
    assert patched.status_code == 400
    db_session.expire_all()
    assert db_session.get(Source, target["id"]).file_id is None

    # 本人可以解绑（file_id=None）
    unbound = a["client"].patch(
        f"/api/v1/sources/{own.json()['id']}", json={"file_id": None}, headers=a["w"]
    )
    assert unbound.status_code == 200
    assert unbound.json()["file_id"] is None


def test_knowledge_search_exposes_source_fields(db_session, user_factory):
    from app.models import KnowledgeChunk

    user = user_factory()
    file_id = _make_file(db_session, user["id"])
    db_session.add(
        KnowledgeChunk(file_id=file_id, user_id=user["id"], idx=0, content="营收数据", tokens="营收 收数 数据")
    )
    db_session.commit()

    first = user["client"].get("/api/v1/knowledge/search", params={"q": "营收"}).json()
    assert first["count"] == 1
    hit = first["hits"][0]
    # 旧字段保留
    assert {"file_id", "filename", "chunk_idx", "score", "snippet"} <= set(hit)
    assert hit["source"] is None and hit["date_unknown"] is None

    db_session.add(
        Source(
            owner_key=f"u:{user['id']}",
            user_id=user["id"],
            visibility="private",
            kind="news",
            title="公开财报",
            url="https://example.com/report2",
            file_id=file_id,
            trust_level=4,
            source_status="registered",
            date_unknown=True,
            status="active",
        )
    )
    db_session.commit()

    second = user["client"].get("/api/v1/knowledge/search", params={"q": "营收"}).json()
    hit2 = second["hits"][0]
    assert hit2["source"]["source_status"] == "registered"
    assert hit2["source"]["source_status_label"] == "用户登记，未核验"
    assert hit2["source"]["trust_level_meaning"] == "用户自评优先级，不是权威认证"
    assert hit2["date_unknown"] is True
    for word in FORBIDDEN_WORDS:
        assert word not in str(second), word
