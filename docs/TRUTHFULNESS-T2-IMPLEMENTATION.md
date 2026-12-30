# 真实性机制 T2 实现与验收（2026-12-31）

## 1. 结论口径

- T2 已把真实性系统真正接进聊天主链路，**不是**只做来源管理页面，也**不是**只有设计文档。
- `literal_match` 仍然只表示"引文真实且与切片字面一致"，**不等于事实为真**；`source_status=registered` 只表示"用户登记，未核验"。
- 设计参考：`docs/TRUTHFULNESS-T1-T2-DESIGN.md`（v6，仅设计，不作实现证据）。

## 2. 链路

用户消息 → 证据检索（本人知识库切片 + 来源登记元数据）→ 证据注入系统提示（`[E1]..[En]`）
→ 模型流式生成 → 逐句断言核验 → 回答级真实性等级 → SSE 事件 → 消息 + 证据 + 断言落库。

实现位置：

| 环节 | 文件 |
| --- | --- |
| 检索 + 注入 + 判定 + 事件 | `backend/app/truthfulness/pipeline.py` |
| 主链路接线与落库 | `backend/app/routers/chat.py` |
| 证据/断言读写（T1 原语） | `backend/app/truthfulness/store.py` |
| 机械字面核验（T1） | `backend/app/truthfulness/verifier.py` |
| 前端展示 | `frontend/app/page.tsx`、`frontend/lib/api.ts`、`frontend/app/globals.css` |
| 验收测试 | `backend/tests/test_phase12_truthfulness_t2.py` |

## 3. 检索与降级

- 检索在**独立线程 + 独立 Session** 中执行（`_collect`），默认超时 `YANAI_RETRIEVAL_TIMEOUT_S=2.5s`，可在环境变量里调。
- 四种降级状态都会写进 SSE 与消息等级，不会变成 500：`timeout` → `retrieval_timeout`、`error` → `retrieval_failed`、
  `no_channel`（既无 ready 文件也无来源）→ `no_retrieval_channel`、`empty` → 保持"证据为空"但照常回答。
- 预算：`RETRIEVAL_BUDGET_CHARS=1500`、`RETRIEVAL_LIMIT=6`；裁剪后重新编号，保证 `[E#]` 与 evidence 一一对应。
- 关闭开关：`YANAI_DISABLE_RETRIEVAL=1`（离线/演练用，会让所有回答一律标记"没有资料依据"）。

## 4. 回答级等级（messages.truth_verdict）

优先级：检索降级 > 断言核验结果。

| verdict | 触发条件 |
| --- | --- |
| `retrieval_timeout` | 检索超时 |
| `retrieval_failed` | 检索抛错 |
| `no_retrieval_channel` | 没有可检索资料 |
| `unverified` | 无断言，或存在被拒断言（cite_not_found / quote_mismatch / number_mismatch） |
| `ok` | 至少一句是 `literal_match` |
| `sourced_unverified` | 有 `sourced` 但没有 `literal_match` |
| `insufficient` | 有证据，但回答完全没有引用 |

`[E#]` 写在句末标点之后的情况会被回移到标点前再切句（`_attach_trailing_markers`），否则引用会落到"空句子"上。

## 5. SSE 事件增量

在原有 `meta / delta / usage / warning / error / done` 之外新增：

- `evidence`：`status`、`degraded`、`note`、`elapsed_ms`、`items[{marker,title,filename,chunk_idx,publisher,source_status_label,stale,score,quote}]`，在第一个 `delta` 之前发出。
- `truth`：`verdict`、`verdict_label`、`message_id`、`claims[{text,claim_type,claim_type_label,evidence_markers,verifier_status,verifier_note}]`。
- `meta` 增加 `retrieval_status / retrieval_elapsed_ms / evidence_injected_chars`；`done` 增加 `message_id / truth_verdict`。

## 6. 历史消息与隔离

- `GET /api/v1/chat/messages/{message_id}/truth`：只读本人的证据与断言；他人或不存在统一 404。
- `GET /api/v1/chat/conversations/{conversation_id}/truth`：整段对话的真实性摘要，供刷新/换设备后渲染等级与引用。
- 检索只查 `KnowledgeFile.user_id == 当前用户` 的 ready 文件；他人文件不会进入证据（有专门测试）。
- 助手消息保留 `truth_verdict`，会话恢复后等级不丢失。

## 7. 取消与异常

- 客户端断开（`asyncio.CancelledError` / `GeneratorExit`）：已生成内容照常落库（等级记为 `unverified`），用量记为 `cancelled`，不再往已关闭的流写事件。
- 上游中断（`PartialStreamError`）、限流（`UpstreamError`）：保留已生成内容 + `warning`，转 `partial` 用量记录。
- 核验器自身抛错：整答降为 `unverified`（T1 `verify_with_fallback`），不拖垮请求。

## 8. 验收结果（本地真实运行）

- 后端全量：`280 passed`（原 220 + T1 约 49 + T2 11），命令见 `backend/tests`，PostgreSQL 真实库，session 级 `alembic downgrade base` → `upgrade head`。
- T2 专项：`backend/tests/test_phase12_truthfulness_t2.py` 11 项全过（证据注入、无通道降级、超时降级、异常降级、
  断言分类、伪造编号被拒、数字不符被拒、无引用 insufficient、历史查询、跨用户隔离、恢复后等级保留）。
- 前端：`tsc --noEmit` 通过；生产构建与 Playwright 三项目 E2E 结果见提交说明。

## 9. 未做（明确不冒充）

- 语义级事实核验（v0 只做字面/数字/日期/时效/冲突的机械校验），设计稿中的 NLI/LLM 复核尚未实现。
- `source_status` 的 `reachable` / `identity_verified` 仍需外部核验流程，当前恒为 `registered`。
- 真实设备（iPhone / Android / Windows 客户端）尚未接入，四端同步仍只在 Web 与设备中心层面。
