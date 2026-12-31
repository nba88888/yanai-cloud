#!/usr/bin/env python3
"""正式包 API 地址闸门（Android 与 iOS 共用同一份校验，避免两端标准不一致）。

用法：
    python3 scripts/gate_api_base.py "<EXPO_PUBLIC_API_BASE>" "<BUILD_CHECK:0|1>"

规则：
* 正式模式（BUILD_CHECK=0）：必须是 https、主机是完整公网域名，
  禁止 localhost / 示例域名 / .local/.internal/.test 等保留后缀 / 私网、回环、链路本地、保留、组播 IP。
* 构建验证模式（BUILD_CHECK=1）：只做"地址非空"的最低要求，并打印 ::warning:: 说明产物不得当正式包安装。

退出码：0 通过；1 不通过（GitHub Actions 直接失败，不会产出假正式包）。
"""

from __future__ import annotations

import ipaddress
import sys
import urllib.parse

RESERVED_DOMAINS = ("example.com", "example.net", "example.org")
RESERVED_SUFFIXES = (".localhost", ".local", ".internal", ".test", ".example", ".invalid", ".home.arpa")


def fail(message: str) -> None:
    print(f"::error::{message}")
    raise SystemExit(1)


def check(raw: str, build_check: bool) -> None:
    url = (raw or "").strip().rstrip("/")
    if not url:
        fail("未配置正式 API 地址：正式包必须内置，不允许产出要用户手填网址的安装包")
    if build_check:
        print(f"::warning::构建验证模式，跳过公网校验（产物必须标注不得安装）：{url}")
        return

    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https":
        fail(f"正式 API 地址必须是 https://（当前 {url}）")
    host = (parsed.hostname or "").lower()
    if not host:
        fail("正式 API 地址缺少主机名")
    is_reserved_domain = host in RESERVED_DOMAINS or any(host.endswith("." + d) for d in RESERVED_DOMAINS)
    if host == "localhost" or is_reserved_domain or host.endswith(RESERVED_SUFFIXES):
        fail(f"禁止使用本机或示例/保留域名：{host}")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        if "." not in host:
            fail(f"必须是完整域名：{host}")
    else:
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
            fail(f"禁止使用内网/保留 IP：{host}")
    print(f"OK: 正式 API 地址 = {url}（https + 公网域名）")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        fail("用法：gate_api_base.py <API_BASE> [BUILD_CHECK]")
    check(sys.argv[1], len(sys.argv) > 2 and sys.argv[2] == "1")
