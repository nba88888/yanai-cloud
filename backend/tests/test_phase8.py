"""第八阶段：设备任务中心（配对、指令队列、审批门、执行回执）。

测的都是真实链路：真实迁移建表、真实 HTTP 接口、真实数据库状态。
设备端用自己的 Bearer 令牌，不借用网页 Cookie。
"""

import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, text

from app.models import DeviceAgent, DeviceTask


def _pair(client, user) -> dict:
    res = client.post("/api/v1/devices/pair-code", headers=user["w"])
    assert res.status_code == 200, res.text
    return res.json()


def _register(client, code: str, name: str = "办公室台式机", caps: list[str] | None = None) -> dict:
    res = client.post(
        "/api/v1/agent/register",
        json={
            "code": code,
            "name": name,
            "platform": "windows",
            "agent_version": "0.1.0",
            "capabilities": caps or ["env", "read_file", "list_dir", "command"],
        },
    )
    assert res.status_code == 201, res.text
    return res.json()


def _agent_headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def test_pair_and_register_binds_device_to_user(client, user_factory, engine):
    user = user_factory()
    issued = _pair(user["client"], user)
    assert len(issued["code"]) == 9 and issued["code"][4] == "-"
    assert issued["ttl_minutes"] == 10

    reg = _register(user["client"], issued["code"])
    assert reg["device_id"] > 0
    assert reg["device_token"].startswith("yand_")
    assert reg["user_id"] == user["id"]

    # 服务端只存 SHA-256，明文不落库
    with engine.begin() as conn:
        rows = conn.execute(text("select token_hash, name from device_agents")).fetchall()
    assert len(rows) == 1
    assert rows[0][0] != reg["device_token"] and len(rows[0][0]) == 64
    assert rows[0][1] == "办公室台式机"

    listed = user["client"].get("/api/v1/devices").json()["devices"]
    assert len(listed) == 1 and listed[0]["online"] is True
    assert listed[0]["pending_approval"] == 0
    # 配对码明文同样不落库
    with engine.begin() as conn:
        code_hashes = [r[0] for r in conn.execute(text("select code_hash from device_pair_codes")).fetchall()]
    assert code_hashes and issued["code"] not in code_hashes


def test_pair_code_single_use_and_expiry(client, user_factory, engine):
    user = user_factory()
    issued = _pair(user["client"], user)
    _register(user["client"], issued["code"])

    again = client.post(
        "/api/v1/agent/register",
        json={"code": issued["code"], "name": "重复使用", "platform": "windows"},
    )
    assert again.status_code == 409, again.text

    second = _pair(user["client"], user)
    with engine.begin() as conn:
        conn.execute(
            text("update device_pair_codes set expires_at = :t where used_at is null"),
            {"t": datetime.now(timezone.utc) - timedelta(minutes=1)},
        )
    expired = client.post(
        "/api/v1/agent/register",
        json={"code": second["code"], "name": "过期码", "platform": "windows"},
    )
    assert expired.status_code == 409, expired.text


def test_read_task_goes_to_queue_and_write_task_needs_approval(client, user_factory):
    user = user_factory()
    issued = _pair(user["client"], user)
    device = _register(user["client"], issued["code"])
    hid = _agent_headers(device["device_token"])

    read_task = user["client"].post(
        f"/api/v1/devices/{device['device_id']}/tasks",
        json={"kind": "env", "title": "看看机器状态", "payload": {}},
        headers=user["w"],
    )
    assert read_task.status_code == 201, read_task.text
    assert read_task.json()["status"] == "queued"

    write_task = user["client"].post(
        f"/api/v1/devices/{device['device_id']}/tasks",
        json={"kind": "command", "payload": {"command": "dir C:\\"}},
        headers=user["w"],
    )
    assert write_task.status_code == 201, write_task.text
    body = write_task.json()
    assert body["status"] == "pending_approval" and body["needs_approval"] is True
    assert body["risk"] == "write"

    # 未审批的写任务不会被设备领走：第一次 claim 只应拿到只读任务
    first = client.post("/api/v1/agent/claim", headers=hid).json()["task"]
    assert first["kind"] == "env"
    second = client.post("/api/v1/agent/claim", headers=hid).json()["task"]
    assert second is None, "未审批的写任务不应进入设备队列"


def test_approve_then_execute_and_report_result(client, user_factory):
    user = user_factory()
    issued = _pair(user["client"], user)
    device = _register(user["client"], issued["code"])
    hid = _agent_headers(device["device_token"])

    created = user["client"].post(
        f"/api/v1/devices/{device['device_id']}/tasks",
        json={"kind": "read_file", "payload": {"path": "C:\\Users\\Administrator\\note.txt"}},
        headers=user["w"],
    ).json()
    uid = created["task_uid"]

    claimed = client.post("/api/v1/agent/claim", headers=hid).json()["task"]
    assert claimed["task_uid"] == uid and claimed["status"] == "running"
    assert claimed["payload"]["path"].endswith("note.txt")

    done = client.post(
        f"/api/v1/agent/tasks/{uid}/result",
        json={"status": "succeeded", "result": "文件内容：你好，盐AI", "exit_code": 0},
        headers=hid,
    )
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "succeeded"

    detail = user["client"].get(f"/api/v1/devices/tasks/{uid}").json()
    assert detail["result"] == "文件内容：你好，盐AI"
    assert detail["finished_at"] is not None

    replay = client.post(
        f"/api/v1/agent/tasks/{uid}/result",
        json={"status": "succeeded", "result": "重复回传"},
        headers=hid,
    )
    assert replay.status_code == 409, replay.text


def test_write_task_approval_reject_and_cancel(client, user_factory):
    user = user_factory()
    issued = _pair(user["client"], user)
    device = _register(user["client"], issued["code"])
    base = f"/api/v1/devices/{device['device_id']}/tasks"

    to_approve = user["client"].post(
        base, json={"kind": "write_file", "payload": {"path": "C:\\tmp\\a.txt", "content": "x"}}, headers=user["w"]
    ).json()
    ok = user["client"].post(
        f"/api/v1/devices/tasks/{to_approve['task_uid']}/approve", json={"note": "允许写入"}, headers=user["w"]
    )
    assert ok.status_code == 200 and ok.json()["status"] == "queued"
    assert ok.json()["approval_note"] == "允许写入"

    to_reject = user["client"].post(
        base, json={"kind": "delete_file", "payload": {"path": "C:\\tmp\\b.txt"}}, headers=user["w"]
    ).json()
    rejected = user["client"].post(
        f"/api/v1/devices/tasks/{to_reject['task_uid']}/reject", json={}, headers=user["w"]
    )
    assert rejected.json()["status"] == "rejected"

    to_cancel = user["client"].post(
        base, json={"kind": "publish", "payload": {"target": "issue#1", "summary": "结果"}}, headers=user["w"]
    ).json()
    canceled = user["client"].post(f"/api/v1/devices/tasks/{to_cancel['task_uid']}/cancel", headers=user["w"])
    assert canceled.json()["status"] == "canceled"

    # 已拒绝/已取消的任务再审批一律 409
    again = user["client"].post(
        f"/api/v1/devices/tasks/{to_reject['task_uid']}/approve", json={}, headers=user["w"]
    )
    assert again.status_code == 409


def test_revoke_device_invalidates_token_and_cancels_tasks(client, user_factory, engine):
    user = user_factory()
    issued = _pair(user["client"], user)
    device = _register(user["client"], issued["code"])
    hid = _agent_headers(device["device_token"])

    task = user["client"].post(
        f"/api/v1/devices/{device['device_id']}/tasks",
        json={"kind": "env", "payload": {}},
        headers=user["w"],
    ).json()

    rev = user["client"].delete(f"/api/v1/devices/{device['device_id']}", headers=user["w"])
    assert rev.status_code == 200 and rev.json()["revoked"] is True

    assert client.post("/api/v1/agent/claim", headers=hid).status_code == 401
    assert client.post("/api/v1/agent/heartbeat", headers=hid).status_code == 401

    detail = user["client"].get(f"/api/v1/devices/tasks/{task['task_uid']}").json()
    assert detail["status"] == "canceled"
    with engine.begin() as conn:
        revoked = conn.execute(text("select revoked_at from device_agents")).scalar()
    assert revoked is not None

    # 撤销后不能再下发
    blocked = user["client"].post(
        f"/api/v1/devices/{device['device_id']}/tasks",
        json={"kind": "env", "payload": {}},
        headers=user["w"],
    )
    assert blocked.status_code == 409


def test_isolation_between_users(client, user_factory):
    owner = user_factory()
    other = user_factory()
    issued = _pair(owner["client"], owner)
    device = _register(owner["client"], issued["code"])
    task = owner["client"].post(
        f"/api/v1/devices/{device['device_id']}/tasks",
        json={"kind": "env", "payload": {}},
        headers=owner["w"],
    ).json()

    assert other["client"].get("/api/v1/devices").json()["devices"] == []
    assert other["client"].delete(f"/api/v1/devices/{device['device_id']}", headers=other["w"]).status_code == 404
    assert other["client"].get(f"/api/v1/devices/tasks/{task['task_uid']}").status_code == 404
    assert other["client"].post(
        f"/api/v1/devices/{device['device_id']}/tasks", json={"kind": "env", "payload": {}}, headers=other["w"]
    ).status_code == 404
    assert other["client"].post(
        f"/api/v1/devices/tasks/{task['task_uid']}/approve", json={}, headers=other["w"]
    ).status_code == 404


def test_payload_validation_and_auth_required(client, user_factory):
    user = user_factory()
    issued = _pair(user["client"], user)
    device = _register(user["client"], issued["code"])
    base = f"/api/v1/devices/{device['device_id']}/tasks"

    bad_kind = user["client"].post(base, json={"kind": "format_disk", "payload": {}}, headers=user["w"])
    assert bad_kind.status_code == 422

    missing = user["client"].post(base, json={"kind": "read_file", "payload": {}}, headers=user["w"])
    assert missing.status_code == 422

    huge = user["client"].post(
        base, json={"kind": "write_file", "payload": {"path": "C:\\tmp\\a.txt", "content": "x" * 20000}},
        headers=user["w"],
    )
    assert huge.status_code == 413

    # 多余字段被丢弃，不会原样进队列
    extra = user["client"].post(
        base,
        json={"kind": "env", "payload": {"run": "rm -rf /", "timeout_s": 5}},
        headers=user["w"],
    )
    assert extra.status_code == 201
    assert extra.json()["payload"] == {"timeout_s": 5}

    # 未登录用户端 401
    fresh = user_factory()["client"]
    fresh.cookies.clear()
    assert fresh.get("/api/v1/devices").status_code == 401

    # 设备端无令牌或错令牌 401
    assert client.post("/api/v1/agent/claim").status_code == 401
    assert client.post("/api/v1/agent/claim", headers=_agent_headers("yand_deadbeef")).status_code == 401
    assert client.post(
        "/api/v1/agent/claim", headers=_agent_headers("not-a-device-token")
    ).status_code == 401


def test_task_list_filters_and_heartbeat(client, user_factory):
    user = user_factory()
    issued = _pair(user["client"], user)
    device = _register(user["client"], issued["code"])
    hid = _agent_headers(device["device_token"])

    for _ in range(3):
        user["client"].post(
            f"/api/v1/devices/{device['device_id']}/tasks", json={"kind": "env", "payload": {}}, headers=user["w"]
        )
    user["client"].post(
        f"/api/v1/devices/{device['device_id']}/tasks",
        json={"kind": "command", "payload": {"command": "whoami"}},
        headers=user["w"],
    )

    all_tasks = user["client"].get("/api/v1/devices/tasks").json()
    assert len(all_tasks["tasks"]) == 4
    queued = user["client"].get("/api/v1/devices/tasks?status=queued").json()
    assert len(queued["tasks"]) == 3
    pending = user["client"].get("/api/v1/devices/tasks?status=pending_approval").json()
    assert len(pending["tasks"]) == 1

    beat = client.post("/api/v1/agent/heartbeat", headers=hid)
    assert beat.status_code == 200 and beat.json()["queued"] == 3

    me = client.get("/api/v1/agent/me", headers=hid)
    assert me.status_code == 200 and me.json()["name"] == "办公室台式机"
