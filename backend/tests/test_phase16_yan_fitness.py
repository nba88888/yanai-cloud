"""YAN FITNESS：健身 + 饮食统一数据中心的真实行为测试（真实 PostgreSQL）。"""

import os

os.environ.setdefault("SECRET_KEY", "test-secret-key-0123456789abcdef0123456789abcdef")

from datetime import date, timedelta  # noqa: E402

from app.fitness import engine  # noqa: E402

NATIVE = {"X-Device-Platform": "ios"}


def _guest(c):
    res = c.post("/api/v1/auth/guest", headers=NATIVE)
    assert res.status_code == 201, res.text
    return res.json()


def _h(body):
    return {"Authorization": f"Bearer {body['access_token']}", **NATIVE}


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


def _weight(c, auth, kg, day=None):
    res = c.post(
        "/api/v1/fitness/measurements",
        json={"weight_kg": kg, "measured_at": (day or date.today()).isoformat()},
        headers=_h(auth),
    )
    return res


# ---------- 引擎纯函数 ----------


def test_engine_bmr_and_targets_are_consistent():
    bmr = engine.bmr_mifflin("male", 80, 175, 35)
    assert 1600 < bmr < 1900
    female = engine.bmr_mifflin("female", 80, 175, 35)
    assert female < bmr
    total = engine.tdee(bmr, "moderate")
    assert total > bmr
    target = engine.daily_nutrition_target(
        sex="male", weight_kg=80, height_cm=175, age=35, activity_level="moderate", goal="lose_fat"
    )
    assert target["kcal"] < round(total)
    assert target["protein_g"] >= round(2.0 * 80) - 1
    macros_kcal = target["protein_g"] * 4 + target["carbs_g"] * 4 + target["fat_g"] * 9
    assert abs(macros_kcal - target["kcal"]) <= 60


def test_engine_training_day_adds_calories():
    base = engine.daily_nutrition_target(
        sex="male", weight_kg=80, height_cm=175, age=35, activity_level="moderate", goal="maintain"
    )
    trained = engine.daily_nutrition_target(
        sex="male",
        weight_kg=80,
        height_cm=175,
        age=35,
        activity_level="moderate",
        goal="maintain",
        training_minutes=60,
        training_rpe=8,
    )
    assert trained["kcal"] > base["kcal"]
    assert trained["basis"]["training_bonus_kcal"] > 0
    assert "训练" in trained["basis"]["explain"]


def test_engine_progression_advice():
    assert engine.progression_advice([])["action"] == "start"
    assert engine.progression_advice([{"weight_kg": 60, "reps": 12}])["action"] == "add_weight"
    assert engine.progression_advice([{"weight_kg": 60, "reps": 9}])["action"] == "add_rep"
    assert engine.progression_advice([{"weight_kg": 60, "reps": 4}])["action"] == "hold"


def test_engine_weekly_review_flags_big_surplus():
    start = date(2026, 1, 5)
    review = engine.weekly_review(
        week_start=start,
        sessions=[{"status": "done", "duration_min": 60, "sets": [{"weight_kg": 50, "reps": 10}]}] * 3,
        meals=[{"eaten_on": (start + timedelta(days=i)).isoformat(), "kcal": 2600} for i in range(3)],
        targets=[{"target_date": (start + timedelta(days=i)).isoformat(), "kcal": 2200} for i in range(3)],
        measurements=[{"weight_kg": 80.0}, {"weight_kg": 80.4}],
        goal="lose_fat",
    )
    assert review["training"]["sessions"] == 3
    assert review["nutrition"]["avg_deviation_kcal"] == 400
    assert any("超出目标" in a for a in review["advice"])


# ---------- 授权门与档案 ----------


def test_measurement_requires_health_consent(client_factory):
    c = client_factory()
    auth = _guest(c)
    blocked = _weight(c, auth, 80)
    assert blocked.status_code == 403
    assert "授权" in blocked.json()["detail"]
    # 拒绝授权时也不能借档案接口偷偷放行
    res = c.put("/api/v1/fitness/profile", json={"height_cm": 175, "consent_health": False}, headers=_h(auth))
    assert res.status_code == 200
    assert res.json()["profile"]["consent_health"] is False
    assert _weight(c, auth, 80).status_code == 403


def test_profile_and_target_after_consent(client_factory):
    c = client_factory()
    auth = _guest(c)
    profile = _profile(c, auth)
    assert profile["consent_health"] is True and profile["consent_at"]
    assert _weight(c, auth, 82).status_code == 201
    target = c.get("/api/v1/fitness/nutrition/target", headers=_h(auth))
    assert target.status_code == 200, target.text
    body = target.json()
    assert body["kcal"] > 1200
    assert body["protein_g"] > 100
    assert "基础代谢" in body["basis"]["explain"]


def test_target_rebuilds_when_training_logged(client_factory):
    c = client_factory()
    auth = _guest(c)
    _profile(c, auth)
    _weight(c, auth, 82)
    before = c.get("/api/v1/fitness/nutrition/target", headers=_h(auth)).json()

    sess = c.post("/api/v1/fitness/sessions", json={"title": "腿与核心"}, headers=_h(auth))
    assert sess.status_code == 201, sess.text
    # 开始训练不再自带时长，必须在结束时录入真实时长后才会重算目标
    fin = c.post(
        f"/api/v1/fitness/sessions/{sess.json()['id']}/finish",
        json={"duration_min": 70, "rpe": 8},
        headers=_h(auth),
    )
    assert fin.status_code == 200, fin.text
    after = c.get("/api/v1/fitness/nutrition/target", headers=_h(auth)).json()
    assert after["kcal"] > before["kcal"]
    assert after["basis"]["training_minutes"] == 70


# ---------- 计划与训练记录 ----------


def test_plan_generation_uses_chinese_library_and_supersedes_old(client_factory):
    c = client_factory()
    auth = _guest(c)
    _profile(c, auth, weekly_training_days=3)
    first = c.post("/api/v1/fitness/plans", json={"days_per_week": 3}, headers=_h(auth))
    assert first.status_code == 201, first.text
    plan = first.json()
    assert len(plan["days"]) == 3
    names = [ex["name"] for day in plan["days"] for ex in day["exercises"]]
    assert names and all(any("\u4e00" <= ch <= "\u9fff" for ch in n) for n in names)

    second = c.post("/api/v1/fitness/plans", json={"days_per_week": 4}, headers=_h(auth))
    assert second.status_code == 201
    active = c.get("/api/v1/fitness/plans/active", headers=_h(auth)).json()["plan"]
    assert active["id"] == second.json()["id"]
    assert len(active["days"]) == 4


def test_set_logging_returns_progression_and_blocks_other_users(client_factory):
    c = client_factory()
    auth = _guest(c)
    _profile(c, auth)
    _weight(c, auth, 80)
    sess = c.post("/api/v1/fitness/sessions", json={"title": "上肢推"}, headers=_h(auth)).json()
    first = c.post(
        f"/api/v1/fitness/sessions/{sess['id']}/sets",
        json={"exercise_slug": "bench-press", "weight_kg": 60, "reps": 10},
        headers=_h(auth),
    )
    assert first.status_code == 201, first.text
    assert first.json()["set_no"] == 1
    assert first.json()["advice"]["action"] == "add_rep"

    # 同一动作第二组：上次 10 次仍建议加次数，组号自动递增
    second = c.post(
        f"/api/v1/fitness/sessions/{sess['id']}/sets",
        json={"exercise_slug": "bench-press", "weight_kg": 60, "reps": 10},
        headers=_h(auth),
    )
    assert second.json()["set_no"] == 2
    assert second.json()["advice"]["action"] == "add_rep"

    # 达到 12 次上限后改为加重量
    third = c.post(
        f"/api/v1/fitness/sessions/{sess['id']}/sets",
        json={"exercise_slug": "bench-press", "weight_kg": 60, "reps": 12},
        headers=_h(auth),
    )
    assert third.json()["set_no"] == 3
    assert third.json()["advice"]["action"] == "add_weight"
    assert "62.5" in third.json()["advice"]["message"]

    bad = c.post(
        f"/api/v1/fitness/sessions/{sess['id']}/sets",
        json={"exercise_slug": "not-exist", "weight_kg": 10, "reps": 5},
        headers=_h(auth),
    )
    assert bad.status_code == 400

    other = client_factory()
    other_auth = _guest(other)
    stolen = other.get(f"/api/v1/fitness/sessions/{sess['id']}", headers=_h(other_auth))
    assert stolen.status_code == 404
    injected = other.post(
        f"/api/v1/fitness/sessions/{sess['id']}/sets",
        json={"exercise_slug": "bench-press", "weight_kg": 100, "reps": 5},
        headers=_h(other_auth),
    )
    assert injected.status_code == 404


def test_exercise_library_is_available(client_factory):
    c = client_factory()
    auth = _guest(c)
    res = c.get("/api/v1/fitness/exercises", headers=_h(auth))
    assert res.status_code == 200
    items = res.json()["items"]
    assert len(items) >= 20
    squat = [i for i in items if i["slug"] == "squat-barbell"][0]
    assert squat["name"] == "杠铃深蹲"
    assert squat["instructions"] and squat["common_mistakes"]


# ---------- 饮食 ----------


def test_meal_logging_and_daily_totals(client_factory):
    c = client_factory()
    auth = _guest(c)
    _profile(c, auth)
    _weight(c, auth, 80)
    first = c.post(
        "/api/v1/fitness/meals",
        json={"title": "鸡胸肉饭", "meal_type": "lunch", "kcal": 600, "protein_g": 50, "carbs_g": 60, "fat_g": 15},
        headers=_h(auth),
    )
    assert first.status_code == 201, first.text
    second = c.post(
        "/api/v1/fitness/meals",
        json={"title": "希腊酸奶", "meal_type": "snack", "kcal": 150, "protein_g": 15, "carbs_g": 10, "fat_g": 5},
        headers=_h(auth),
    )
    assert second.status_code == 201
    day = c.get("/api/v1/fitness/nutrition", headers=_h(auth)).json()
    assert day["totals"]["kcal"] == 750
    assert len(day["meals"]) == 2
    assert "remaining" in day
    assert day["target"]["kcal"] > 0


def test_meal_cannot_be_logged_without_consent(client_factory):
    c = client_factory()
    auth = _guest(c)
    res = c.post("/api/v1/fitness/meals", json={"title": "未授权餐", "kcal": 300}, headers=_h(auth))
    assert res.status_code == 403


# ---------- 汇总、导出、删除 ----------


def test_overview_and_weekly_summary(client_factory):
    c = client_factory()
    auth = _guest(c)
    _profile(c, auth)
    _weight(c, auth, 80)
    full = c.post("/api/v1/fitness/sessions", json={"title": "全身"}, headers=_h(auth)).json()
    c.post(f"/api/v1/fitness/sessions/{full['id']}/finish", json={"duration_min": 45, "rpe": 7}, headers=_h(auth))
    overview = c.get("/api/v1/fitness/overview", headers=_h(auth)).json()
    assert overview["billing_enabled"] is False
    assert overview["latest_weight_kg"] == 80.0
    summary = c.get("/api/v1/fitness/summary/weekly", headers=_h(auth))
    assert summary.status_code == 200, summary.text
    assert summary.json()["training"]["sessions"] == 1


def test_export_is_scoped_to_current_user(client_factory):
    a = client_factory()
    a_auth = _guest(a)
    _profile(a, a_auth)
    _weight(a, a_auth, 81)
    a.post("/api/v1/fitness/meals", json={"title": "A 的早餐", "kcal": 400}, headers=_h(a_auth))

    b = client_factory()
    b_auth = _guest(b)
    bundle = b.get("/api/v1/fitness/export", headers=_h(b_auth))
    assert bundle.status_code == 200, bundle.text
    body = bundle.json()
    assert body["profile"] is None
    assert body["meals"] == [] and body["measurements"] == []
    assert "A 的早餐" not in bundle.text


def test_delete_requires_exact_confirmation_and_clears_data(client_factory):
    c = client_factory()
    auth = _guest(c)
    _profile(c, auth)
    _weight(c, auth, 80)
    c.post("/api/v1/fitness/meals", json={"title": "午餐", "kcal": 500}, headers=_h(auth))

    wrong = c.request("DELETE", "/api/v1/fitness/data", json={"confirm": "删除"}, headers=_h(auth))
    assert wrong.status_code == 400
    ok = c.request("DELETE", "/api/v1/fitness/data", json={"confirm": "删除我的健身饮食数据"}, headers=_h(auth))
    assert ok.status_code == 200, ok.text
    assert ok.json()["deleted"]["meals"] == 1

    after = c.get("/api/v1/fitness/overview", headers=_h(auth)).json()
    assert after["profile"] is None or after["profile"]["consent_health"] is False
    # 删除后仍可重新授权使用，账号本身不受影响
    re_ok = c.get("/api/v1/auth/me", headers=_h(auth))
    assert re_ok.status_code == 200


# ---------- 与 YAN AI 只读互通 ----------


def test_share_token_reads_summary_and_revocation_blocks(client_factory):
    owner = client_factory()
    auth = _guest(owner)
    _profile(c=owner, auth=auth)
    _weight(owner, auth, 80)

    issued = owner.post("/api/v1/fitness/share-tokens", json={"label": "接 YAN AI"}, headers=_h(auth))
    assert issued.status_code == 201, issued.text
    raw = issued.json()["token"]

    summary = owner.get("/api/v1/fitness/interop/summary", params={"token": raw})
    assert summary.status_code == 200, summary.text
    body = summary.json()
    assert body["user_scope"] == "只读汇总"
    assert body["latest_weight_kg"] == 80.0
    assert "weekly" in body

    listed = owner.get("/api/v1/fitness/share-tokens", headers=_h(auth)).json()["items"]
    assert listed[0]["last_used_at"] is not None

    revoke = owner.delete(f"/api/v1/fitness/share-tokens/{listed[0]['id']}", headers=_h(auth))
    assert revoke.status_code == 200
    assert owner.get("/api/v1/fitness/interop/summary", params={"token": raw}).status_code == 401
    assert owner.get("/api/v1/fitness/interop/summary", params={"token": "x" * 32}).status_code == 401


def test_share_token_cannot_be_revoked_by_other_user(client_factory):
    owner = client_factory()
    auth = _guest(owner)
    _profile(owner, auth)
    _weight(owner, auth, 80)
    issued = owner.post("/api/v1/fitness/share-tokens", json={}, headers=_h(auth)).json()
    token_row = owner.get("/api/v1/fitness/share-tokens", headers=_h(auth)).json()["items"][0]

    other = client_factory()
    other_auth = _guest(other)
    res = other.delete(f"/api/v1/fitness/share-tokens/{token_row['id']}", headers=_h(other_auth))
    assert res.status_code == 404
    assert owner.get("/api/v1/fitness/interop/summary", params={"token": issued["token"]}).status_code == 200


def test_food_catalog_and_estimate_are_real_calculations(client_factory):
    c = client_factory()
    auth = _guest(c)
    foods = c.get("/api/v1/fitness/foods", headers=_h(auth))
    assert foods.status_code == 200
    items = foods.json()["items"]
    assert len(items) >= 30
    chicken = [f for f in items if f["slug"] == "chicken-breast"][0]
    assert chicken["name"] == "鸡胸肉"

    est = c.post(
        "/api/v1/fitness/nutrition/estimate",
        json={"items": [{"slug": "chicken-breast", "grams": 200}, {"slug": "rice-cooked", "grams": 150}]},
        headers=_h(auth),
    )
    assert est.status_code == 200, est.text
    body = est.json()
    # 200g 鸡胸 266 千卡 + 150g 米饭 174 千卡 ≈ 440
    assert 430 <= body["totals"]["kcal"] <= 450
    assert body["totals"]["protein_g"] >= 50
    assert "估算" in body["disclaimer"]

    bad = c.post("/api/v1/fitness/nutrition/estimate", json={"items": [{"slug": "mystery-food", "grams": 100}]}, headers=_h(auth))
    assert bad.status_code == 400
    assert "食物库" in bad.json()["detail"]

    empty = c.post("/api/v1/fitness/nutrition/estimate", json={"items": []}, headers=_h(auth))
    assert empty.status_code == 400


def test_photo_meal_saves_items_and_counts_toward_day(client_factory):
    c = client_factory()
    auth = _guest(c)
    _profile(c, auth)
    _weight(c, auth, 80)
    est = c.post(
        "/api/v1/fitness/nutrition/estimate",
        json={"items": [{"slug": "salmon", "grams": 120}, {"slug": "broccoli", "grams": 200}]},
        headers=_h(auth),
    ).json()
    saved = c.post(
        "/api/v1/fitness/meals",
        json={
            "meal_type": "dinner",
            "source": "photo",
            "title": "三文鱼配西兰花",
            "kcal": est["totals"]["kcal"],
            "protein_g": est["totals"]["protein_g"],
            "carbs_g": est["totals"]["carbs_g"],
            "fat_g": est["totals"]["fat_g"],
            "items": [{"slug": "salmon", "grams": 120}, {"slug": "broccoli", "grams": 200}],
        },
        headers=_h(auth),
    )
    assert saved.status_code == 201, saved.text
    day = c.get("/api/v1/fitness/nutrition", headers=_h(auth)).json()
    assert day["meals"][0]["source"] == "photo"
    assert day["totals"]["protein_g"] >= 20
