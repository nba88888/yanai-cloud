# 第十四阶段：身份体系升级 + 免费额度与计费地基（2026-12-31）

## 一、先核对再动工（不重复造账号系统）

已有并直接复用的东西：

```
users                 账号主表（email 唯一、bcrypt 密码）
user_sessions         服务端会话：撤销、过期、设备数限制
login_throttle        登录失败限流与锁定
security_events       安全事件审计（register/login_failed/...）
auth_cookies.py       Web Cookie + CSRF 双提交
sessions.py           会话创建、轮换、撤销
model_usage           每次模型调用的真实用量记录
knowledge_files       文件元数据与大小
memories              长期记忆
```

所以本阶段没有新建任何"第二套账号"，只做三件事：给 users 加访客维度、加两条免密登录通道、加计量闸门。

## 二、访客体验（第一条要求）

```
POST /api/v1/auth/guest
→ 建一条 email=NULL、password_hash=NULL、is_guest=true 的用户，直接发会话
→ 返回 access_token + refresh_token（原生客户端）
```

访客可以立刻建对话、发消息、上传文件、写记忆——全部真实写入，不是演示态。

## 三、免密登录（第二、三条要求）

```
POST /api/v1/auth/email/code     发 6 位验证码（HMAC 哈希入库，10 分钟有效，最多 5 次尝试，15 分钟内最多 5 封）
POST /api/v1/auth/email/verify   校验验证码：邮箱存在就登录，不存在就建免密账号（无密码）
POST /api/v1/auth/email/link     发一次性登录链接（15 分钟、单次使用）
POST /api/v1/auth/email/link/verify  链接令牌换登录态
POST /api/v1/auth/login          邮箱密码登录保留为备用
```

邮件通道：

```
配置了 SMTP_*   → 真实发信（企业邮箱/免费邮箱授权码都可用）
未配置且非生产   → 只写日志，响应里回传 dev_code（开发联调用）
未配置且是生产   → 503「邮件服务尚未配置」，绝不假装已发送
```

## 四、保持登录与快速解锁（第四、五条要求）

```
服务端：refresh_token 30 天；POST /auth/refresh 支持 X-Refresh-Token（原生不带 Cookie 也能续期）
客户端：SecureStore 存 access+refresh；启动顺序 me → refresh → guest，不会每次打开都要求登录
生物识别：expo-local-authentication，开启后在启动时做一次面容/指纹确认，取消则停在锁定页
```

## 五、访客升级不丢数据（第六、七条要求）

升级是**同一行原地更新**：`is_guest:true → false`、写入 email、改显示名。
conversations / messages / memories / knowledge_files / model_usage 的 user_id 全部不变，因此天然不丢任何数据。

真实链路（本机 127.0.0.1:8011 实测，非模拟）：

```
1  访客：user_id=177 is_guest=True
2  建对话 18 + 发消息「升级前我说过的话」 → 201
3  发验证码（开发环境 dev_code 回传）
4  升级：user_id=177 email=e2e@example.com is_guest=False   ← 同一个 id
5  读回对话 18：title=升级前对话，messages 1 条，内容命中
6  refresh（模拟 App 重启）→ 200，新 access + 轮换后的新 refresh
7  /usage/limits → tier=free billing_enabled=False
```

## 六、预留第三方登录（第八、九条要求）

```
POST /api/v1/auth/oauth/apple/start    → 501「需要 Apple 开发者账号与 Service ID 配置，当前未启用」
POST /api/v1/auth/oauth/google/start   → 501「需要 Google Cloud OAuth 客户端配置，当前未启用」
POST /api/v1/auth/oauth/passkey/start  → 501「需要绑定正式域名与 WebAuthn 配置，当前未启用」
POST /api/v1/auth/oauth/其它/start     → 404
```

现在完全不依赖付费开发者账号；短信验证码也没有引入，不产生短信费用。

## 七、免费额度与计费地基（商业化原则第一到五条）

```
GET /api/v1/usage/limits
{
  "tier": "free",
  "billing_enabled": false,          ← 当前不收费，也不存在自动扣费
  "daily":  { calls, tokens, limit_calls=300, limit_tokens=120000, remaining_* },
  "storage":{ files, bytes, memories, limit_files=200, limit_bytes=500MB, limit_memories=2000 }
}
```

闸门位置（都只读计量，不触发任何模型调用或付费行为）：

```
聊天  POST /api/v1/chat/stream      超限 → 429「今天的免费额度已用完，明天 0 点自动恢复。当前不会产生任何费用。」
上传  POST /api/v1/knowledge/files  超限 → 429「免费存储空间已达上限，可先删除部分文件再上传。」
```

未来收费只需要在 quota.py 增加 tier 表与价格表，接口形态不用改。

## 八、明确还没做（不假装完成）

```
数据导出 / 账号注销        还没有接口，属于下一步（原则四要求备份、导出、删除）
异常调用检测与容量告警     目前只有额度硬上限，没有趋势告警与预算保护通知
SMTP 真实发信               代码已具备，但没有配置任何真实邮箱，因此"真发信"未验证
Apple / Google / Passkey   只是预留接口，未实现
生物识别真机效果            需要在 iPhone 上安装后才能验证，尚未验证
```
