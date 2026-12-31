# 第十五阶段：创始人超级管理员 + 匿名身份跨设备迁移（实测记录）

日期：2026-12-31　分支：`product/mobile-foundation`

## 一、这一阶段做了什么（全部为真实代码，不是界面壳）

### 1. 创始人（唯一超级管理员）
- `users.role`：`user` / `admin` / `founder`，普通注册与访客接口固定写 `user`，客户端参数无法影响角色。
- 全库最多一个创始人：数据库部分唯一索引 `ux_users_single_founder`（`WHERE role = 'founder'`）兜底，并发也不会出现两个超管。
- 一次性初始化：`POST /api/v1/founder/init`，口令只来自服务端环境变量 `YANAI_FOUNDER_INIT_TOKEN`（至少 16 位），代码里没有任何默认账号或默认密码。
  - 未配置口令 → 503（明确中文提示，不会"放行"）
  - 口令错 → 403 并写审计 `founder_init_denied`
  - 已初始化 → 409，不允许第二个创始人
- 创始人本身不需要密码：初始化后直接用邮箱验证码登录即可（邮箱密码是可选备用方式）。
- 管理员只能由创始人授予/撤销：`POST/DELETE /api/v1/founder/admins`，管理员自己看不到运营概览，也不能再授予别人。
- 审计：初始化成功/被拒、授予/撤销管理员、迁移申请/批准/认领/越权认领，全部写 `security_events`。

### 2. 创始人终身免费
- `app/quota.py` 新增 `is_unlimited()`：`role='founder'` 时聊天与上传闸门直接放行。
- 仍然照常记录真实用量（`model_usage`），成本只进内部统计，不产生任何扣费。

### 3. 内部运营概览（成本中心地基）
- `GET /api/v1/founder/overview`（仅创始人）：用户总数/访客/正式/管理员/创始人/今日新增、设备与会话、对话/记忆/文件/存储字节、今日与本月的模型调用次数与 Token。
- 只数数量与用量，不读任何用户的聊天正文和个人记忆；`billing_enabled` 恒为 `false`。

### 4. 匿名身份跨设备迁移（旧设备扫码授权新设备）
- `device_transfer_requests` 表：只存一次性口令与认领密匙的 HMAC 哈希，明文只在发起时返回一次。
- 流程：新设备 `POST /auth/device-transfer/request` → 旧设备 `GET .../{code}` 预览 → 旧设备登录态 `POST .../{code}/approve` → 新设备 `POST .../{code}/claim` 换到**同一个 `user_id`** 的新会话。
- 口令 5 分钟失效、只能用一次；认领密匙不匹配 → 403 且审计；已用/过期 → 409/410。
- 因为新会话挂在同一 `user_id` 上，聊天、记忆、文件、设置天然共享，没有"复制数据"的丢失风险。

### 5. 顺带修掉的一个真实缺陷
- `deps.py` 原来优先读 Cookie：网页与原生令牌并存时会串成别人的身份（测试里真实复现：管理员被识别成创始人）。
- 改为显式 `Authorization: Bearer` 优先，Cookie 仅在没带令牌时使用。

## 二、真实测试结果

后端 pytest（真实 PostgreSQL，非 mock），本轮实跑：

| 用例文件 | 结果 |
| --- | --- |
| test_phase15_founder_role.py | 9 passed |
| test_phase15_device_transfer.py | 5 passed |
| 回归：phase14 三件套 + phase13 移动端令牌 + phase15 | 42 passed（含上面 9 条） |

真实 HTTP 链路（uvicorn + 真实库，开发环境）：

```
health              200 {"ok":true,"service":"yanai-api","environment":"development"}
创始人状态           200 initialized=False
初始化              200 role=founder
再次初始化           409 创始人已经初始化过，不能再次初始化
创始人邮箱验证码登录  200 user_id=178
运营概览（创始人）    200 billing=False founders=1 users=178
匿名访客             201 user_id=179 is_guest=True
新设备发起迁移        201 code=D8VL-SCP4 qr=yanai://device-transfer?code=D8VL-SCP4
旧设备预览           200 新 iPhone / 剩余 299 秒
旧设备批准           200 已授权
新设备认领           200 同一身份=True，refresh_token 有
新设备读旧设备对话    200 ["旧设备说：记住我叫盐"]
重复认领             409
```

## 三、还没做的（如实标注）

- 移动端界面还没接入"扫码授权新设备"入口（接口已可用，UI 属于下一轮）。
- 旧设备丢失时的邮箱找回迁移尚未实现（依赖 SMTP 配置）。
- 创始人初始化目前只有接口，管理后台页面尚未做。
- 真机安装仍未发生：正式包需要正式 HTTPS API 域名，域名尚未提供。
