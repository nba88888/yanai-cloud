"""域名架构预留测试：Cookie 域隔离、CORS 环境变量隔离、登录链接回调派生与生产 HTTPS 强制、Caddy/模板无秘密（真实 PostgreSQL）。"""

import importlib.util
from pathlib import Path

import pytest
from fastapi import FastAPI, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.auth_cookies import clear_auth_cookies, set_auth_cookies
from app.config import Settings, settings as global_settings

REPO_ROOT = Path(__file__).resolve().parents[2]
CADDY_TEMPLATE = REPO_ROOT / "deploy" / "caddy" / "xiaobei-subdomains.caddy"
ENV_EXAMPLE = REPO_ROOT / "deploy" / "env" / "xiaobei-subdomains.env.example"

NATIVE = {"X-Device-Platform": "ios"}


def _settings(**kw) -> Settings:
    base = {"_env_file": None, "secret_key": "s" * 64}
    base.update(kw)
    return Settings(**base)


def _cookie_lines(res) -> list[str]:
    headers = res.headers
    if hasattr(headers, "get_list"):
        return headers.get_list("set-cookie")
    return headers.getlist("set-cookie")


# ---------- 1. Cookie 作用域：默认 host-only，不跨子域泄漏 ----------


def test_default_cookie_is_host_only_and_never_shared_to_sibling_subdomains(client_factory):
    c = client_factory()
    res = c.post(
        "/api/v1/auth/register",
        json={"email": "cookie-domain@example.com", "password": "yanai2026pass", "display_name": "域测试"},
        headers=NATIVE,
    )
    assert res.status_code == 201, res.text
    raw_cookies = _cookie_lines(res)
    auth_cookies = [line for line in raw_cookies if line.startswith("yanai_access=")]
    assert len(auth_cookies) == 1
    line = auth_cookies[0]
    # host-only：浏览器只会把它发给签发主机 yanai.xiaobei.wang，不会发给 kf.xiaobei.wang
    assert "domain=" not in line.lower()
    assert "Path=/" in line
    assert "HttpOnly" in line


def test_cookie_domain_and_path_are_env_configurable_and_cleared_consistently(monkeypatch):
    monkeypatch.setattr(global_settings, "cookie_domain", "yanai.example-host.test")
    monkeypatch.setattr(global_settings, "cookie_path", "/yanai")

    res = Response()
    set_auth_cookies(res, "access-token", "refresh-token", "csrf-token")
    raw = _cookie_lines(res)
    assert all("domain=yanai.example-host.test" in c.lower() and "path=/yanai" in c.lower() for c in raw)

    clear_res = Response()
    clear_auth_cookies(clear_res)
    cleared = _cookie_lines(clear_res)
    # 删除时的 path 必须与设置时一致，否则浏览器删不掉旧 Cookie
    assert all("domain=yanai.example-host.test" in c.lower() and "path=/yanai" in c.lower() for c in cleared)


def test_cookie_domain_and_path_reject_malformed_values():
    with pytest.raises(ValidationError):
        _settings(cookie_domain="evil.com; Secure")
    with pytest.raises(ValidationError):
        _settings(cookie_domain="a.com/b")
    with pytest.raises(ValidationError):
        _settings(cookie_path="no-leading-slash")
    with pytest.raises(ValidationError):
        _settings(cookie_path="/yanai;Domain=xiaobei.wang")
    # 空路径回退为 /
    assert _settings(cookie_path="").cookie_path == "/"


# ---------- 2. CORS 白名单完全由环境变量决定，不默认放行小贝域名 ----------


def _cors_app(cfg: Settings) -> FastAPI:
    app = FastAPI()
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-CSRF-Token"],
    )

    @app.get("/ping")
    def ping():
        return {"ok": True}

    return app


def test_cors_allows_configured_yanai_origin_only():
    cfg = _settings(cors_origins="https://yanai.example-host.test")
    client = TestClient(_cors_app(cfg))

    ok = client.options(
        "/ping",
        headers={
            "Origin": "https://yanai.example-host.test",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert ok.headers.get("access-control-allow-origin") == "https://yanai.example-host.test"

    # 同主域的小贝子域并不会因为“主域相同”被放行
    sibling = client.options(
        "/ping",
        headers={"Origin": "https://kf.example-host.test", "Access-Control-Request-Method": "GET"},
    )
    assert "access-control-allow-origin" not in {k.lower() for k in sibling.headers.keys()}
    assert "*" not in cfg.cors_origin_list


# ---------- 3. 登录链接/回调地址由环境变量派生，生产强制 HTTPS ----------


def test_magic_link_base_url_derivation_priority():
    explicit = _settings(
        public_web_url="https://yanai.example-host.test/yanai/",
        magic_link_base_url="https://custom.example-host.test/link/",
    )
    assert explicit.effective_magic_link_base_url == "https://custom.example-host.test/link"

    derived = _settings(public_web_url="https://yanai.example-host.test/", magic_link_base_url="")
    assert derived.effective_magic_link_base_url == "https://yanai.example-host.test/auth/link"

    subpath = _settings(public_web_url="https://example-host.test/yanai", magic_link_base_url="")
    assert subpath.effective_magic_link_base_url == "https://example-host.test/yanai/auth/link"

    fallback = _settings(public_web_url="", magic_link_base_url="")
    assert fallback.effective_magic_link_base_url.endswith("/auth/link")


def test_magic_link_sends_env_derived_https_url_in_production(client_factory, monkeypatch):
    from app.routers import auth as auth_router

    captured = {}
    monkeypatch.setattr(auth_router, "mailer_ready", lambda: True)
    monkeypatch.setattr(global_settings, "environment", "production")
    monkeypatch.setattr(global_settings, "public_web_url", "https://yanai.example-host.test")
    monkeypatch.setattr(global_settings, "magic_link_base_url", "")

    def fake_send(to: str, subject: str, body: str):
        captured["to"] = to
        captured["body"] = body

    monkeypatch.setattr(auth_router, "send_email", fake_send)

    c = client_factory()
    res = c.post(
        "/api/v1/auth/email/link",
        json={"email": "link-ok@example.com"},
        headers=NATIVE,
    )
    assert res.status_code == 200, res.text
    assert captured["to"] == "link-ok@example.com"
    assert "https://yanai.example-host.test/auth/link?token=" in captured["body"]
    assert res.json()["dev_url"] is None  # 生产环境不返回链接内容，只走邮件


def test_magic_link_rejects_non_https_base_url_in_production_before_issuing_token(client_factory, monkeypatch):
    from app.routers import auth as auth_router

    called = {"issue": False, "send": False}
    monkeypatch.setattr(auth_router, "mailer_ready", lambda: True)
    monkeypatch.setattr(global_settings, "environment", "production")
    monkeypatch.setattr(global_settings, "public_web_url", "http://insecure.example-host.test")
    monkeypatch.setattr(global_settings, "magic_link_base_url", "")

    def fake_issue(*a, **kw):
        called["issue"] = True
        return "should-not-be-issued"

    def fake_send(*a, **kw):
        called["send"] = True

    monkeypatch.setattr(auth_router, "issue_magic_link", fake_issue)
    monkeypatch.setattr(auth_router, "send_email", fake_send)

    c = client_factory()
    res = c.post(
        "/api/v1/auth/email/link",
        json={"email": "link-http@example.com"},
        headers=NATIVE,
    )
    assert res.status_code == 503, res.text
    assert "HTTPS" in res.json()["detail"]
    assert called == {"issue": False, "send": False}


# ---------- 4. 移动端 API 地址闸门与 Caddy/环境模板安全检查 ----------


def _gate():
    spec = importlib.util.spec_from_file_location("gate_api_base", REPO_ROOT / "scripts" / "gate_api_base.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_planned_https_subdomains_pass_strict_gate():
    gate = _gate()
    # 不抛异常即通过（正式模式 build_check=False）
    gate.check("https://yanai.xiaobei.wang", False)
    gate.check("https://yanai.xiaobei.wang/yanai", False)
    with pytest.raises(SystemExit):
        gate.check("http://yanai.xiaobei.wang", False)


def test_caddy_template_has_four_isolated_domains_and_no_secrets():
    text = CADDY_TEMPLATE.read_text(encoding="utf-8")
    for domain in (
        "yanai.xiaobei.wang",
        "kf.xiaobei.wang",
        "admin.yanai.xiaobei.wang",
        "admin.kf.xiaobei.wang",
    ):
        assert domain in text, domain

    # 严禁写入小贝后台秘密路径、真实服务器 IP、口令
    assert "w-8b7c83f3" not in text
    assert "/w-" not in text
    assert "154.94.236.142" not in text
    assert "0.0.0.0:" not in text

    # 盐AI 后台域必须收敛暴露面（非白名单一律 404），并带 noindex 头
    admin_start = text.index("{$YANAI_ADMIN_DOMAIN:")
    admin_block = text[admin_start:text.index("# ---- 3.", admin_start)]
    assert 'respond "Not Found" 404' in admin_block
    assert "noindex" in admin_block
    assert "/api/v1/founder/*" in admin_block

    # 小贝后台域不得出现硬编码重写秘密路径
    kf_admin_block = text[text.index("{$KF_ADMIN_DOMAIN:"):]
    assert "rewrite " not in kf_admin_block
    assert "uri replace" not in kf_admin_block


def test_env_example_defaults_keep_cookie_and_secret_safe():
    text = ENV_EXAMPLE.read_text(encoding="utf-8")
    assert "\nCOOKIE_DOMAIN=\n" in text
    assert "CORS_ORIGINS=https://yanai.xiaobei.wang" in text
    assert "CORS_ORIGINS=*" not in text
    # 模板里只有占位符，不能出现看起来像真实随机密钥的长十六进制串
    import re

    assert not re.search(r"[0-9a-f]{40,}", text, re.I)
