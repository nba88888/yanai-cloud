# 免费模型清单与凭据配置（第九阶段）

> 核查日期：2026-12-29（全部依据厂商官方页面或官方接口实测，不靠记忆）。
> 本文件同时回答三件事：哪些模型真的免费、额度多少、Key 怎么安全配置。

## 一、真实可用的免费通道

| 通道 | 内部标识 | 上游模型 ID | 官方免费依据 | 额度（官方口径） |
| --- | --- | --- | --- | --- |
| OpenRouter 免费路由 | `openrouter/free` | `openrouter/free` | 官方 `/models` 接口 pricing.prompt=0、pricing.completion=0 | `:free` 变体 20 次/分；未充值满 10 信用点 50 次/日，满 10 信用点 1000 次/日 |
| GLM 5.3 | `openrouter/glm-5.3-free` | `z-ai/glm-5.3:free` | 同上（pricing 为 0，上下文 1,048,576） | 同上 |
| Nemotron 3.5 Lightning | `openrouter/nemotron-lightning-free` | `nvidia/nemotron-3.5-lightning:free` | 同上（上下文 1,000,000） | 同上 |
| Gemma 4 31B | `openrouter/gemma-4-31b-free` | `google/gemma-4-31b-it:free` | 同上（上下文 262,144） | 同上 |
| Groq GPT-OSS 120B | `groq/gpt-oss-120b` | `openai/gpt-oss-120b` | Groq 官方 Rate Limits 页 Free Plan 表 | 10 RPM / 100 RPD / 8K TPM / 200K TPD |
| Groq GPT-OSS 20B | `groq/gpt-oss-20b` | `openai/gpt-oss-20b` | 同上 | 同上 |
| Gemini 2.0 Flash | `google/gemini-2.0-flash` | `gemini-2.0-flash` | Gemini API 免费层（额度随账号变化） | 以控制台显示为准 |
| Pollinations 免密钥通道 | `pollinations/openai-fast` | `openai-fast` | 官方 APIDOCS：「Free · no signup · rate-limited」 | 同 IP 同时 1 个请求、间隔 ≥45 秒、≤100 次/日（UTC 0 点重置） |

官方出处（原文可核）：

- OpenRouter 限流：https://openrouter.ai/docs/api-reference/limits →「If you're using a free model variant (with an ID ending in :free), you can make up to 20 requests per minute… 50 :free model requests per day（未购满 10 信用点）/ 1000（购满 10 信用点）」
- OpenRouter 模型价目（实时）：https://openrouter.ai/api/v1/models → 2026-12-29 实测 491 个模型中 18 个 pricing 全为 0，其中 4 个纯文本条目已收录
- Groq 限流：https://console.groq.com/docs/rate-limits → Free Plan 表（`openai/gpt-oss-120b` 10 RPM / 100 RPD / 8K TPM / 200K TPD）
- Groq 模型性质：https://console.groq.com/docs/models → `llama-3.3-70b-versatile` 已标 Enterprise / Contact Sales，**不在免费计划**，因此本阶段把它改为付费处理
- Pollinations：https://github.com/pollinations/pollinations/blob/master/APIDOCS.md →「Free · no signup · rate-limited」；正文限流：「One at a time, at least 45 seconds apart… At most 100 replies a day」；超限返回 402（HEAD 为 429）并带 `Retry-After`

## 二、被降级为付费处理的两条历史条目（重要）

| 条目 | 原标记 | 现标记 | 原因 |
| --- | --- | --- | --- |
| `openrouter/auto` | 免费 | **付费** | 路由由 OpenRouter 决定，可能落到付费模型，与"绝不自动降级付费"直接冲突 |
| `groq/llama-3-3-70b` | 免费 | **付费** | 官方模型页已标 Enterprise / Contact Sales |

这两条仍可手动选择，但必须先 `confirm_paid=true`，否则返回 402 `payment_required`。

## 三、免费优先路由规则（代码已实现）

1. `model_slug=auto` 时，只按 `FREE_ROUTE_PRIORITY` 顺序挑**免费条目**：OpenRouter 免费变体 → Groq 免费计划 → Gemini → 免密钥通道。
2. 一个都不可用时抛 `ModelNotConfigured`，**不会**"顺手"用付费模型。
3. 主模型失败时的备用模型也只在免费条目里找（`backup_for`），切换时前端会收到「已自动切换到免费模型 X（未产生任何费用）」。
4. 上游 402 / 429 / 503+`Retry-After` 归为"额度/限流"：**不重试**（避免继续烧额度），平台把 `Retry-After` 原样透出，并明确写"未产生任何付费调用"。

## 四、Key 怎么安全配置（不需要把 Key 发到聊天）

需要 Key 的只有 OpenRouter / Groq / Gemini 三家；免密钥通道（Pollinations）无需任何 Key。

**申请（官方免费页，用户自己操作，助手不代为注册）**

1. OpenRouter：https://openrouter.ai/keys → Google/GitHub 登录 → Create Key。免费变体无需充值。
2. Groq：https://console.groq.com/keys → 登录 → Create API Key。Free Plan 无需绑卡。
3. Gemini：https://aistudio.google.com/apikey → Create API key。

**写入服务器（在服务器本机执行，Key 不出现在聊天/日志/仓库里）**

```bash
# 1) 直接编辑服务器上的 .env（backend/.env 已在 .gitignore 中）
nano /home/user/yanai-cloud/backend/.env
#    追加一行（不要加引号、不要带空格）：
#    OPENROUTER_API_KEY=sk-or-v1-xxxx
# 2) 收紧权限，避免同机其它账号读到
chmod 600 /home/user/yanai-cloud/backend/.env
# 3) 重启后端生效
```

**为什么不走聊天**：聊天窗口、Issue 评论、txt 附件都是明文长期可检索的通道，一旦贴上去等于永久泄露。所以本阶段只接受"在服务器上直接写环境变量"这一种方式。

## 五、当前实测状态（2026-12-29）

- 免密钥通道：**已真实调用成功**（见 `evidence/free-models-*.json`）。
- OpenRouter / Groq / Gemini：条目、路由、错误处理已就绪，但 `configured_count` 仍为 0——本机没有任何厂商 Key，也没有代为注册。
- 因此本阶段"真实调用"的证据来自免密钥免费通道；三家 Key 通道需要用户按第四节在本机写入后，同样的验收脚本可直接复用。
