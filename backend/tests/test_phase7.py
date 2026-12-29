"""第七阶段：专业工作台（主题偏好、壁纸上传、账号隔离、跨设备一致）。"""

import pytest

from app.models import UserPreference  # noqa: E402
from app.routers.preferences import WALLPAPER_DIR  # noqa: E402

PNG_1PX = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000a49444154789c6360000002000100ffff03000006000557bfabd40000000049454e44ae426082"
)


@pytest.fixture(autouse=True)
def clean_wallpapers():
    WALLPAPER_DIR.mkdir(parents=True, exist_ok=True)
    before = {p.name for p in WALLPAPER_DIR.iterdir() if p.is_dir()}
    yield
    for d in [p for p in WALLPAPER_DIR.iterdir() if p.is_dir() and p.name not in before]:
        for f in d.iterdir():
            f.unlink(missing_ok=True)
        d.rmdir()


def test_default_preferences_created(user_factory, db_session):
    user = user_factory()
    out = user["client"].get("/api/v1/preferences").json()
    assert out["theme"] == "deep-space" and out["wallpaper"] == "nebula"
    assert out["brightness"] == 100 and out["blur"] == 0 and out["transparency"] == 30
    assert len(out["themes"]) == 4 and {t["id"] for t in out["themes"]} == {
        "deep-space", "glass", "future-blue", "silver"}
    row = db_session.get(UserPreference, user["id"])
    assert row is not None


def test_update_and_cross_device_persistence(user_factory, client_factory, db_session):
    user = user_factory()
    res = user["client"].put("/api/v1/preferences", json={
        "theme": "silver", "wallpaper": "aurora", "brightness": 118,
        "blur": 12, "transparency": 55, "sidebar_collapsed": True,
    }, headers=user["w"])
    assert res.status_code == 200, res.text
    body = res.json()
    assert (body["theme"], body["wallpaper"]) == ("silver", "aurora")
    assert body["brightness"] == 118 and body["sidebar_collapsed"] is True

    # 真换一台"设备"：新的 cookie 罐 + 重新登录，读到的仍是服务端这份设置
    other = client_factory()
    login = other.post("/api/v1/auth/login", json={"email": user["email"], "password": user["password"]})
    assert login.status_code == 200
    fresh = other.get("/api/v1/preferences").json()
    assert fresh["theme"] == "silver" and fresh["blur"] == 12 and fresh["sidebar_collapsed"] is True

    db_session.expire_all()
    assert db_session.get(UserPreference, user["id"]).theme == "silver"


def test_invalid_theme_and_clamp(user_factory):
    user = user_factory()
    assert user["client"].put("/api/v1/preferences", json={"theme": "rainbow"},
                              headers=user["w"]).status_code == 422
    # 超出范围在入参层就被拒绝（不静默改值）
    assert user["client"].put("/api/v1/preferences", json={"brightness": 999},
                              headers=user["w"]).status_code == 422
    body = user["client"].put("/api/v1/preferences", json={"brightness": 130, "blur": 30},
                              headers=user["w"]).json()
    assert body["brightness"] == 130 and body["blur"] == 30


def test_preferences_isolated_between_users(user_factory):
    a = user_factory()
    b = user_factory()
    a["client"].put("/api/v1/preferences", json={"theme": "future-blue"}, headers=a["w"])
    assert b["client"].get("/api/v1/preferences").json()["theme"] == "deep-space"


def test_wallpaper_upload_replace_download_delete(user_factory, db_session):
    user = user_factory()
    up = user["client"].post("/api/v1/preferences/wallpaper",
                             files={"file": ("my.png", PNG_1PX, "image/png")}, headers=user["w"])
    assert up.status_code == 201, up.text
    body = up.json()
    assert body["wallpaper"] == "custom" and body["has_custom_wallpaper"] is True

    got = user["client"].get("/api/v1/preferences/wallpaper")
    assert got.status_code == 200 and got.content == PNG_1PX

    # 替换：旧文件应被清掉，只留一份
    up2 = user["client"].post("/api/v1/preferences/wallpaper",
                              files={"file": ("new.png", PNG_1PX, "image/png")}, headers=user["w"])
    assert up2.status_code == 201
    files = [p for p in (WALLPAPER_DIR / str(user["id"])).iterdir()]
    assert len(files) == 1, "替换壁纸后旧文件必须删除"

    assert user["client"].delete("/api/v1/preferences/wallpaper", headers=user["w"]).status_code == 200
    assert user["client"].get("/api/v1/preferences/wallpaper").status_code == 404
    assert not list((WALLPAPER_DIR / str(user["id"])).iterdir())


def test_wallpaper_rejects_bad_type_magic_and_size(user_factory, monkeypatch):
    user = user_factory()
    assert user["client"].post("/api/v1/preferences/wallpaper",
                               files={"file": ("a.gif", b"GIF89a", "image/gif")},
                               headers=user["w"]).status_code == 415
    # 扩展名是 png 但内容不是图片
    assert user["client"].post("/api/v1/preferences/wallpaper",
                               files={"file": ("fake.png", b"not a png at all", "image/png")},
                               headers=user["w"]).status_code == 415
    import app.routers.preferences as pref

    monkeypatch.setattr(pref, "MAX_WALLPAPER_BYTES", 8)
    assert user["client"].post("/api/v1/preferences/wallpaper",
                               files={"file": ("big.png", PNG_1PX, "image/png")},
                               headers=user["w"]).status_code == 413


def test_wallpaper_isolated_and_auth_required(user_factory, client):
    a = user_factory()
    b = user_factory()
    a["client"].post("/api/v1/preferences/wallpaper",
                     files={"file": ("a.png", PNG_1PX, "image/png")}, headers=a["w"])
    assert b["client"].get("/api/v1/preferences/wallpaper").status_code == 404
    b["client"].post("/api/v1/preferences/wallpaper",
                     files={"file": ("b.png", PNG_1PX, "image/png")}, headers=b["w"])
    # 各自只拿到自己的那份（内容相同但文件路径不同）
    for p in (WALLPAPER_DIR / str(a["id"])).iterdir():
        assert p.parent.name == str(a["id"])
    assert client.get("/api/v1/preferences").status_code == 401
    assert client.get("/api/v1/preferences/wallpaper").status_code == 401


def test_custom_wallpaper_requires_upload_first(user_factory):
    user = user_factory()
    assert user["client"].put("/api/v1/preferences", json={"wallpaper": "custom"},
                              headers=user["w"]).status_code == 409
