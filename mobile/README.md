# 盐AI 原生客户端（iOS / Android）

版本：0.1.0（Expo SDK 52 / React Native 0.76）
同一账号、同一云端数据：登录后手机与 Web 看到的是同一批对话、消息与真实性证据。

## 已实现

- 原生登录 / 注册：登录后拿 `access_token` 存进 `expo-secure-store`，之后所有请求走 `Authorization: Bearer`（不依赖 Cookie 罐）。
- 对话列表、新建对话、打开历史对话、消息气泡。
- 聊天流式：`expo/fetch` 读 SSE，逐事件处理 `meta / evidence / delta / truth / usage / warning / error / done`。
- 真实性：回答级等级徽标 + `[E#]` 证据引用；重开对话时通过 `/api/v1/chat/conversations/{id}/truth` 恢复；实时证据条在生成过程中就能看到。
- 无模型 Key 时如实"只存云端"，不伪造回复（后端 409 分支）。
- 文件：`expo-document-picker` 选文件 → `POST /api/v1/knowledge/files` 上传，进入知识库后可被聊天检索引用。
- 生成中可"停止"（AbortController），已生成内容仍会由服务端落库。

## 服务器地址策略

- 正式包（release）必须内置正式 HTTPS 地址：构建时通过 `EXPO_PUBLIC_API_BASE` 注入，
  由 CI 读取仓库变量 `YANAI_API_BASE`。安装后直接进登录页，**不要求用户输入网址**。
- 未注入地址时 CI 直接跳过出包（不会产出需要用户手填网址的半成品）。
- 启动即连服务器并做 `/health` 探测：失败自动重试 3 次（0.8s / 1.6s 退避），
  仍失败显示中文原因与"重新连接"按钮。
- 仅开发环境（`__DEV__`）保留手动填写地址的页面，方便本机联调。

## 运行（本机开发）

```bash
cd mobile
npm install
EXPO_PUBLIC_API_BASE=http://<你的后端地址>:8000 npx expo start
```

## 构建

```bash
# Android APK（需要 JDK 17 + Android SDK）
npx expo prebuild --platform android
cd android && ./gradlew assembleRelease
# 产物：android/app/build/outputs/apk/release/app-release.apk

# iOS（必须 macOS + Xcode 编译；全能签只能签名、不能编译）
npx expo prebuild --platform ios
# 用 Xcode 打开 ios/*.xcworkspace 编译出 .ipa，再导入全能签签名
```

## 测试

```bash
npm run typecheck
npm test        # SSE 分帧/解析、真实性等级口径（纯逻辑，无网络）
```
