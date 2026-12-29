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
- `backup_for` 只在同级内切换：付费模型返回 None（付费失败绝不自动换厂商换模型）；免费模型只在 FREE_FIRST 内换另一家。
- `client.stream_chat`：免费类模型收到 429/402 抛 `FreeQuotaError`，消息固定包含"本平台不会自动切换到任何收费模型"。
- `free=False` 的付费模型仍需显式确认（`routers/models.py` 用 `is_free_class` 判定）。
- `Usage.source` 初值由 `provider` 改为 `missing`：上游未返回 usage 时如实标记，token 记 None，不伪造。

## 3. 自动化测试

命令（backend 目录）：

```
PATH=<venv>/bin:$PATH python -m pytest -q tests
```

结果：`91 passed, 6 warnings in 158.23s`（exit=0）

- 基线收集数 82 项（`--ignore=tests/test_phase8_free_models.py` collect-only = 82）
- 新增 9 项（`test_phase8_free_models.py`）：
  1. 模型目录标注零价/免费额度/付费
  2. 注册表不变量：FREE_FIRST 全为免费类且与付费集不相交
  3. 自动路由即便存在付费 Key 也只选免费模型
  4. `backup_for` 不跨到付费
  5. 真实流式（本地 stub HTTP/SSE）+ 落库（usage 37/12，roles 各 1）
  6. 多轮 3 轮共 6 条消息，上下文连贯
  7. 限流（429）明确报错、不切付费（fallback 若有只能落在免费类）
  8. 无 usage 时标 `source=missing` 且 token 为 None
  9. 付费模型未确认仍返回 402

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
