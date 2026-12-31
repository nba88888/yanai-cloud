#!/usr/bin/env bash
# 盐AI iOS 安装包核验脚本（macOS / Linux 通用，无需 Xcode）
#
# 用法：
#   ./verify-ipa.sh <ipa 路径>
#
# 检查项：Payload 结构、Bundle ID、最低系统版本、权限文案、图标、启动图、
#         Mach-O 清单（需要重签的二进制）、签名状态。
set -euo pipefail

IPA="${1:-}"
if [ -z "$IPA" ] || [ ! -f "$IPA" ]; then
  echo "用法: $0 <ipa 路径>" >&2
  exit 2
fi

echo "== 文件 =="
ls -l "$IPA"
if command -v sha256sum >/dev/null 2>&1; then
  sha256sum "$IPA"
else
  shasum -a 256 "$IPA"
fi

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

unzip -q -o "$IPA" -d "$WORK/ext"
APP="$(find "$WORK/ext/Payload" -maxdepth 1 -name '*.app' | head -n 1)"
if [ -z "$APP" ]; then
  echo "错误: 找不到 Payload/*.app，IPA 结构不合法" >&2
  exit 1
fi
echo "== 结构 =="
echo "app = ${APP#$WORK/ext/}"

python3 - "$APP" <<'PY'
import os, plistlib, sys
app = sys.argv[1]
plist = os.path.join(app, "Info.plist")
d = plistlib.load(open(plist, "rb"))
print("Bundle ID        :", d.get("CFBundleIdentifier"))
print("显示名           :", d.get("CFBundleDisplayName"))
print("Bundle 名        :", d.get("CFBundleName"))
print("版本             :", d.get("CFBundleShortVersionString"), "(", d.get("CFBundleVersion"), ")")
print("最低系统         :", d.get("MinimumOSVersion"))
print("设备族           :", d.get("UIDeviceFamily"))
print("可执行文件       :", d.get("CFBundleExecutable"), "存在:", os.path.exists(os.path.join(app, d.get("CFBundleExecutable",""))))
print("启动图           :", d.get("UILaunchStoryboardName"))
icons = d.get("CFBundleIcons", {}).get("CFBundlePrimaryIcon", {})
print("图标             :", icons.get("CFBundleIconName"), icons.get("CFBundleIconFiles"))
perms = {k: v for k, v in d.items() if k.endswith("UsageDescription")}
print("权限文案:")
for k, v in sorted(perms.items()):
    print("  -", k, "=", v)
print("已签名(_CodeSignature):", os.path.exists(os.path.join(app, "_CodeSignature")))
print("描述文件(embedded.mobileprovision):", os.path.exists(os.path.join(app, "embedded.mobileprovision")))
frameworks = os.listdir(os.path.join(app, "Frameworks")) if os.path.isdir(os.path.join(app, "Frameworks")) else []
print("内嵌 Framework   :", frameworks)
PY

echo "== 需要重签的 Mach-O =="
find "$APP" -type f -exec file {} + 2>/dev/null | grep 'Mach-O' | sed "s|$WORK/ext/||" | sed 's/:.*Mach-O/  ->  Mach-O/' || true

echo "== 结论 =="
if [ -e "$APP/_CodeSignature" ]; then
  echo "该包已带签名；如需换证书，全能签会重新签名。"
else
  echo "该包为未签名包，可直接导入全能签用你自己的证书签名。"
fi
echo "提示：体量小的内嵌 framework（如 hermes.framework）必须一并重签，全能签默认会处理，"
echo "     若签名后启动闪退，请在全能签里开启『同时签名 Framework / 深度签名』后重试。"
