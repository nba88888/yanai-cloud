"""YAN FITNESS 第二轮：当前体重口径、训练结束流程、AI 食物识别、姿态标注、Apple 健康导入（真实 PostgreSQL）。"""

import io
import os
import zipfile

os.environ.setdefault("SECRET_KEY", "test-secret-key-0123456789abcdef0123456789abcdef")

from datetime import date  # noqa: E402

from app.fitness import vision  # noqa: E402

NATIVE = {"X-Device-Platform": "ios"}
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64

HEALTH_XML = """<?xml version="1.0" encoding="UTF-8"?>
<HealthData locale="zh_CN">
  <Record type="HKQuantityTypeIdentifierBodyMass" sourceName="iPhone" unit="kg" value="78.4"
          startDate="2026-12-30 08:00:00 +0800" endDate="2026-12-30 08:00:00 +0800" uuid="uuid-weight-1"/>
  <Record type="HKQuantityTypeIdentifierBodyFatPercentage" sourceName="iPhone" unit="%" value="19.2"
          startDate="2026-12-30 08:00:00 +0800" endDate="2026-12-30 08:00:00 +0800" uuid="uuid-fat-1"/>
  <Record type="HKQuantityTypeIdentifierStepCount" sourceName="iPhone" unit="count" value="8123"
          startDate="2026-12-30 00:00:00 +0800" endDate="2026-12-30 23:59:00 +0800" uuid="uuid-step-1"/>
  <Record type="HKQuantityTypeIdentifierActiveEnergyBurned" sourceName="Watch" unit="kcal" value="420"
          startDate="2026-12-30 00:00:00 +0800" endDate="2026-12-30 23:59:00 +0800" uuid="uuid-energy-1"/>
  <Record type="HKQuantityTypeIdentifierHeartRate" sourceName="Watch" unit="count/min" value="70"
          startDate="2026-12-30 09:00:00 +0800" endDate="2026-12-30 09:00:00 +0800" uuid="uuid-hr-1"/>
</HealthData>
"""


def _guest(c):
    res = c.post("/api/v1/auth/guest", headers=NATIVE)
    assert res.status_code == 201, res.text
    return res.json()


def _h(auth):
    return {"Authorization": f"Bearer {auth['access_token']}", **NATIVE}


def _profile(c, auth, **over):
    payload = {
        "height_cm": 175,
        "birth_year": 1990,
        "sex": "male",
        "activity_level": "moderate",
        "goal": "lose_fat",
        "target_weight_kg": 72,
        "weekly_training_days": 3,
        "consent_health": True,
    }
    payload.update(over)
    res = c.put("/api/v1/fitness/profile", json=payload, headers=_h(auth))
    assert res.status_code == 200, res.text
    return res.json()["profile"]


def _weight(c, auth, kg):
    res = c.post(
        "/api/v1/fitness/measurements",
        json={"weight_kg": kg, "measured_at": date.today().isoformat()},
        headers=_h(auth),
    )
    assert res.status_code == 201, res.text
    return res.json()


def _zip_health(xml: str = HEALTH_XML) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("apple_health_export/export.xml", xml)
    return buf.getvalue()


# ---------- 1. 当前体重不能用目标体重冒充 ----------


def test_target_requires_real_weight_and_never_uses_target_weight(client_factory):
    c = client_factory()
    auth = _guest(c)
    _profile(c, auth, target_weight_kg=70)  # 只给了目标体重，没有任何测量

    res = c.get("/api/v1/fitness/nutrition/target", headers=_h(auth))
    assert res.status_code == 400, res.text
    assert "目标体重不能代替当前体重" in res.json()["detail"]

    # 再请求一次仍然失败，说明没有偷偷落库一条按目标体重算出来的目标
    again = c.get("/api/v1/fitness/nutrition/target", headers=_h(auth))
    assert again.status_code == 400

    meal = c.post(
        "/api/v1/fitness/meals", json={"title": "午餐", "kcal": 600, "protein_g": 40}, headers=_h(auth)
    )
    assert meal.status_code == 201, meal.text


def test_target_uses_measured_weight_and_reports_basis(client_factory):
    c = client_factory()
    auth = _guest(c)
    _profile(c, auth, target_weight_kg=70)
    _weight(c, auth, 92.5)

    target = c.get("/api/v1/fitness/nutrition/target", headers=_h(auth))
    assert target.status_code == 200, target.text
    body = target.json()
    # 90kg 以上体重算出的热量必须明显高于按 70kg 目标体重算出的热量
    assert body["basis"]["weight_kg"] == 92.5
    assert body["kcal"] > 2000
    overview = c.get("/api/v1/fitness/overview", headers=_h(auth)).json()
    assert overview["latest_weight_kg"] == 92.5


# ---------- 2. 训练开始 / 逐组 / 结束 / 时长强度 ----------


def test_session_start_add_sets_finish_updates_duration_and_target(client_factory):
    c = client_factory()
    auth = _guest(c)
    _profile(c, auth)
    _weight(c, auth, 80)
    before = c.get("/api/v1/fitness/nutrition/target", headers=_h(auth)).json()
    assert before["basis"]["training_minutes"] == 0

    start = c.post("/api/v1/fitness/sessions", json={"title": "推日"}, headers=_h(auth))
    assert start.status_code == 201, start.text
    sid = start.json()["id"]

    # 开始时不产生训练消耗：目标不应被重算
    assert c.get("/api/v1/fitness/nutrition/target", headers=_h(auth)).json()["kcal"] == before["kcal"]

    active = c.get("/api/v1/fitness/sessions/active", headers=_h(auth)).json()["active"]
    assert active["id"] == sid
    assert active["status"] == "in_progress"

    for weight, reps in ((60, 10), (60, 9), (62.5, 6)):
        res = c.post(
            f"/api/v1/fitness/sessions/{sid}/sets",
            json={"exercise_slug": "bench-press", "weight_kg": weight, "reps": reps},
            headers=_h(auth),
        )
        assert res.status_code == 201, res.text
    detail = c.get(f"/api/v1/fitness/sessions/{sid}", headers=_h(auth)).json()
    assert len(detail["sets"]) == 3

    fin = c.post(
        f"/api/v1/fitness/sessions/{sid}/finish",
        json={"duration_min": 55, "rpe": 8, "notes": "最后两组有点顶"},
        headers=_h(auth),
    )
    assert fin.status_code == 200, fin.text
    assert fin.json()["status"] == "done"
    assert fin.json()["duration_min"] == 55

    after = c.get("/api/v1/fitness/nutrition/target", headers=_h(auth)).json()
    assert after["basis"]["training_minutes"] == 55
    assert after["kcal"] > before["kcal"]
    assert c.get("/api/v1/fitness/sessions/active", headers=_h(auth)).json()["active"] is None

    # 重复结束必须被拒绝，不能靠重复提交刷训练量
    dup = c.post(f"/api/v1/fitness/sessions/{sid}/finish", json={"duration_min": 30}, headers=_h(auth))
    assert dup.status_code == 409, dup.text


def test_finish_requires_duration_and_validates_ownership(client_factory):
    c = client_factory()
    a = _guest(c)
    _profile(c, a)
    _weight(c, a, 80)
    sid = c.post("/api/v1/fitness/sessions", json={"title": "拉日"}, headers=_h(a)).json()["id"]

    # 时长缺失 / 非法由模型层直接拦
    assert c.post(f"/api/v1/fitness/sessions/{sid}/finish", json={}, headers=_h(a)).status_code == 422
    bad = c.post(f"/api/v1/fitness/sessions/{sid}/finish", json={"duration_min": 700}, headers=_h(a))
    assert bad.status_code == 422
    bad_rpe = c.post(
        f"/api/v1/fitness/sessions/{sid}/finish", json={"duration_min": 40, "rpe": 11}, headers=_h(a)
    )
    assert bad_rpe.status_code == 422

    b = _guest(c)
    _profile(c, b)
    other = c.post(f"/api/v1/fitness/sessions/{sid}/finish", json={"duration_min": 40}, headers=_h(b))
    assert other.status_code == 404, other.text

    # 取消后再结束必须被拒
    assert c.post(f"/api/v1/fitness/sessions/{sid}/skip", headers=_h(a)).status_code == 200
    assert c.post(f"/api/v1/fitness/sessions/{sid}/finish", json={"duration_min": 40}, headers=_h(a)).status_code == 409
    after = c.get("/api/v1/fitness/nutrition/target", headers=_h(a)).json()
    assert after["basis"]["training_minutes"] == 0


# ---------- 3. AI 食物识别：未配置就明确不可用 ----------


def test_capabilities_report_honest_state(client_factory, monkeypatch):
    c = client_factory()
    auth = _guest(c)
    caps = c.get("/api/v1/fitness/capabilities", headers=_h(auth)).json()
    assert caps["ai_food_vision"]["available"] is False
    assert caps["ai_food_vision"]["provider"] is None
    assert caps["pose_analysis"]["available"] is False
    assert "未接入" in caps["pose_analysis"]["note"]
    assert caps["apple_health"]["available"] is True
    assert caps["apple_health"]["mode"] == "export_file"


def test_recognize_without_vision_configured_returns_503_and_saves_nothing(client_factory):
    c = client_factory()
    auth = _guest(c)
    _profile(c, auth)
    _weight(c, auth, 80)
    res = c.post(
        "/api/v1/fitness/nutrition/recognize",
        files={"file": ("meal.png", PNG, "image/png")},
        headers=_h(auth),
    )
    assert res.status_code == 503, res.text
    assert "未配置视觉模型" in res.json()["detail"]
    assert c.get("/api/v1/fitness/nutrition", headers=_h(auth)).json()["meals"] == []


def test_recognize_rejects_wrong_file_type(client_factory, monkeypatch):
    monkeypatch.setattr(vision.settings, "fitness_vision_api_key", "test-key")
    c = client_factory()
    auth = _guest(c)
    res = c.post(
        "/api/v1/fitness/nutrition/recognize",
        files={"file": ("note.txt", b"hello", "text/plain")},
        headers=_h(auth),
    )
    assert res.status_code == 400, res.text


def test_food_response_parser_maps_library_and_marks_unknown():
    parsed = vision.parse_food_response(
        '{"items":[{"name":"米饭","grams":150,"confidence":0.9},{"name":"神秘酱汁","grams":30}]}'
    )
    assert parsed["requires_confirmation"] is True
    first, second = parsed["items"]
    assert first["slug"] == "rice-cooked" and first["in_library"] is True
    assert first["grams"] == 150
    assert second["slug"] is None and second["in_library"] is False


def test_food_response_parser_rejects_non_json():
    import pytest
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc:
        vision.parse_food_response("我看不出这是什么")
    assert exc.value.status_code == 502


def test_recognize_with_fake_provider_returns_candidates(client_factory, monkeypatch):
    """配置了模型时走真实解析分支（用假的 HTTP 传输，不产生任何外部调用与费用）。"""
    import httpx

    monkeypatch.setattr(vision.settings, "fitness_vision_api_key", "test-key")

    def fake_request(payload):
        assert payload["model"] == vision.settings.fitness_vision_model
        assert payload["messages"][0]["content"][1]["image_url"]["url"].startswith("data:image/png;base64,")
        body = {
            "choices": [
                {
                    "message": {
                        "content": '{"items":[{"name":"鸡胸肉","grams":180,"confidence":0.86}]}'
                    }
                }
            ]
        }
        return httpx.Response(
            200, json=body, request=httpx.Request("POST", "https://example.invalid/chat/completions")
        )

    monkeypatch.setattr(vision, "request_chat", fake_request)
    c = client_factory()
    auth = _guest(c)
    _profile(c, auth)
    _weight(c, auth, 80)
    res = c.post(
        "/api/v1/fitness/nutrition/recognize",
        files={"file": ("lunch.png", PNG, "image/png")},
        headers=_h(auth),
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["requires_confirmation"] is True
    assert body["items"][0]["slug"] == "chicken-breast"
    # 识别结果不自动记账
    assert c.get("/api/v1/fitness/nutrition", headers=_h(auth)).json()["meals"] == []


def test_pose_analysis_is_explicitly_not_implemented(client_factory):
    c = client_factory()
    auth = _guest(c)
    res = c.post("/api/v1/fitness/vision/pose-analysis", headers=_h(auth))
    assert res.status_code == 501, res.text
    assert "尚未实现" in res.json()["detail"]


# ---------- 4. Apple 健康导入 ----------


def test_apple_health_import_is_idempotent_and_feeds_weight(client_factory):
    c = client_factory()
    auth = _guest(c)
    _profile(c, auth, target_weight_kg=70)
    assert c.get("/api/v1/fitness/nutrition/target", headers=_h(auth)).status_code == 400

    first = c.post(
        "/api/v1/fitness/health/import",
        files={"file": ("export.zip", _zip_health(), "application/zip")},
        headers=_h(auth),
    )
    assert first.status_code == 201, first.text
    body = first.json()
    assert body["imported"] == 4  # 心率不在读取范围，不会被导入
    assert "heart_rate" not in body["by_type"]
    assert body["by_type"]["weight_kg"] == 1
    assert body["by_type"]["steps"] == 1
    assert body["measurements_created"] == 1

    target = c.get("/api/v1/fitness/nutrition/target", headers=_h(auth))
    assert target.status_code == 200, target.text
    assert target.json()["basis"]["weight_kg"] == 78.4

    again = c.post(
        "/api/v1/fitness/health/import",
        files={"file": ("export.zip", _zip_health(), "application/zip")},
        headers=_h(auth),
    )
    assert again.status_code == 201
    assert again.json()["imported"] == 0
    assert again.json()["skipped_duplicated"] == 4
    assert again.json()["measurements_created"] == 0

    samples = c.get("/api/v1/fitness/health/samples", headers=_h(auth)).json()["items"]
    assert len(samples) == 4
    assert {s["sample_type"] for s in samples} == {
        "weight_kg",
        "body_fat_pct",
        "steps",
        "active_energy_kcal",
    }


def test_apple_health_import_accepts_plain_xml(client_factory):
    c = client_factory()
    auth = _guest(c)
    _profile(c, auth)
    res = c.post(
        "/api/v1/fitness/health/import",
        files={"file": ("export.xml", HEALTH_XML.encode(), "text/xml")},
        headers=_h(auth),
    )
    assert res.status_code == 201, res.text
    assert res.json()["imported"] == 4


def test_apple_health_import_requires_consent(client_factory):
    c = client_factory()
    auth = _guest(c)
    _profile(c, auth, consent_health=False)
    res = c.post(
        "/api/v1/fitness/health/import",
        files={"file": ("export.zip", _zip_health(), "application/zip")},
        headers=_h(auth),
    )
    assert res.status_code == 403, res.text


def test_apple_health_import_rejects_broken_archive(client_factory):
    c = client_factory()
    auth = _guest(c)
    _profile(c, auth)
    res = c.post(
        "/api/v1/fitness/health/import",
        files={"file": ("export.zip", b"PK\x03\x04broken", "application/zip")},
        headers=_h(auth),
    )
    assert res.status_code == 400, res.text


def test_apple_health_samples_can_be_deleted_by_owner(client_factory):
    c = client_factory()
    a = _guest(c)
    _profile(c, a)
    c.post(
        "/api/v1/fitness/health/import",
        files={"file": ("export.zip", _zip_health(), "application/zip")},
        headers=_h(a),
    )
    b = _guest(c)
    _profile(c, b)
    # 另一个用户看不到也删不掉别人的样本
    assert c.get("/api/v1/fitness/health/samples", headers=_h(b)).json()["items"] == []
    assert c.delete("/api/v1/fitness/health/samples", headers=_h(b)).json()["deleted"] == 0
    assert len(c.get("/api/v1/fitness/health/samples", headers=_h(a)).json()["items"]) == 4
    assert c.delete("/api/v1/fitness/health/samples", headers=_h(a)).json()["deleted"] == 4
    assert c.get("/api/v1/fitness/health/samples", headers=_h(a)).json()["items"] == []
