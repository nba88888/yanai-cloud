"""正式包地址闸门：Android 与 iOS 共用同一脚本，这里把边界用例固定下来。"""

import importlib.util
from pathlib import Path

GATE = Path(__file__).resolve().parents[2] / "scripts" / "gate_api_base.py"
spec = importlib.util.spec_from_file_location("gate_api_base", GATE)
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)


def _accepts(url: str) -> bool:
    try:
        gate.check(url, False)
        return True
    except SystemExit:
        return False


def test_accepts_real_public_https_domain():
    assert _accepts("https://api.yanai.app")
    assert _accepts("https://api.yanai.cloud")


def test_rejects_non_https():
    assert not _accepts("http://api.yanai.app")
    assert not _accepts("ftp://api.yanai.app")
    assert not _accepts("")


def test_rejects_loopback_private_and_reserved_ip():
    for url in (
        "https://localhost",
        "https://127.0.0.1",
        "https://10.0.0.5",
        "https://192.168.1.10",
        "https://172.16.0.9",
        "https://169.254.1.1",
        "https://0.0.0.0",
    ):
        assert not _accepts(url), url


def test_rejects_example_and_reserved_domains():
    for url in (
        "https://example.com",
        "https://api.example.com",
        "https://example.net",
        "https://example.org",
        "https://printer.local",
        "https://db.internal",
        "https://x.test",
        "https://x.invalid",
        "https://x.home.arpa",
    ):
        assert not _accepts(url), url


def test_rejects_bare_host_without_dot():
    assert not _accepts("https://yanai")


def test_build_check_mode_only_requires_non_empty(capsys):
    gate.check("https://api.yanai-build-check.test", True)
    assert "构建验证模式" in capsys.readouterr().out
