# 盐AI 功能逐项核查（2026-12-31，按当前代码事实）

判定口径（严格）：
* 已实现 = 后端接口 + 真实实现路径 + 前端有可用入口
* 部分实现 = 接口存在但前端无入口，或路径不完整/未经真实验收
* 未实现 = 代码中不存在

## 1. AI 对话 / 模型接入 / 独立运行 —— 部分实现
后端：`POST /api/v1/chat/stream`（SSE 流式）、`GET /api/v1/models`、`GET /api/v1/usage/summary`；
`backend/app/llm/` 下有 registry/client/service/pricing，多厂商注册表存在。
前端：`mobile/src/screens/ChatScreen.tsx` 走 SSE 逐字渲染，有停止按钮。
缺：多模型切换 UI（接口有、界面没有）；真实模型调用未在真机验收。
未验证：真实 API Key 通道（用户未提供，不得伪造成功）。

## 2. 长期记忆与用户偏好 —— 部分实现
后端：`GET/PATCH /api/v1/memory/settings`、`/audit`、`/retrieve`、`/merge`、`PATCH/DELETE /api/v1/memory/{id}`、
`POST /api/v1/memory/{id}/approve|reject`、`/api/v1/preferences`。
前端：无记忆管理界面（0 处引用）。
结论：能力在服务端存在，用户在手机上无法操作。

## 3. 图片 / 语音 / 视频 / 文件收发与分析 —— 部分实现
文件：`/api/v1/knowledge/files`（上传、下载、删除）、`POST /files/{id}/analyze`；移动端 ChatScreen 用
`expo-document-picker` 选文件上传，已有入口。
图片：依赖已装（expo-image-picker），ChatScreen 未接入选图/拍照入口。
语音：无录音依赖、无上传入口。
视频：无选择、无上传、无播放。
结论：文件=有入口；图片=仅依赖；语音/视频=未实现。

## 4. 实时语音与多模态交互 —— 未实现
搜索 `realtime`/`webrtc`/`audio` 在 backend、mobile 里均无通话链路；无 STT/TTS 路由。

## 5. 账号 / 登录 / 注册 / 跨设备同步 —— 部分实现
后端：register / login / refresh / logout / me / change-password / token rotate，cookie 与 Bearer 双通道。
移动端：LoginScreen（注册+登录）、token 存 SecureStore、401 清理。
跨设备同步：数据都在服务端库，登录即同步；但未做多设备并发会话验收。

## 6. 办公 / 学习 / 日常助手 —— 未实现（无独立模块）
只有通用对话，没有日程、待办、文档写作等专用流程或提示词模板。

## 7. 健身 / 运动 / 健康 —— 未实现
代码中无相关模型、接口或界面。

## 8. 理财投资分析 —— 未实现
无行情、无组合、无分析接口（仅"invest"作为英文子串出现在无关代码里，不是功能）。

## 9. 彩票历史数据统计 —— 未实现
无任何彩票相关代码。该功能本身必须声明随机性、不保证中奖。

## 10. 文件管理 / 知识库 / 资料检索 —— 部分实现
后端：`/api/v1/knowledge/files` CRUD + `GET /search` + `POST /files/{id}/analyze`，切片与存储在
`backend/app/knowledge/`。
移动端：只有"上传附件随对话发送"，没有独立的知识库浏览/检索界面。

## 11. 四端统一账号与数据 —— 部分实现
已有：后端统一 API + 移动端（iOS/Android 同一代码）。
缺：Windows 客户端、网页版前端仅 `frontend/app/page.tsx` 单页壳，无实际功能。

## 12. 电脑助手与授权命令执行 —— 部分实现
后端：`/api/v1/devices`（配对码、任务下发、approve/reject/cancel、心跳、结果回收），设计上有审批门。
缺：设备端 Agent（Windows 侧程序）未实现，所以整条链路无法跑通。
未验证：真实授权执行。

## 汇总
已实现：0 项完全达标
部分实现：7 项（1、2、3、5、10、11、12）
未实现：5 项（4、6、7、8、9）
