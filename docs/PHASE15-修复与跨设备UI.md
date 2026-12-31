# 第十五阶段（第二轮）：测试/工作流修复 + 跨设备迁移 UI

日期：2026-12-31　分支：`product/mobile-foundation`

## 一、按用户指出的问题逐条修复

1. **迁移测试写死版本号**：`backend/tests/test_phase9_truthfulness_migration.py` 不再比较 `a1c9e7f20b31`，
   改为用 Alembic `ScriptDirectory` 动态读取当前唯一 head（同时断言"只有一个 head"）。没有回退任何迁移。
2. **iOS 构建的校验比 Android 松**：抽出 `scripts/gate_api_base.py` 作为唯一标准，两个 job 都调用它。
   正式模式拒绝：非 https、localhost、示例域（含 `api.example.com` 这类子域）、`.local/.internal/.test/.example/.invalid/.home.arpa`、
   私网/回环/链路本地/保留/组播/未指定 IP、没有点的主机名。构建验证模式只做"非空"检查并打印 `::warning::` 不得安装。
3. **`/api/v1/founder/status` 泄露创始人邮箱**：改为只返回 `initialized` / `can_initialize`，并补测试断言响应里不含邮箱。
4. **并发与越权**：
   - 创始人初始化并发：数据库唯一索引 + `IntegrityError` → 409，真跑双线程验证"一成一败、库里只有一个创始人"。
   - 设备迁移并发认领：`UPDATE ... WHERE status='approved'` 原子占位（rowcount 必须为 1），双线程验证只有一个 200。
   - 越权：访客访问创始人概览/管理员列表/授予/撤销全部 403；访客硬塞 `role=founder` 参数后仍是 `user`。
5. **iPhone 跨设备迁移 UI（新设备侧）**：`TransferNewDeviceScreen` 真二维码 + 8 位口令 + 倒计时 + 自动轮询认领；
   过期、口令作废、网络失败都有中文提示与"重新生成"；可取消（取消即放弃本次迁移，改用新身份）。
6. **iPhone 跨设备迁移 UI（旧设备侧）**：`TransferApproveScreen` 相机扫码（无权限可手输），
   先预览"申请设备名/平台/剩余时间"，必须用户点「确认批准这台设备」才授权；可拒绝、可再来一台；过期/重复/网络失败都有提示。
7. 入口：登录页「换了新手机？用旧设备授权这台设备」→ 新设备页；聊天页账号行「授权新设备」→ 旧设备页。

## 二、真实测试与构建

后端（真实 PostgreSQL，全部测试文件，非只跑新增）：

```
第一组 69 passed（phase15 三件套 + phase14 三件套 + phase13 + password + db_reset）
第二组 63 passed（phase2/3/4/5）
第三组 28 passed（phase6/7/7_workspace）
第四组 98 passed（phase8 四件套）
第五组 75 passed（phase9 四件套 + phase12）
闸门   6 passed（scripts/gate_api_base.py 边界用例）
合计   339 passed / 0 failed / 0 skipped
```

前端：

```
npx tsc --noEmit                 通过
npx jest                        8 suites / 69 tests passed
npx expo export --platform ios  成功，_expo/static/js/ios/index-*.hbc 2.69 MB
```

闸门脚本本地实测：

```
https://api.yanai.app      → 通过
http://api.yanai.app       → 拒绝（必须 https）
https://localhost          → 拒绝
https://127.0.0.1          → 拒绝
https://192.168.1.10       → 拒绝
https://10.0.0.5           → 拒绝
https://169.254.1.1        → 拒绝
https://example.com        → 拒绝
https://api.example.com    → 拒绝（子域也拦）
https://printer.local      → 拒绝
https://yanai              → 拒绝（非完整域名）
（空）                      → 拒绝
build-check 模式           → 仅警告，标注不得安装
```

## 三、仍未完成 / 未验证

- 真机：新设备扫码→旧设备批准→认领 这条链路只在真实后端 HTTP 上验证过，iPhone 上的相机扫码与二维码显示尚未真机验证。
- 正式包：仍缺正式 HTTPS 域名，只能出"构建验证"产物（已标注不得安装）。
- SMTP 真发信、旧设备丢失的邮箱找回、创始人后台页面仍未做。
