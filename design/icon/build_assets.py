#!/usr/bin/env python3
"""盐AI 品牌图标资产生成：从一个标志母版导出各平台所需尺寸。

设计约定（与需求一致）：
* 抽象几何交织的六边形骨架 + 负空间菱形，蓝紫渐变线条；
* 深蓝近黑底 #0B1220；
* 无文字、无字母、无机器人/地球/爱心；
* iOS 图标不带透明通道（避免 App Store 拒绝）；Android 前景图保留透明通道；
* 所有尺寸居中、留安全边距，32px 仍可辨识。

用法：
    python3 design/icon/build_assets.py
输出：
    design/icon/export/...（各平台尺寸）
    mobile/assets/{icon,adaptive-icon,splash,icon-mark,favicon}.png（Expo 直接引用）
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "design" / "icon" / "source" / "mark-b.png"
EXPORT = ROOT / "design" / "icon" / "export"
ASSETS = ROOT / "mobile" / "assets"

NAVY = (11, 18, 32, 255)          # #0B1220 深蓝近黑
GLOW = (80, 100, 255, 46)

SIZES = {
    "ios": [1024],
    "android": [1024, 512],
    "web": [512, 192, 180, 32],
    "windows": [256, 128, 64, 48, 32, 16],
}


def load_mark() -> Image.Image:
    mark = Image.open(SRC).convert("RGBA")
    bbox = mark.getbbox()
    if bbox:
        mark = mark.crop(bbox)
    side = max(mark.size)
    square = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    square.paste(mark, ((side - mark.width) // 2, (side - mark.height) // 2), mark)
    return square


def with_background(mark: Image.Image, size: int, ratio: float, rounded: bool = False) -> Image.Image:
    """深蓝底 + 居中标志（ratio 为标志占边长比例）。"""
    canvas = Image.new("RGBA", (size, size), NAVY)
    # 中心柔和光晕，提升质感但保持克制
    glow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(glow)
    r = int(size * 0.34)
    d.ellipse((size // 2 - r, size // 2 - r, size // 2 + r, size // 2 + r), fill=GLOW)
    canvas = Image.alpha_composite(canvas, glow.filter(ImageFilter.GaussianBlur(size * 0.08)))
    m = int(size * ratio)
    resized = mark.resize((m, m), Image.LANCZOS)
    canvas.paste(resized, ((size - m) // 2, (size - m) // 2), resized)
    if rounded:
        mask = Image.new("L", (size, size), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, size - 1, size - 1), radius=int(size * 0.22), fill=255)
        out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        out.paste(canvas, (0, 0), mask)
        canvas = out
    return canvas


def transparent_foreground(mark: Image.Image, size: int, ratio: float) -> Image.Image:
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    m = int(size * ratio)
    resized = mark.resize((m, m), Image.LANCZOS)
    canvas.paste(resized, ((size - m) // 2, (size - m) // 2), resized)
    return canvas


def splash(mark: Image.Image, w: int, h: int) -> Image.Image:
    canvas = Image.new("RGBA", (w, h), NAVY)
    glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(glow)
    r = int(w * 0.42)
    d.ellipse((w // 2 - r, h // 2 - r, w // 2 + r, h // 2 + r), fill=GLOW)
    canvas = Image.alpha_composite(canvas, glow.filter(ImageFilter.GaussianBlur(w * 0.1)))
    m = int(w * 0.34)
    resized = mark.resize((m, m), Image.LANCZOS)
    canvas.paste(resized, ((w - m) // 2, (h - m) // 2), resized)
    return canvas


def save(img: Image.Image, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path)
    print(f"  {path.relative_to(ROOT)}")


def main() -> None:
    if not SRC.exists():
        raise SystemExit(f"缺少标志母版：{SRC}")
    mark = load_mark()

    print("导出 iOS（不透明、无 alpha 通道，1024）")
    for s in SIZES["ios"]:
        save(with_background(mark, s, 0.72).convert("RGB"), EXPORT / "ios" / f"AppIcon-{s}.png")

    print("导出 Android（前景透明 + 背景色）")
    save(transparent_foreground(mark, 1024, 0.72), EXPORT / "android" / "ic_launcher_foreground-1024.png")
    save(with_background(mark, 512, 0.66), EXPORT / "android" / "ic_launcher-512.png")
    save(with_background(mark, 512, 0.66, rounded=True), EXPORT / "android" / "ic_launcher_round-512.png")

    print("导出 Web（favicon / PWA / apple-touch）")
    for s in SIZES["web"]:
        name = "favicon-32.png" if s == 32 else ("apple-touch-icon.png" if s == 180 else f"icon-{s}.png")
        save(with_background(mark, s, 0.78), EXPORT / "web" / name)

    print("导出 Windows（多尺寸 .ico）")
    ico_dir = EXPORT / "windows"
    ico_dir.mkdir(parents=True, exist_ok=True)
    base = with_background(mark, 256, 0.7)
    base.save(ico_dir / "yanai.ico", sizes=[(s, s) for s in SIZES["windows"]])
    print(f"  {ico_dir.relative_to(ROOT)}/yanai.ico")
    save(with_background(mark, 512, 0.7), ico_dir / "yanai-512.png")

    print("导出启动界面（iPhone / Android 竖屏）")
    save(splash(mark, 1284, 2778), EXPORT / "splash" / "splash-1284x2778.png")
    save(splash(mark, 1242, 2688), EXPORT / "splash" / "splash-1242x2688.png")

    print("导出可读性样张（同一标志在 180/96/48/32/24 px 下的实际观感）")
    strip_w, strip_h = 720, 220
    strip = Image.new("RGBA", (strip_w, strip_h), NAVY)
    x = 24
    for s in [180, 96, 48, 32, 24]:
        icon = with_background(mark, s, 0.72).resize((s, s), Image.LANCZOS)
        strip.paste(icon, (x, (strip_h - s) // 2), icon)
        x += s + 28
    save(strip, EXPORT / "preview" / "readability.png")

    print("写入 mobile/assets（Expo 引用）")
    # iOS 图标要求不带 alpha 通道，否则上传/安装会被拒
    save(with_background(mark, 1024, 0.72).convert("RGB"), ASSETS / "icon.png")
    save(transparent_foreground(mark, 1024, 0.72), ASSETS / "adaptive-icon.png")
    save(with_background(mark, 512, 0.72).convert("RGB"), ASSETS / "icon-mark.png")
    save(with_background(mark, 48, 0.78), ASSETS / "favicon.png")
    save(splash(mark, 1284, 2778), ASSETS / "splash.png")
    print("完成。")


if __name__ == "__main__":
    main()
