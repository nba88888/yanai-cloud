# 盐AI iOS 安装包（未签名 IPA，供全能签签名安装）

## 文件
- `yanai-0.1.0-unsigned.ipa` — 未签名 IPA，可直接导入全能签签名后安装到 iPhone
- SHA256：`5d181ff265ce1c22e41ddf9eb4b12153dab1acf9b081c5dd0488660639950258`
- 大小：5,088,342 字节
- 构建来源：GitHub Actions run `52913741733`，job `163817107623`（macOS runner + Xcode 26.6，`CODE_SIGNING_ALLOWED=NO` 未签名构建）

## 包内信息（解包核验，非日志推断）
- 结构：`Payload/AI.app`（含可执行文件 `AI`、`Assets.car`、`main.jsbundle`、`Frameworks/hermes.framework`）
- Bundle ID：`com.yanai.mobile`
- 显示名：盐AI；Bundle 名 `AI`；版本 0.1.0（Build 1）
- 最低系统：iOS 15.1；设备族：iPhone + iPad（UIDeviceFamily 1,2）
- 架构：arm64（Mach-O 64-bit arm64）
- 图标：`CFBundleIcons` → `AppIcon`（AppIcon60x60 等，Assets.car 内含全套尺寸）
- 权限文案：相机 / 麦克风 / 相册，均为中文
- 签名状态：无 `_CodeSignature`、无 `embedded.mobileprovision`；`Frameworks/hermes.framework` 亦未签名（全新未签名包）

## 全能签签名安装步骤
1. 下载本目录的 `yanai-0.1.0-unsigned.ipa`，核对 SHA256 上值一致。
2. 全能签 → 导入 IPA 文件。
3. 选择你自己已持有的证书与匹配该 iPhone 的 `.mobileprovision` 描述文件（不需要把证书或密码交给任何人）。
4. 如提示需要重签内嵌框架，保持默认（全能签会自动对 `Frameworks/hermes.framework` 一并签名）。
5. 签名完成后安装；首次打开若提示"未受信任的开发者"，到「设置 → 通用 → VPN与设备管理」信任对应证书。
6. 打开 App 首屏为「配置盐AI 服务器」，填写你的正式 HTTPS 后端地址 → 点"保存并连接"（会真实请求 `/health`）→ 成功后再登录。

## 已知限制（未验证项，不当作已完成）
- 未在真机上安装验证；签名、安装、启动结果需你实测反馈。
- 未内置任何默认服务器地址；不填地址无法进入登录页（fail closed，不使用 localhost 或虚构域名）。
- 登录、聊天流式、历史、证据、文件等联网功能均尚未在真机验收。
