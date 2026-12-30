# phase9/free-models 最终验收补证（2026-12-30）

被测提交：`f169a1f1e13da49c483ccfb9ee67c1892868929d`（本文件与工作流作为证据单独提交，业务代码零改动）

## 1. 真实 iPhone Safari

结论：**未验证**（本环境没有任何可操作的 iPhone，无法产生真机证据）

事实：可访问的执行环境只有 Windows 桌面（DESKTOP-6UA799P）与 Linux 云主机，没有 iOS 设备、没有 Xcode、没有真机连接通道。任何"真机 Safari"结论在此环境都无法生成，因此本项如实标记未验证，不做任何替代性声称。

已有但**不等同**真机的证据（供参考，标签是"WebKit 引擎 + iPhone 视口模拟"，不是 Safari 真机）：
- `evidence/phase9-acceptance/safari-06-turn1.png`、`safari-07-turn2.png`、`safari-08-after-reload.png`
- `evidence/phase9-acceptance/safari-mobile-test-log.txt`
- 引擎：WebKit（Safari 内核），UA 为 iPhone Mobile Safari，视口 430×740、DPR 3
- 覆盖：登录/注册、第 1 轮 72→56 tokens 6569 ms、第 2 轮 151→76 tokens 2458 ms（输入 token 翻倍说明上下文延续）、库内 conversation 4 条消息与两条 model_usage 与页面一致
- 局限：安全区、地址栏高度、键盘弹起、后台切换、内存回收等真机差异均未覆盖；**不能当作真机通过**

## 2. OpenRouter / Groq / Gemini 实际连接状态

结论：三家全部**未配置 Key**，真实调用不可能发生 → **未验证**

证据：`evidence/phase9-acceptance/provider-status.txt`
- `GET /api/v1/models`：8 个免费条目 `configured=False`（openrouter/free、glm-5.3-free、nemotron-lightning-free、gemma-4-31b-free、groq/gpt-oss-120b、gpt-oss-20b、google/gemini-2.0-flash）
- 直接调用 `groq/gpt-oss-120b` → HTTP 409「Groq 未配置 API Key（服务端环境变量 GROQ_API_KEY），该模型暂不可用」，在出网前拦截，零上游请求
- `backend/.env`：OPENROUTER_API_KEY / GROQ_API_KEY / GEMINI_API_KEY / GOOGLE_API_KEY 均未设置
- 说明：`configured=False` 只表示服务端没有 Key，不代表厂商通道不可用；本轮不伪造任何成功

## 3. 429 / 503 限流不会转向付费模型（真实现场 + 单测）

### 3.1 真实 429 现场（本轮产生）

证据：`evidence/phase9-acceptance/rate-limit-live.txt`
方法：对同一会话并发 4 个 `POST /api/v1/chat/stream`（model_slug=auto），只打免密钥免费通道 pollinations。
结果：
- #0 成功：http=200, model=pollinations/openai-fast, chars=3, 2.7s
- #1/#2/#3 全部命中上游 429：http=200 + SSE `{"type":"error","message":"免费模型限流（上游 429 Too Many Requests），请稍后重试或换用其它免费模型。"}`，chars=0，1.6s
- `GET /api/v1/usage/summary` 当时统计：`by_model: pollinations/openai-fast, calls=4`，**没有任何付费模型条目**
- 三个 429 请求没有被重试、没有落到备用付费模型（若发生，usage 里会出现其它 model_slug）

### 3.2 503 限流

结论：真实 503 无法稳定触发（pollinations 未返回 503），用单测（模拟上游 503 + Retry-After）证明行为
证据：`backend/tests/test_phase9.py::test_upstream_503_limit_is_treated_as_quota_and_not_retried`
本轮实跑：`python -m pytest tests/test_phase9.py -k "503 or rate_limited or quota or fallback"` → **3 passed, 12 deselected**
断言：`err.is_quota is True and err.retryable is False`，文案含「满载」「未产生任何付费调用」
边界说明：这是"单测模拟上游 503"，不是真实上游 503 现场；真实 503 现场仍属未验证。

代码依据：
- `backend/app/llm/client.py:42` `retryable()` 对额度/限流返回 False
- `backend/app/llm/client.py:35-40` 402/429 与 503/509(limit/quota/capacity) 判为额度类
- `backend/app/llm/service.py:57-64` `backup_for()` 只从 `free_models()` 取，注释写明绝不落到付费
- `backend/app/llm/service.py:43-54` `pick_model()` auto 只从免费池取，全挂抛 `ModelNotConfigured`
- `backend/app/routers/chat.py:63-92` 付费模型必须 `confirm_paid`

## 4. GitHub Actions 真实运行记录

此前状态（补证前）：`actions/runs?branch=phase9/free-models` → `total_count=0`；被测提交 `f169a1f1` 处 `.github/workflows` 目录不存在（Contents API 404、`git ls-tree` 0 个文件）、`check-runs` total=0。证据见 `evidence/phase9-acceptance/ci-status-evidence.txt`。

为此本次新增 `.github/workflows/phase9-free-models.yml`（只跑测试，不部署；不触碰业务代码），推送后 Actions 在本分支真实运行。

被测 SHA `450c13513977d428160b71c8720c2f103b598f6c` 的真实运行：
- run 52658143587 → success（https://github.com/nba88888/yanai-cloud/actions/runs/52658143587）
- backend job success（https://github.com/nba88888/yanai-cloud/actions/runs/52658143587/job/162959495351），日志：`106 passed, 6 warnings in 53.35s`
- frontend job success（https://github.com/nba88888/yanai-cloud/actions/runs/52658143587/job/162959495020），日志：`✓ Compiled successfully`（tsc + next build）

## 5. 本轮实跑命令与结果

| 命令 | 结果 |
| --- | --- |
| `python -m pytest tests/test_phase9.py -k "paid or backup or auto_route or 429 or 402 or free"` | 12 passed, 3 deselected |
| `python -m pytest tests/test_phase9.py -k "503 or rate_limited or quota or fallback"` | 3 passed, 12 deselected |
| 真实并发 4 请求（auto） | 1 成功 + 3 命中 429；usage 仅 pollinations，无付费模型 |
| 真实移动端（WebKit+iPhone 视口）两轮对话 | 72→56 (6569ms)、151→76 (2458ms)；库内 4 条消息 + 2 条 usage 对齐 |

## 6. 未验证清单（不写成通过）

- 真机 iPhone Safari：未验证（无 iOS 设备）
- OpenRouter / Groq / Gemini 真实调用：未验证（无 Key）
- 真实上游 503 现场：未验证（只有单测模拟）
- 429 之外的限流形态（402 额度耗尽真实现场、509）：未验证
- 长上下文裁剪、并发多会话、弱网：未测

## 7. 限制遵守

未改业务代码；未合并、未部署、未重启任何线上服务；本机测试用 8021/3011 进程已停；未产生任何付费调用（所有真实请求都只打 pollinations 免密钥通道，usage 可核对）。
