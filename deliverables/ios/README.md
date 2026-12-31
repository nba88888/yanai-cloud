# 盐AI iOS 安装包（未签名 IPA，供全能签签名安装）

## 一、文件与下载
- 直接下载（不是 ZIP）：`https://raw.githubusercontent.com/nba88888/yanai-cloud/product/mobile-foundation/deliverables/ios/yanai-0.1.0-unsigned.ipa`
- 文件：`yanai-0.1.0-unsigned.ipa`，5,089,281 字节
- SHA256：`61bbf57fa432551586909de18544644c3c7c4eceb982dfb87cdd19e0c076e39e`
- 构建来源：GitHub Actions run `52926074443`（commit `52e0297`，macOS runner + Xcode 26.6，`CODE_SIGNING_ALLOWED=NO` 未签名构建，构建日志 0 条 error）
- 完整构建日志：`build-log/xcodebuild-run52926074443.log.gz`（9.4 MB 原始日志压缩，评论见 GitHub Artifact `ios-xcodebuild-log`）

## 二、包内核验（解包读取 Info.plist，非日志推断）
- 结构：`Payload/AI.app`，共 27 个文件
- Bundle ID：`com.yanai.mobile`
- 显示名：盐AI（桌面图标下显示此名）；Bundle 名 `AI`；可执行文件 `AI`
- 版本：0.1.0（Build 1）
- 最低系统：iOS 15.1；设备族 iPhone + iPad
- 启动图：`SplashScreen`（`SplashScreen.storyboardc` 存在）
- 图标：`CFBundleIcons → AppIcon`（`AppIcon60x60@2x.png`、`AppIcon76x76@2x~ipad.png`、`Assets.car` 内全套尺寸）
- 权限文案（中文）：
  - `NSCameraUsageDescription` = 盐AI 需要使用相机拍摄照片并发送给 AI 分析。
  - `NSMicrophoneUsageDescription` = 盐AI 需要使用麦克风录制语音消息与实时语音对话。
  - `NSPhotoLibraryUsageDescription` = 盐AI 需要访问相册以选择图片、视频并上传分析。
- 网络：`NSAppTransportSecurity.NSAllowsArbitraryLoads = true`（允许填写自定义服务器地址）
- 签名状态：无 `_CodeSignature`、无 `embedded.mobileprovision` → 未签名包
- 内嵌 Framework：`Frameworks/hermes.framework`（`dev.hermesengine.iphoneos`，0.12.0）

## 三、需要重签的二进制（共 2 个，全能签需保证两个都签）
1. `Payload/AI.app/AI`（主程序，Mach-O 64-bit arm64 可执行）
2. `Payload/AI.app/Frameworks/hermes.framework/hermes`（Mach-O 64-bit arm64 动态库，未签名）

> 内嵌 framework 若未一并重签，安装后点开通常秒退（签名无效）。全能签默认会做深度签名；
> 如果签名后闪退，在签名设置里开启“同时签名 Framework / 深度签名”再签一次。

## 四、全能签导入 → 签名 → 安装步骤
1. 手机或电脑下载上面的 IPA，核对 SHA256 与本文一致（可用仓库 `mobile/scripts/verify-ipa.sh` 复核）。
2. 全能签 → 「导入」→ 选择该 `.ipa` 文件（不要选 `.zip`）。
3. 进入签名配置：
   - 证书：选你自己已持有的证书（不需要把私钥/密码交给任何人）
   - 描述文件：选包含你 iPhone UDID 的 `.mobileprovision`
   - Bundle ID：保持 `com.yanai.mobile`；若描述文件是通配符也兼容
   - 打开“深度签名 / 签名 Framework”
4. 点击签名，完成后安装到设备。
5. 首次打开若提示“未受信任的开发者”：设置 → 通用 → VPN与设备管理 → 信任该证书。
6. 打开 App，首屏是「配置盐AI 服务器」：填入你的正式 HTTPS 后端地址 → 点“保存并连接”（真实请求 `/health`）→ 成功后再登录。

## 五、重要：现有 IPA 是"需要手填地址"的旧版

- 仓库里这一份 IPA 由 52e0297 之前的行为构建，首次打开会停在「配置盐AI 服务器」页。
- 之后的版本已经改为：正式包内置 API 地址、启动即连、失败自动重试；
  只有开发环境才允许手填地址。
- 由于还没有正式域名，CI 现在会跳过出包（不会产出需要手填网址的半成品）。
  拿到域名后把仓库变量 `YANAI_API_BASE` 设为 `https://你的域名` 再重跑 mobile-build，即可得到新版 IPA。

## 六、当前明确的未完成项
- 真机安装、桌面图标、启动、联网：**均未验证**（你已反馈能看到配置页，说明能打开，但尚未连上后端）。
- 未内置任何默认服务器地址，未填地址进不了登录页（fail closed，不使用 localhost 或虚构域名）。
- 登录、流式聊天、历史、证据、文件上传等联网功能尚未在真机验收。
