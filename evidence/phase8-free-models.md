# Phase 8 第一阶段验收记录：真实免费 AI 模型接入

日期：2026-12-29
基线：v0.7.0 `bd66354`（phase7 专业工作台）
分支：`phase8/free-models`（worktree `yan-ai-cloud-p8a`，未触碰 `phase8/agents-digital-human` 脏工作区）

## 1. 免费模型真实性依据（取自官方接口，非博客转述）

- OpenRouter 模型清单：`GET https://openrouter.ai/api/v1/models`（响应 992119 字节），过滤
  `pricing.prompt == "0" 且 pricing.completion == "0"`，得到零价模型 18 条（含音乐/别名模型）。
  本项目选用其中 4 条聊天可用条目：
  - `openrouter/free`（Free Models Router，text+image → text，ctx 200000，0/0）
  - `z-ai/glm-5.3:free`（text → text，ctx 1048576，0/0）
  - `nvidia/nemotron-3.5-lightning:free`（text → text，ctx 1000000，0/0）
  - `google/gemma-4-31b-it:free`（text+image+video → text，ctx 262144，0/0，留给后续多模态阶段）
- OpenRouter 限流文档 `https://openrouter.ai/docs/api/reference/limits`：
  `:free` 变体 20 次/分钟、50 次/天（账号从未充值）；充值满 $10 后为 1000 次/天，分钟限制不变；无需绑卡；
  失败请求同样计入当日次数；把付费模型放入 fallback 会被计费。
- Groq 限流文档 `https://console.groq.com/docs/rate-limits`：免费模型 10 次/分钟、100 次/天、
  8000 tokens/分钟、200000 tokens/天；免费条目 `openai/gpt-oss-120b`、`openai/gpt-oss-20b`、`qwen/qwen3.8-27b`。
  Llama 系已于 2026-08-16 从免费与开发者层下架，原 `groq/llama-3-3-70b` 为死模型，已全量替换。

## 2. 安全边界（代码层强制）

- `Service.pick_model` 自动路由只遍历 `FREE_FIRST`；全部未配置时抛 `ModelNotConfigured`，不静默降级到付费。
- 旧的跨厂商备用入口已删除（`backup_for`/`stream_with_fallback` 不存在），改为白名单内的受控策略（2026-12-30 第三轮修订）：一条用户消息最多 3 次上游 POST、同一模型最多 2 次、整链 `MAX_CALL_SECONDS=150` 总时间预算；已输出部分内容后立即停止；总次数到上限即停，任何路径都切不到付费模型。
- 状态码分级（`client._http_error` / `_transport_error`）：429 → `RateLimitError`（不重试原模型、可切下一条免费模型）；402 → `PaymentRequiredError`（账户级，fail-fast，不重试不切换）；401/403 → `UpstreamAuthError`、400/其他 4xx → `UpstreamRequestError`（fail-fast，原样上报状态码）；5xx → `UpstreamServerError`（同模型有限重试一次）；ConnectError/ConnectTimeout → `UpstreamConnectError`（请求未发出，可有限重试）；ReadTimeout/WriteTimeout/响应中断 → `UpstreamOutcomeUnknown`（结果未知，不重试不切换）。
- 空回答不记成功：`status=empty_response`，不保存空助手消息、不重试。
- 每次真实上游 POST 落一条 `security_events.event=model_post`：`seq/model/upstream/attempt/status/outcome/switched/usage/emitted/error`，不含 Key 与请求头。
- 历史记录说明：本文档第 4 节里 2026-12-29 的真实 429 观测与当时文案（`FreeQuotaError`）属当时真实输出，保留原文不改写；当前代码已按上述分级重写。
- `free=False` 的付费模型在本阶段不可达：白名单硬闸先返回 403；确认流程代码保留但放不出付费请求。
- `Usage.source` 初值由 `provider` 改为 `missing`：上游未返回 usage 时如实标记，token 记 None，不伪造。

## 3. 自动化测试

命令（backend 目录）：

```
PATH=<venv>/bin:$PATH python -m pytest -q tests
```

结果：`91 passed, 6 warnings in 158.23s`（exit=0）——这是 2026-12-29 当时的记录。

> 2026-12-30 第三轮修正（状态码分级/结果未知/空回答/逐 POST 审计）后的最新全量结果：
> `170 passed, 0 failed, 0 skipped in 198.63s`（日志 `/tmp/p8_round4_pytest.log`），
> 其中 `test_phase8_free_only_whitelist.py` 68 项、`test_phase8_free_models.py` 17 项。
> 本轮所有模型请求都打到本地 stub（127.0.0.1:8899），真实厂商请求 0 次。

- 基线收集数 82 项（`--ignore=tests/test_phase8_free_models.py` collect-only = 82）
- 新增 9 项（`test_phase8_free_models.py`）：
  1. 模型目录标注零价/免费额度/付费
  2. 注册表不变量：FREE_FIRST 全为免费类且与付费集不相交
  3. 自动路由即便存在付费 Key 也只选免费模型
  4. 自动备用入口已删除（`backup_for` 不再存在）
  5. 真实流式（本地 stub HTTP/SSE）+ 落库（usage 37/12，roles 各 1）
  6. 多轮 3 轮共 6 条消息，上下文连贯
  7. 限流（429）不重试原模型，只在白名单内受控切换一次，总 POST ≤3
  8. 无 usage 时标 `source=missing` 且 token 为 None
  9. 付费模型（无论是否确认）一律 403 free_only_violation

附带修复：`conftest.py` 的 TRUNCATE 加 10s `lock_timeout` + 清理残留 idle in transaction 连接后重试，
解决历史遗留连接阻塞导致的 setup 锁超时（非放宽断言）。

## 4. 真实厂商调用（待 Key）

脚本：`tools/free-model-live-check.py`（读 `OPENROUTER_API_KEY`，先查 `/api/v1/key` 的
`free_model_daily_requests`，再依次真实流式调用 glm-5.3-free → nemotron-3.5-lightning-free → openrouter/free，
输出增量文本/耗时/真实 usage，写 `evidence/free-model-live-<时间戳>.json`）。

当前状态：本机无任何厂商 Key，**尚未执行**。上述 91 项通过属于"路由与安全边界的真实 HTTP/SSE 栈验证"，
不等于"真实厂商回答"，两者不得混同。

## 5. 费用

0 元。未创建付费账户、未绑卡、未开启自动充值、未调用任何付费模型。

---

# 追加：真实厂商调用与端到端验收（2026-12-29 20:13–20:23）

前置修复：`app/__init__.py` 加 `load_dotenv()`，`app/config.py` 同时加载。
原因：`api_key_for` 直接读 `os.environ`，而 `app.llm.client` 不导入 `app.config`，
结果 `.env` 里的厂商 Key 在 `tools/free-model-live-check.py` 这类入口下读不到（实测三次
`ModelNotConfigured`）。修复后同一命令即可生效；已存在的真实环境变量优先级更高，不覆盖部署注入值。

## 1. 真实厂商调用（无 stub）

命令：`cd backend && python ../tools/free-model-live-check.py`
证据：`evidence/free-model-live-20261229-121322.json`

  openrouter/glm-5.3-free
  结论：上游临时限流 429，我方抛 FreeQuotaError，文案含"本平台不会自动切换到任何收费模型"，未落到付费
  证据：`z-ai/glm-5.3:free is temporarily rate-limited upstream`

  openrouter/nemotron-3.5-lightning-free
  结论：真实返回 232 字英文自我介绍，usage prompt 34 / completion 763，source=provider
  证据：文本"I'm Nemotron, a large language model developed by NVIDIA…"，耗时 13538ms

## 2. 端到端（真实 SSE + 多轮 + 落库 + 记账）

命令：`cd backend && python ../tools/e2e-free-chat-real.py`（打 127.0.0.1:8010 上真实运行的服务）
证据：`evidence/e2e-free-chat-real.json`

  SSE 流式
  结论：三轮分别 15 / 7 / 5 个 delta 片段，逐段到达，非一次性整包
  证据：checks.sse_delta_rounds = 3

  真实文本
  结论：三轮全部有真实回答；第二轮原样复述第一轮提问，证明上下文真实传递
  证据：轮2 回答"用一句话介绍你自己，并说明你是哪个厂商的模型。"

  落库
  结论：会话内 6 条消息（3 轮 × 用户+助手）
  证据：checks.db_messages = 6

  用量记账
  结论：/api/v1/usage/summary 显示 6 次调用、prompt 874 / completion 9411、平均 45876ms
  证据：by_model 第一条即 openrouter/nemotron-3.5-lightning-free

  厂商侧免费额度
  结论：free_model_daily_requests used=7 / limit=50 / remaining=43，usage_usd=0，is_free_tier=true
  证据：GET https://openrouter.ai/api/v1/key 实时返回

## 3. 前端

  TypeScript
  结论：`npx tsc --noEmit` 无输出，exit=0

  next build
  结论：`npx next build` 成功，4/4 静态页生成，首页 First Load JS 112 kB
  证据：Compiled successfully / Generating static pages (4/4)

## 4. 全量测试（带真实 .env）

命令：`pytest -q tests`
结果：91 passed, 6 warnings, 151.44s, exit=0

## 5. 费用

usage_usd = 0。未绑卡、未充值、未调用付费模型；7 次请求全部打 `:free` 零价条目。
