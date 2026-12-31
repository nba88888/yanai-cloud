# 盐AI 品牌图标（源文件与各尺寸导出）

## 设计说明

```
形态：三段等宽几何圆弧相互交织，围成正六边形骨架，中心为负空间菱形
含义：交织 = 多模型/多设备协同；六边形 = 结构性；中心菱形 = 可被追问的"核"
配色：深蓝近黑底 #0B1220；线条 #3B82F6 → #7C3AED 蓝紫渐变；极轻内发光
约束：无文字、无字母、无 YAN AI 字样、无机器人/地球/爱心、无多余装饰
辨识：32px 下仍能看出六边形轮廓与中心空腔（见 export/preview/readability.png）
```

## 目录

```
design/icon/
├── source/mark-b.png          标志母版（透明底，1536×1536）
├── build_assets.py            一键导出各平台尺寸（Pillow）
├── export/
│   ├── ios/AppIcon-1024.png              不透明、无 alpha 通道（iOS 要求）
│   ├── android/ic_launcher_foreground-1024.png  透明前景，58% 安全区
│   ├── android/ic_launcher-512.png / ic_launcher_round-512.png
│   ├── web/icon-512/192、apple-touch-icon、favicon-32
│   ├── windows/yanai.ico（256/128/64/48/32/16 多尺寸）+ yanai-512.png
│   ├── splash/splash-1284x2778.png、splash-1242x2688.png
│   └── preview/readability.png   180/96/48/32/24 px 实际观感
└── mobile/assets/              Expo 直接引用：icon / adaptive-icon / splash / favicon / icon-mark
```

## 各平台适配

```
iOS      1024×1024、RGB 无 alpha、无圆角（系统自动裁圆角）、图形留白约 14%
Android  adaptiveIcon：foreground 透明 + backgroundColor #0B1220；图形占 58% 落在 66% 安全区内
Windows  .ico 多尺寸 16→256；深色底保证任务栏与开始菜单对比度
Web      favicon 32、PWA 192/512、apple-touch-icon 180
启动界面 1284×2778 / 1242×2688，深色底 + 居中标志
```

## 重新生成

```bash
python3 design/icon/build_assets.py
```

改母版只需替换 `source/mark-b.png`，脚本会自动裁边、居中、补安全边距并按平台规则导出
（iOS 自动转 RGB 去 alpha，Android 前景保持透明）。
