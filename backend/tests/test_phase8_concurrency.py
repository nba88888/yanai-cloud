"""第八阶段安全复核补充测试：回执超时竞态、重复回执、领取/审批/撤销并发、命令白名单。

全部走真实 PostgreSQL，并发用多线程同时打真实 HTTP 接口，不注入任何测试后门。
"""

import threading
from datetime import datetime, timedelta, timezone

from sqlalchemy import text

from app import devices as svc


def _pair(user) -> dict:
    res = user["client"].post("/api/v1/devices/pair-code", headers=user["w"])
    assert res.status_code == 200, res.text
    return res.json()


def _register(client, code: str, capabilities: list[str] | None = None) -> dict:
    res = client.post(
        "/api/v1/agent/register",
        json={
            "code": code,
            "name": "并发测试机",
            "platform": "windows",
            "agent_version": "0.2.0",
            "capabilities": capabilities or ["env", "read_file", "list_dir", "command"],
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


def _age_if_exists(engine, uid: str, **fields) -> None:
    sql = "update device_tasks set " + ", ".join(f"{k} = :{k}" for k in fields) + " where task_uid = :uid"
    with engine.begin() as conn:
        conn.execute(text(sql), {**fields, "uid": uid})


def _task_status(user, uid: str) -> str:
    return user["client"].get(f"/api/v1/devices/tasks/{uid}").json()["status"]


# ---------------- 回执：超时拒绝 ----------------

def test_late_result_is_rejected_and_task_finalized_as_timeout(client, user_factory, engine):
    """deadline 已过再回执：不能落库成功，任务按超时规则收尾。"""
    user = user_factory()
    device = _register(client, _pair(user)["code"])
    hid = _h(device["device_token"])
    task = _make_task(user, device["device_id"], kind="write_file",
                      payload={"path": "C:\\tmp\\late.txt", "content": "x"})
    user["client"].post(f"/api/v1/devices/tasks/{task['task_uid']}/approve",
                        json={"note": "写入"}, headers=user["w"])
    claimed = client.post("/api/v1/agent/claim", headers=hid).json()["task"]
    assert claimed["task_uid"] == task["task_uid"] and claimed["deadline_at"]

    past = datetime.now(timezone.utc) - timedelta(seconds=5)
    _age_if_exists(engine, task["task_uid"], deadline_at=past)

    late = client.post(f"/api/v1/agent/tasks/{task['task_uid']}/result",
                       json={"status": "succeeded", "output": "迟到的结果"}, headers=hid)
    assert late.status_code == 409, late.text
    assert "截止时间" in late.json()["detail"]

    detail = user["client"].get(f"/api/v1/devices/tasks/{task['task_uid']}").json()
    # 写类任务超时只失败、不自动重试，且迟到结果不被采纳
    assert detail["status"] == "failed"
    assert detail["result"] is None
    assert "超时" in (detail["error"] or "")


def test_late_result_on_read_task_requeues_instead_of_accepting(client, user_factory, engine):
    """只读任务超时后回执：同样拒收，但按规则重新排队而不是直接失败。"""
    user = user_factory()
    device = _register(client, _pair(user)["code"])
    hid = _h(device["device_token"])
    task = _make_task(user, device["device_id"], kind="env")
    client.post("/api/v1/devices/tasks/%s/approve" % task["task_uid"], json={"note": "读"}, headers=user["w"])
    assert client.post("/api/v1/agent/claim", headers=hid).json()["task"]["task_uid"] == task["task_uid"]

    _age_if_exists(engine, task["task_uid"],
                   deadline_at=datetime.now(timezone.utc) - timedelta(seconds=5))
    late = client.post(f"/api/v1/agent/tasks/{task['task_uid']}/result",
                       json={"status": "succeeded"}, headers=hid)
    assert late.status_code == 409
    detail = user["client"].get(f"/api/v1/devices/tasks/{task['task_uid']}").json()
    assert detail["status"] == "queued"
    assert detail["deadline_at"] is None
    # 重新排队后能被再次领取，说明任务没被迟到结果污染
    again = client.post("/api/v1/agent/claim", headers=hid).json()["task"]
    assert again["task_uid"] == task["task_uid"] and again["attempts"] == 2


def test_concurrent_duplicate_results_only_one_accepted(client_factory, user_factory):
    """同一任务的并发重复回执：只能有一个成功，其余全部 409。"""
    user = user_factory()
    device = _register(user["client"], _pair(user)["code"])
    hid = _h(device["device_token"])
    task = _make_task(user, device["device_id"])
    user["client"].post(f"/api/v1/devices/tasks/{task['task_uid']}/approve",
                        json={"note": "读"}, headers=user["w"])
    assert user["client"].post("/api/v1/agent/claim", headers=hid).json()["task"]["task_uid"] == task["task_uid"]

    codes: list[int] = []
    barrier = threading.Barrier(3)

    def worker(i: int) -> None:
        c = client_factory()
        barrier.wait()
        r = c.post(f"/api/v1/agent/tasks/{task['task_uid']}/result",
                   json={"status": "succeeded", "output": f"worker-{i}"}, headers=hid)
        codes.append(r.status_code)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(3)]
    [t.start() for t in threads]
    [t.join() for t in threads]

    assert codes.count(200) == 1, codes
    assert codes.count(409) == 2, codes
    assert _task_status(user, task["task_uid"]) == "succeeded"


# ---------------- 领取 / 撤销 / 审批 并发 ----------------

def test_claim_after_revoke_returns_401_and_never_executes(client, user_factory):
    """设备撤销后，即使队列里还有任务也不能再领走。"""
    user = user_factory()
    device = _register(client, _pair(user)["code"])
    hid = _h(device["device_token"])
    task = _make_task(user, device["device_id"])
    user["client"].post(f"/api/v1/devices/tasks/{task['task_uid']}/approve",
                        json={"note": "读"}, headers=user["w"])
    user["client"].delete(f"/api/v1/devices/{device['device_id']}", headers=user["w"])

    res = client.post("/api/v1/agent/claim", headers=hid)
    assert res.status_code == 401
    assert _task_status(user, task["task_uid"]) == "canceled"


def test_concurrent_claim_while_revoking_leaves_no_running_task(client_factory, user_factory):
    """领取与撤销并发：不论谁先，最后都不会留下 running/queued 的任务。"""
    for _ in range(3):
        user = user_factory()
        device = _register(user["client"], _pair(user)["code"])
        hid = _h(device["device_token"])
        task = _make_task(user, device["device_id"])
        user["client"].post(f"/api/v1/devices/tasks/{task['task_uid']}/approve",
                            json={"note": "读"}, headers=user["w"])

        barrier = threading.Barrier(2)
        results: dict[str, int] = {}

        def claimer() -> None:
            c = client_factory()
            barrier.wait()
            results["claim"] = c.post("/api/v1/agent/claim", headers=hid).status_code

        def revoker() -> None:
            barrier.wait()
            results["revoke"] = user["client"].delete(
                f"/api/v1/devices/{device['device_id']}", headers=user["w"]
            ).status_code

        threads = [threading.Thread(target=claimer), threading.Thread(target=revoker)]
        [t.start() for t in threads]
        [t.join() for t in threads]

        status = _task_status(user, task["task_uid"])
        assert status not in ("running", "queued"), (results, status)
        if results["claim"] == 200:
            # 领走之后才被撤销的场景：任务必须已被撤销流程收掉
            assert status == "canceled"


def test_concurrent_approve_and_revoke_never_leaves_queued_task(client_factory, user_factory):
    """审批与撤销并发：终态只能是"已批准但随即取消"或"撤销后审批被拒"，不能残留可执行任务。"""
    for _ in range(3):
        user = user_factory()
        device = _register(user["client"], _pair(user)["code"])
        task = _make_task(user, device["device_id"], kind="write_file",
                          payload={"path": "C:\\tmp\\r.txt", "content": "y"})

        barrier = threading.Barrier(2)
        codes: dict[str, int] = {}

        def approver() -> None:
            barrier.wait()
            codes["approve"] = user["client"].post(
                f"/api/v1/devices/tasks/{task['task_uid']}/approve", json={"note": "写入"}, headers=user["w"]
            ).status_code

        def revoker() -> None:
            barrier.wait()
            codes["revoke"] = user["client"].delete(
                f"/api/v1/devices/{device['device_id']}", headers=user["w"]
            ).status_code

        threads = [threading.Thread(target=approver), threading.Thread(target=revoker)]
        [t.start() for t in threads]
        [t.join() for t in threads]

        status = _task_status(user, task["task_uid"])
        assert status == "canceled", (codes, status)
        # 撤销后设备不能再领任务
        req = client_factory().post("/api/v1/agent/claim", headers=_h(device["device_token"]))
        assert req.status_code == 401


def test_task_created_concurrently_with_revoke_is_cancelled(user_factory, client_factory):
    """下发与撤销并发：撤销完成后不能留下排队任务。"""
    for _ in range(3):
        user = user_factory()
        device = _register(user["client"], _pair(user)["code"])

        barrier = threading.Barrier(2)
        created: dict[str, object] = {}

        def creator() -> None:
            barrier.wait()
            r = user["client"].post(f"/api/v1/devices/{device['device_id']}/tasks",
                                    json={"kind": "env", "payload": {}}, headers=user["w"])
            created["code"] = r.status_code
            created["uid"] = r.json().get("task_uid") if r.status_code == 201 else None

        def revoker() -> None:
            barrier.wait()
            created["revoke"] = user["client"].delete(f"/api/v1/devices/{device['device_id']}",
                                                      headers=user["w"]).status_code

        threads = [threading.Thread(target=creator), threading.Thread(target=revoker)]
        [t.start() for t in threads]
        [t.join() for t in threads]

        tasks = user["client"].get(
            f"/api/v1/devices/tasks?device_id={device['device_id']}"
        ).json()["tasks"]
        assert all(t["status"] in ("canceled", "pending_approval") for t in tasks), tasks
        if created.get("uid"):
            assert created["code"] in (201, 409)
            assert _task_status(user, created["uid"]) in ("canceled", "pending_approval")


# ---------------- 命令安全边界 ----------------

def test_cloud_rejects_command_outside_whitelist(client, user_factory):
    user = user_factory()
    device = _register(client, _pair(user)["code"], capabilities=["command", "dangerous_command"])
    for bad in ["rm -rf /", "net user hacker P@ss /add\x0a", "curl http://evil", ""]:
        res = user["client"].post(
            f"/api/v1/devices/{device['device_id']}/tasks",
            json={"kind": "command", "payload": {"command": bad}},
            headers=user["w"],
        )
        assert res.status_code == 422, (bad, res.text)


def test_dangerous_command_requires_device_capability(client, user_factory):
    user = user_factory()
    plain = _register(client, _pair(user)["code"], capabilities=["command"])
    res = user["client"].post(
        f"/api/v1/devices/{plain['device_id']}/tasks",
        json={"kind": "command", "payload": {"command": "del C:\\tmp\\a.txt"}},
        headers=user["w"],
    )
    assert res.status_code == 422 and "dangerous_command" in res.json()["detail"]

    capable = _register(client, _pair(user)["code"], capabilities=["command", "dangerous_command"])
    ok = user["client"].post(
        f"/api/v1/devices/{capable['device_id']}/tasks",
        json={"kind": "command", "payload": {"command": "del C:\\tmp\\a.txt"}},
        headers=user["w"],
    )
    assert ok.status_code == 201, ok.text
    body = ok.json()
    assert body["risk"] == "destructive" and body["status"] == "pending_approval"


def test_read_only_command_still_needs_user_approval(client, user_factory):
    """白名单里的只读命令也不许静默执行：一律进审批门，未经用户授权不下发。"""
    user = user_factory()
    device = _register(client, _pair(user)["code"], capabilities=["command"])
    task = _make_task(user, device["device_id"], kind="command", payload={"command": "whoami"})
    assert task["status"] == "pending_approval"
    assert task["payload"]["command_name"] == "whoami"
    # 未批准前设备掏不到任务
    assert client.post("/api/v1/agent/claim", headers=_h(device["device_token"])).json()["task"] is None


def test_command_with_shell_metacharacters_is_rejected(client, user_factory):
    user = user_factory()
    device = _register(client, _pair(user)["code"], capabilities=["command", "dangerous_command"])
    for bad in ["dir C:\\tmp & whoami", "dir C:\\tmp | more", "dir %USERPROFILE%", "type C:\\a.txt; shutdown /s"]:
        res = user["client"].post(
            f"/api/v1/devices/{device['device_id']}/tasks",
            json={"kind": "command", "payload": {"command": bad}},
            headers=user["w"],
        )
        assert res.status_code == 422, (bad, res.text)


def test_command_catalog_exposed_to_frontend_is_documented():
    """白名单必须能被前端和协议文档读到，且通用解释器确实不在其中。"""
    names = set(svc.COMMAND_CATALOG)
    assert {"whoami", "dir", "type", "tasklist"} <= names
    assert {"del", "rmdir", "shutdown", "taskkill", "sc"} <= names
    read_only = {k for k, v in svc.COMMAND_CATALOG.items() if v["tier"] == "read"}
    dangerous = {k for k, v in svc.COMMAND_CATALOG.items() if v["tier"] == "dangerous"}
    assert read_only and dangerous and not (read_only & dangerous)
    assert "whoami" in read_only and "del" in dangerous and "del" not in read_only
    for interpreter in ("powershell", "cmd", "wmic", "python", "net", "reg", "format", "diskpart"):
        assert interpreter not in names, interpreter
    assert svc.DANGEROUS_CAPABILITY == "dangerous_command"
