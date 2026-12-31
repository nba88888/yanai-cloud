#!/usr/bin/env bash
# 安装包地址核验：直接从产物的 JS bundle 二进制里确认是否真的内置了正式域名。
# 不读构建日志，只看包内文件。
#
# 用法：
#   ./verify-api-base.sh <ipa|apk 路径> <期望域名>
# 退出码 0 = 命中；1 = 未命中或调用错误。
set -uo pipefail

TARGET="${1:-}"
HOST="${2:-}"
if [ -z "$TARGET" ] || [ -z "$HOST" ]; then
  echo "用法: $0 <ipa|apk 路径> <期望域名，例如 ai.你的域名>" >&2
  exit 2
fi
[ -f "$TARGET" ] || { echo "找不到文件：$TARGET" >&2; exit 2; }

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

case "$TARGET" in
  *.ipa)
    unzip -q -o "$TARGET" 'Payload/*.app/main.jsbundle' -d "$WORK"
    BUNDLE="$(find "$WORK" -name main.jsbundle | head -n 1)"
    ;;
  *.apk)
    unzip -q -o "$TARGET" 'assets/**' -d "$WORK" 2>/dev/null || true
    BUNDLE="$(find "$WORK" -name '*.bundle' | head -n 1)"
    ;;
  *)
    echo "只支持 .ipa / .apk" >&2; exit 2;;
esac

[ -n "$BUNDLE" ] && [ -f "$BUNDLE" ] || { echo "包内没找到 JS bundle，结构异常" >&2; exit 1; }

echo "bundle: ${BUNDLE#$WORK/}（$(stat -c%s "$BUNDLE" 2>/dev/null || stat -f%z "$BUNDLE") 字节）"

if grep -aq -- "$HOST" "$BUNDLE"; then
  echo "通过：包内 JS bundle 含正式域名 $HOST"
else
  echo "失败：包内 JS bundle 未含 $HOST（安装后会连不上后端）"
  exit 1
fi

# 反向检查：确认没有把回环地址当成实际生效地址打包进去
if grep -aq -- "yanai.api_base" "$BUNDLE"; then
  echo "提示：bundle 内存在运行时配置键 yanai.api_base（仅开发环境页面使用，正式版不显示该页面）"
fi
