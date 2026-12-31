# 图标落地核验（对真实构建产物做的检查，不是设计稿预览）

构建：GitHub Actions run 52935500919（分支 product/mobile-foundation，提交 7c772ae）
产物：BUILD-CHECK-not-for-install-ios-ipa（构建验证模式，非正式包）

## 1. 包内是否真的有新图标

```
IPA 内文件：Payload/AI.app/AppIcon60x60@2x.png（120×120，pngcrush/CgBI 格式）
Info.plist：CFBundleIconName=AppIcon，CFBundleIconFiles=[AppIcon60x60]，CFBundleIcons~ipad 含 76x76
另有 AppIcon76x76@2x~ipad.png 与 Assets.car（内含全套尺寸）
```

## 2. 包内图标与设计稿是否一致

解码 CgBI PNG（去 filter 字节、BGRA→RGBA）后与 `mobile/assets/icon.png` 缩放到同尺寸比较：

```
平均像素差：1.28 / 255        （缩放重采样带来的正常误差）
包内主色均值：RGB(25.0, 32.0, 70.1)
设计稿主色均值：RGB(25.2, 32.3, 70.7)
```

结论：构建产物里的图标就是本次设计的那张，不是 Expo 默认图标，也不是九宫格参考图。

## 3. 启动图

```
Info.plist UILaunchStoryboardName = SplashScreen
包内存在 SplashScreen.storyboardc
app.json splash.image 指向 assets/splash.png（1284×2778，深蓝底 + 居中标志）
```

## 4. 尚未验证

```
真机桌面图标观感（需要签名安装后看）    Android 启动器实际裁切效果（需要真机安装）
Windows ico 在任务栏/开始菜单的实际显示（需要打包后查看）
```
