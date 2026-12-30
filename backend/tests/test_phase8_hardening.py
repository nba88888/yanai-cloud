"""第八阶段加固测试：配对码一次性、令牌轮换、执行超时与重试、审批门、审计与隔离。

全部走真实 PostgreSQL（Alembic 迁移建表）、真实 HTTP 接口，不使用测试后门；
设备端只用自己的 Bearer 令牌，不借用网页 Cookie。
"""

import threading
from datetime import datetime, timedelta, timezone

from sqlalchemy import text

from app import devices as svc


def _pair(user) -> dict:
    res = user["client"].post("/api/v1/devices/pair-code", headers=user["w"])
    assert res.status_code == 200, res.text
    return res.json()


def _register(client, code: str, name: str = "加固测试机") -> dict:
    res = client.post(
        "/api/v1/agent/register",
        json={
            "code": code,
            "name": name,
            "platform": "windows",
            "agent_version": "0.2.0",
            "capabilities": ["env", "read_file", "list_dir", "command"],
        },
    )
    assert res.status_code == 201, res.text
    return res.json()


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _make_task(user, device_id: int, kind: str = "env", payload: dict | None = None) -> dict:
    res = user["client"].post(
        f"/api/v1/devices/{device_id}/tasks",
        json={"kind": kind, "payload": payload or {}},
        headers=user["w"],
    )
    assert res.status_code == 201, res.text
    return res.json()


def _age_task(engine, uid: str, **fields) -> None:
    sql = "update device_tasks set " + ", ".join(f"{k} = :{k}" for k in fields) + " where task_uid = :uid"
    with engine.begin() as conn:
        conn.execute(text(sql), {**fields, "uid": uid})


def _events(engine, name: str) -> int:
    with engine.begin() as conn:
        return int(
            conn.execute(text("select count(*) from security_events where event = :e"), {"e": name}).scalar_one()
        )


# ---------------- 配对码：一次性与过期 ----------------

def test_pair_code_is_claimed_exactly_once_under_concurrency(client_factory, user_factory, engine):
    """并发用同一个配对码注册：只能成功一次，不能凭空多出一台设备。"""
    user = user_factory()
    code = _pair(user)["code"]
    results: list[int] = []
    barrier = threading.Barrier(2)

    def worker(idx: int) -> None:
        c = client_factory()
        barrier.wait()
        res = c.post(
            "/api/v1/agent/register",
            json={"code": code, "name": f"并发-{idx}", "platform": "windows", "capabilities": ["env"]},
        )
        results.append(res.status_code)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]

    assert sorted(results) == [201, 409], results
    with engine.begin() as conn:
        assert conn.execute(text("select count(*) from device_agents")).scalar_one() == 1
        assert conn.execute(text("select count(*) from device_pair_codes where used_at is null")).scalar_one() == 0
    assert _events(engine, "device.pair_code_replayed") == 1


def test_expired_pair_code_is_not_consumed_and_can_be_retried(client, user_factory, engine):
    """过期的配对码不会把行标记成已用：再用仍是"过期"，换新码仍可正常配对。"""
    user = user_factory()
    first = _pair(user)["code"]
    with engine.begin() as conn:
        conn.execute(
            text("update device_pair_codes set expires_at = :t where used_at is null"),
            {"t": datetime.now(timezone.utc) - timedelta(minutes=1)},
        )
    expired = client.post(
        "/api/v1/agent/register", json={"code": first, "name": "过期", "platform": "windows"}
    )
    assert expired.status_code == 409 and "过期" in expired.json()["detail"]
    with engine.begin() as conn:
        assert conn.execute(text("select count(*) from device_pair_codes where used_at is null")).scalar_one() == 1

    fresh = _pair(user)["code"]
    device = _register(client, fresh)
    assert device["device_token"].startswith("yand_")


def test_pair_code_lookup_must_be_exact(client, user_factory):
    """配对码大小写/分隔符容错，但错误码一律 401，不泄露任何提示。"""
    user = user_factory()
    code = _pair(user)["code"]
    wrong = "ZZZZ-ZZZZ" if code != "ZZZZ-ZZZZ" else "YYYY-YYYY"
    assert client.post(
        "/api/v1/agent/register", json={"code": wrong, "name": "x", "platform": "windows"}
    ).status_code == 401
    # 大小写不敏感 + 去掉短横线仍然可用
    _register(client, code.lower().replace("-", ""))


# ---------------- 设备令牌：签发 / 撤销 / 轮换 ----------------

def test_token_rotation_invalidates_old_token(client, user_factory, engine):
    user = user_factory()
    device = _register(client, _pair(user)["code"])
    old = device["device_token"]

    rotated = client.post("/api/v1/agent/token/rotate", headers=_h(old))
    assert rotated.status_code == 200, rotated.text
    new = rotated.json()["device_token"]
    assert new.startswith("yand_") and new != old

    assert client.get("/api/v1/agent/me", headers=_h(old)).status_code == 401
    assert client.get("/api/v1/agent/me", headers=_h(new)).status_code == 200

    with engine.begin() as conn:
        row = conn.execute(text("select token_hash, token_rotated_at from device_agents")).one()
    assert row[0] == svc.hash_secret(new) and row[0] != new
    assert row[1] is not None
    assert _events(engine, "device.token_rotated") == 1


def test_concurrent_rotation_only_one_wins(client, user_factory, engine):
    """两个进程同时轮换同一令牌：只有一个成功，另一个 409，不会留下中间态令牌。"""
    user = user_factory()
    device = _register(client, _pair(user)["code"])
    old = device["device_token"]
    results: list[tuple[int, str | None]] = []
    barrier = threading.Barrier(2)

    def worker() -> None:
        barrier.wait()
        res = client.post("/api/v1/agent/token/rotate", headers=_h(old))
        results.append((res.status_code, res.json().get("device_token") if res.status_code == 200 else None))

    threads = [threading.Thread(target=worker) for _ in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]

    codes = sorted(code for code, _ in results)
    assert codes == [200, 409], results
    winner = next(tok for code, tok in results if code == 200)
    assert client.get("/api/v1/agent/me", headers=_h(winner)).status_code == 200
    with engine.begin() as conn:
        stored = conn.execute(text("select token_hash from device_agents")).scalar_one()
    assert stored == svc.hash_secret(winner)


def test_rotation_rejected_after_revoke(client, user_factory):
    user = user_factory()
    device = _register(client, _pair(user)["code"])
    user["client"].delete(f"/api/v1/devices/{device['device_id']}", headers=user["w"])
    assert client.post("/api/v1/agent/token/rotate", headers=_h(device["device_token"])).status_code == 401


# ---------------- 执行超时、自动重试与重复执行防护 ----------------

def test_read_task_times_out_and_requeues_then_fails(client, user_factory, engine):
    user = user_factory()
    device = _register(client, _pair(user)["code"])
    hid = _h(device["device_token"])
    task = _make_task(user, device["device_id"], payload={"timeout_s": 30})
    uid = task["task_uid"]

    claimed = client.post("/api/v1/agent/claim", headers=hid).json()["task"]
    assert claimed["task_uid"] == uid and claimed["attempts"] == 1
    assert claimed["deadline_at"] is not None

    # 把截止时间拨到过去，模拟设备掉线
    _age_task(engine, uid, deadline_at=datetime.now(timezone.utc) - timedelta(seconds=5))
    beat = client.post("/api/v1/agent/heartbeat", headers=hid).json()
    assert beat["reaped"]["requeued"] == 1

    again = client.post("/api/v1/agent/claim", headers=hid).json()["task"]
    assert again["task_uid"] == uid and again["attempts"] == 2
    assert "第 1 次执行超时" in (user["client"].get(f"/api/v1/devices/tasks/{uid}").json()["error"] or "")

    _age_task(engine, uid, deadline_at=datetime.now(timezone.utc) - timedelta(seconds=5))
    client.post("/api/v1/agent/heartbeat", headers=hid)
    third = client.post("/api/v1/agent/claim", headers=hid).json()["task"]
    assert third["task_uid"] == uid and third["attempts"] == 3

    _age_task(engine, uid, deadline_at=datetime.now(timezone.utc) - timedelta(seconds=5))
    beat3 = client.post("/api/v1/agent/heartbeat", headers=hid).json()
    assert beat3["reaped"]["failed"] == 1
    final = user["client"].get(f"/api/v1/devices/tasks/{uid}").json()
    assert final["status"] == "failed" and "执行超时" in final["error"]
    # 失败的任务不会再被领到
    assert client.post("/api/v1/agent/claim", headers=hid).json()["task"] is None


def test_write_task_never_auto_retries_after_timeout(client, user_factory, engine):
    """写类/破坏性任务超时只判失败，绝不自动重排队，避免同一副作用被执行两次。"""
    user = user_factory()
    device = _register(client, _pair(user)["code"])
    hid = _h(device["device_token"])
    created = _make_task(user, device["device_id"], kind="command", payload={"command": "whoami"})
    uid = created["task_uid"]
    user["client"].post(f"/api/v1/devices/tasks/{uid}/approve", json={"note": "允许"}, headers=user["w"])
    assert client.post("/api/v1/agent/claim", headers=hid).json()["task"]["task_uid"] == uid

    _age_task(engine, uid, deadline_at=datetime.now(timezone.utc) - timedelta(seconds=5))
    beat = client.post("/api/v1/agent/heartbeat", headers=hid).json()
    assert beat["reaped"] == {"requeued": 0, "failed": 1}

    detail = user["client"].get(f"/api/v1/devices/tasks/{uid}").json()
    assert detail["status"] == "failed"
    assert "不会自动重试" in detail["error"]
    assert client.post("/api/v1/agent/claim", headers=hid).json()["task"] is None


def test_concurrent_claim_executes_task_once(client_factory, user_factory):
    """同一设备的两个执行线程并发领取：同一条任务只会被领走一次。"""
    user = user_factory()
    device = _register(user["client"], _pair(user)["code"])
    task = _make_task(user, device["device_id"])
    got: list[str] = []
    barrier = threading.Barrier(2)

    def worker() -> None:
        c = client_factory()
        barrier.wait()
        body = c.post("/api/v1/agent/claim", headers=_h(device["device_token"])).json()["task"]
        if body:
            got.append(body["task_uid"])

    threads = [threading.Thread(target=worker) for _ in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert got.count(task["task_uid"]) == 1, got


def test_revoking_device_cancels_running_task(client, user_factory):
    user = user_factory()
    device = _register(client, _pair(user)["code"])
    hid = _h(device["device_token"])
    task = _make_task(user, device["device_id"])
    assert client.post("/api/v1/agent/claim", headers=hid).json()["task"]["task_uid"] == task["task_uid"]

    user["client"].delete(f"/api/v1/devices/{device['device_id']}", headers=user["w"])
    detail = user["client"].get(f"/api/v1/devices/tasks/{task['task_uid']}").json()
    assert detail["status"] == "canceled"
    assert client.post(f"/api/v1/agent/tasks/{task['task_uid']}/result",
                       json={"status": "succeeded"}, headers=hid).status_code == 401


# ---------------- 审批门 ----------------

def test_approval_expires_after_ttl(client, user_factory, engine):
    user = user_factory()
    device = _register(client, _pair(user)["code"])
    task = _make_task(user, device["device_id"], kind="write_file",
                      payload={"path": "C:\\tmp\\a.txt", "content": "x"})
    uid = task["task_uid"]
    assert task["status"] == "pending_approval"
    _age_task(engine, uid, created_at=datetime.now(timezone.utc) - timedelta(minutes=svc.APPROVAL_TTL_MINUTES + 1))

    res = user["client"].post(f"/api/v1/devices/tasks/{uid}/approve", json={"note": "晚点批"}, headers=user["w"])
    assert res.status_code == 409 and "过期" in res.json()["detail"]
    detail = user["client"].get(f"/api/v1/devices/tasks/{uid}").json()
    assert detail["status"] == "canceled" and "自动作废" in detail["error"]


def test_destructive_task_requires_explicit_confirm(client, user_factory):
    user = user_factory()
    device = _register(client, _pair(user)["code"])
    task = _make_task(user, device["device_id"], kind="delete_file", payload={"path": "C:\\tmp\\b.txt"})
    assert task["risk"] == "destructive" and task["risk_label"] == "破坏性"

    blocked = user["client"].post(
        f"/api/v1/devices/tasks/{task['task_uid']}/approve", json={"note": "批准"}, headers=user["w"]
    )
    assert blocked.status_code == 422 and "confirm" in blocked.json()["detail"]

    ok = user["client"].post(
        f"/api/v1/devices/tasks/{task['task_uid']}/approve",
        json={"note": "确认删除", "confirm": True},
        headers=user["w"],
    )
    assert ok.status_code == 200 and ok.json()["status"] == "queued"


def test_plain_write_task_needs_no_confirm_but_still_needs_approval(client, user_factory):
    user = user_factory()
    device = _register(client, _pair(user)["code"])
    task = _make_task(user, device["device_id"], kind="write_file",
                      payload={"path": "C:\\tmp\\c.txt", "content": "hello"})
    assert task["status"] == "pending_approval" and task["risk"] == "write"
    ok = user["client"].post(
        f"/api/v1/devices/tasks/{task['task_uid']}/approve", json={"note": "写入"}, headers=user["w"]
    )
    assert ok.status_code == 200 and ok.json()["status"] == "queued"


def test_approval_blocked_when_device_revoked(client, user_factory):
    user = user_factory()
    device = _register(client, _pair(user)["code"])
    task = _make_task(user, device["device_id"], kind="command", payload={"command": "whoami"})
    user["client"].delete(f"/api/v1/devices/{device['device_id']}", headers=user["w"])
    res = user["client"].post(
        f"/api/v1/devices/tasks/{task['task_uid']}/approve", json={"note": "试批"}, headers=user["w"]
    )
    assert res.status_code == 409
    assert user["client"].get(f"/api/v1/devices/tasks/{task['task_uid']}").json()["status"] == "canceled"


def test_approval_is_audited_with_risk_and_confirm(client, user_factory, engine):
    user = user_factory()
    device = _register(client, _pair(user)["code"])
    task = _make_task(user, device["device_id"], kind="delete_file", payload={"path": "C:\\tmp\\d.txt"})
    user["client"].post(
        f"/api/v1/devices/tasks/{task['task_uid']}/approve",
        json={"note": "确认", "confirm": True},
        headers=user["w"],
    )
    with engine.begin() as conn:
        detail = conn.execute(
            text("select detail from security_events where event = 'device.task_approved'")
        ).scalar_one()
    assert "risk=destructive" in detail and "confirm=True" in detail


# ---------------- 审计、隔离与异常输入 ----------------

def test_task_lifecycle_is_audited(client, user_factory, engine):
    user = user_factory()
    device = _register(client, _pair(user)["code"])
    hid = _h(device["device_token"])
    uid = _make_task(user, device["device_id"])["task_uid"]
    client.post("/api/v1/agent/claim", headers=hid)
    client.post(f"/api/v1/agent/tasks/{uid}/result", json={"status": "succeeded", "result": "ok"}, headers=hid)
    assert _events(engine, "device.task_claimed") == 1
    assert _events(engine, "device.task_result") == 1
    assert _events(engine, "device.registered") == 1


def test_offline_after_online_window(client, user_factory, engine):
    user = user_factory()
    device = _register(client, _pair(user)["code"])
    assert user["client"].get("/api/v1/devices").json()["devices"][0]["online"] is True
    with engine.begin() as conn:
        conn.execute(
            text("update device_agents set last_seen_at = :t"),
            {"t": datetime.now(timezone.utc) - timedelta(seconds=svc.DEVICE_ONLINE_WINDOW_SECONDS + 5)},
        )
    body = user["client"].get("/api/v1/devices").json()
    assert body["devices"][0]["online"] is False


def test_cross_device_result_submission_is_rejected(client, user_factory):
    """A 设备的令牌不能回传 B 设备任务的执行结果。"""
    user = user_factory()
    dev_a = _register(client, _pair(user)["code"], name="机器A")
    dev_b = _register(client, _pair(user)["code"], name="机器B")
    task_a = _make_task(user, dev_a["device_id"])
    client.post("/api/v1/agent/claim", headers=_h(dev_a["device_token"]))
    res = client.post(
        f"/api/v1/agent/tasks/{task_a['task_uid']}/result",
        json={"status": "succeeded", "result": "越权回传"},
        headers=_h(dev_b["device_token"]),
    )
    assert res.status_code == 404
    assert user["client"].get(f"/api/v1/devices/tasks/{task_a['task_uid']}").json()["status"] == "running"


def test_other_user_cannot_rotate_or_touch_tasks(client, user_factory):
    owner = user_factory()
    other = user_factory()
    device = _register(client, _pair(owner)["code"])
    task = _make_task(owner, device["device_id"], kind="delete_file", payload={"path": "C:\\tmp\\e.txt"})
    assert other["client"].post(
        f"/api/v1/devices/tasks/{task['task_uid']}/approve", json={"confirm": True}, headers=other["w"]
    ).status_code == 404
    assert other["client"].post(
        f"/api/v1/devices/tasks/{task['task_uid']}/cancel", headers=other["w"]
    ).status_code == 404
    assert other["client"].get("/api/v1/devices/tasks").json()["tasks"] == []
    # 他人令牌无法轮换他人设备：设备 id 不在 URL 里，token 决定身份，天然隔离
    assert client.post("/api/v1/agent/token/rotate", headers=_h("yand_" + "0" * 48)).status_code == 401


def test_timeout_payload_is_normalized(client, user_factory):
    user = user_factory()
    device = _register(client, _pair(user)["code"])
    low = _make_task(user, device["device_id"], payload={"timeout_s": 1})
    assert low["payload"]["timeout_s"] == svc.MIN_TASK_TIMEOUT_S
    high = _make_task(user, device["device_id"], payload={"timeout_s": 99999})
    assert high["payload"]["timeout_s"] == svc.MAX_TASK_TIMEOUT_S
    bad = user["client"].post(
        f"/api/v1/devices/{device['device_id']}/tasks",
        json={"kind": "env", "payload": {"timeout_s": "abc"}},
        headers=user["w"],
    )
    assert bad.status_code == 422


def test_result_exit_code_range_is_checked(client, user_factory):
    user = user_factory()
    device = _register(client, _pair(user)["code"])
    hid = _h(device["device_token"])
    uid = _make_task(user, device["device_id"])["task_uid"]
    client.post("/api/v1/agent/claim", headers=hid)
    bad = client.post(f"/api/v1/agent/tasks/{uid}/result", json={"status": "succeeded", "exit_code": 9999}, headers=hid)
    assert bad.status_code == 422
    ok = client.post(f"/api/v1/agent/tasks/{uid}/result", json={"status": "failed", "exit_code": 1}, headers=hid)
    assert ok.status_code == 200 and ok.json()["status"] == "failed"


def test_tasks_list_reports_timeout_without_device_heartbeat(client, user_factory, engine):
    """设备彻底掉线（不再心跳）时，用户端查看列表也要看到超时失败，而不是永远"执行中"。"""
    user = user_factory()
    device = _register(client, _pair(user)["code"])
    hid = _h(device["device_token"])
    uid = _make_task(user, device["device_id"])["task_uid"]
    client.post("/api/v1/agent/claim", headers=hid)
    _age_task(
        engine,
        uid,
        deadline_at=datetime.now(timezone.utc) - timedelta(seconds=1),
        attempts=svc.MAX_READ_ATTEMPTS,
        risk="read",
    )
    listed = user["client"].get("/api/v1/devices/tasks").json()["tasks"]
    assert listed[0]["status"] == "failed"
