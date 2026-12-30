"""第七阶段补充：工作台偏好的并发、隔离与"真实可用"验证。

补充的都是改前能复现的真实问题，不做形式化断言：
1. 并发首次访问偏好会在主键上撞车（多标签页/多设备同时打开）；
2. 换账号后不得看到别人的用量（界面状态里的 usage 必须清空）——后端侧对应 /usage/summary 的用户隔离；
3. 主题/壁纸/侧栏是"存服务端"而不是只存在浏览器里。
"""

import threading

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import sessionmaker

from app.models import ModelUsage, UserPreference  # noqa: E402
from app.routers.preferences import WALLPAPER_DIR, _row  # noqa: E402

PNG_1PX = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000a49444154789c6360000002000100ffff03000006000557bfabd40000000049454e44ae426082"
)


def test_concurrent_first_access_keeps_single_row(engine, user_factory, db_session):
    """并发首次访问：改前 4 个线程同时创建会抛 IntegrityError（线上表现为 500）。"""
    user = user_factory()
    uid = user["id"]
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM user_preferences WHERE user_id = :u"), {"u": uid})

    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    barrier = threading.Barrier(4)
    errors: list[str] = []

    def worker() -> None:
        s = Session()
        try:
            barrier.wait()
            row = _row(s, uid)
            assert row.user_id == uid
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{type(exc).__name__}: {exc}")
        finally:
            s.close()

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == [], errors
    db_session.expire_all()
    rows = db_session.execute(select(UserPreference).where(UserPreference.user_id == uid)).scalars().all()
    assert len(rows) == 1, "并发首访只能有一行偏好记录"
    assert rows[0].theme == "deep-space" and rows[0].wallpaper == "nebula"


def test_parallel_http_first_access_returns_200(user_factory):
    """同一个登录态下并发请求 /preferences，每个都必须 200（不能让用户看到 500）。"""
    user = user_factory()
    # 先删掉注册时自动创建的那行，制造"首次访问"
    from app.db import SessionLocal

    s = SessionLocal()
    try:
        s.execute(text("DELETE FROM user_preferences WHERE user_id = :u"), {"u": user["id"]})
        s.commit()
    finally:
        s.close()

    codes: list[int] = []
    lock = threading.Lock()

    def worker() -> None:
        res = user["client"].get("/api/v1/preferences")
        with lock:
            codes.append(res.status_code)

    threads = [threading.Thread(target=worker) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert codes == [200] * 5, codes


def test_theme_wallpaper_sidebar_all_survive_new_login(user_factory, client_factory):
    user = user_factory()
    user["client"].post("/api/v1/preferences/wallpaper",
                        files={"file": ("w.png", PNG_1PX, "image/png")}, headers=user["w"])
    body = user["client"].put("/api/v1/preferences", json={
        "theme": "glass", "wallpaper": "custom", "brightness": 96, "blur": 6,
        "transparency": 45, "sidebar_collapsed": True,
    }, headers=user["w"]).json()
    assert body["theme"] == "glass" and body["wallpaper"] == "custom"

    other = client_factory()
    assert other.post("/api/v1/auth/login",
                      json={"email": user["email"], "password": user["password"]}).status_code == 200
    fresh = other.get("/api/v1/preferences").json()
    assert (fresh["theme"], fresh["wallpaper"], fresh["brightness"], fresh["blur"]) == ("glass", "custom", 96, 6)
    assert fresh["sidebar_collapsed"] is True and fresh["has_custom_wallpaper"] is True
    # 换设备也能真的取到同一张壁纸
    assert other.get("/api/v1/preferences/wallpaper").content == PNG_1PX


def test_usage_summary_is_per_user(user_factory, db_session):
    a, b = user_factory(), user_factory()
    db_session.add(ModelUsage(user_id=a["id"], model_slug="groq/llama-3-3-70b", provider="groq",
                              prompt_tokens=10, completion_tokens=5, usage_source="provider",
                              latency_ms=120, status="ok", conversation_id=None))
    db_session.commit()

    a_usage = a["client"].get("/api/v1/usage/summary").json()
    b_usage = b["client"].get("/api/v1/usage/summary").json()
    assert a_usage["by_model"] and a_usage["by_model"][0]["calls"] == 1
    assert b_usage["by_model"] == [] and b_usage["recent"] == []
    assert a_usage["recent"][0]["model_slug"] == "groq/llama-3-3-70b"


def test_model_catalog_reports_unconnected_honestly(user_factory, monkeypatch):
    """没有配置任何 Key 时，目录必须如实说"未连接"；有 Key 才显示已连接。

    用 monkeypatch 而不是直接改 os.environ：否则会影响同一进程里其它依赖 stub Key 的用例。
    """
    user = user_factory()
    names = ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "DEEPSEEK_API_KEY",
             "MOONSHOT_API_KEY", "OPENROUTER_API_KEY", "GROQ_API_KEY")
    for name in names:
        monkeypatch.delenv(name, raising=False)
    body = user["client"].get("/api/v1/models").json()
    # 第九阶段加入了 requires_key=False 的免密钥通道：没有 Key 时它本来就可用，
    # 所以这里要求"需要 Key 的模型全部未连接"，而不是总数必须为 0。
    keyed = [m for m in body["models"] if m["requires_key"]]
    assert keyed, body["models"]
    assert all(m["configured"] is False for m in keyed)
    keyless = [m for m in body["models"] if not m["requires_key"]]
    assert all(m["configured"] is True for m in keyless)
    assert body["configured_count"] == len(keyless)
    assert body["total_count"] >= 8

    before = {m["slug"] for m in body["models"] if m["configured"]}
    monkeypatch.setenv("GROQ_API_KEY", "stub-key-groq")
    body2 = user["client"].get("/api/v1/models").json()
    after = {m["slug"] for m in body2["models"] if m["configured"]}
    # 配了 GROQ Key 后，新增可用的应当正好是 groq 厂商下的全部模型，别的厂商不能被顺带点亮
    groq = {m["slug"] for m in body2["models"] if m["provider"] == "groq"}
    assert groq, body2["models"]
    assert after - before == groq, (after - before, groq)
    assert before <= after


def test_models_endpoint_requires_login(client):
    assert client.get("/api/v1/models").status_code == 401


def test_wallpaper_replacement_is_atomic_and_confined(user_factory, db_session):
    user = user_factory()
    user["client"].post("/api/v1/preferences/wallpaper",
                        files={"file": ("a.png", PNG_1PX, "image/png")}, headers=user["w"])
    db_session.expire_all()
    first = db_session.get(UserPreference, user["id"]).custom_wallpaper
    user["client"].post("/api/v1/preferences/wallpaper",
                        files={"file": ("b.png", PNG_1PX, "image/png")}, headers=user["w"])
    db_session.expire_all()
    second = db_session.get(UserPreference, user["id"]).custom_wallpaper
    assert first != second
    stored = list((WALLPAPER_DIR / str(user["id"])).iterdir())
    assert [p.name for p in stored] == [second], "替换后旧文件必须已经删掉"


def test_wallpaper_path_traversal_rejected(user_factory, db_session):
    from app.routers.preferences import _wallpaper_path

    user = user_factory()
    for bad in ("../../etc/passwd", "abc.png", "0" * 32 + ".exe", "0" * 32):
        with pytest.raises(Exception) as exc:
            _wallpaper_path(user["id"], bad)
        assert "壁纸不存在" in str(exc.value)
