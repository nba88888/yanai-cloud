# 盐AI 真实性机制 T1+T2 设计稿（待独立审查）

- 文档状态：设计稿 v1，**仅文档，无代码改动**
- 基线：`phase9/free-models` = `f169a1f1e13da49c483ccfb9ee67c1892868929d`
- 分支：`work/truthfulness-t1t2`（独立分支，不修改 phase9/free-models）
- 范围：T1「证据链底座」+ T2「检索接入聊天主链路」
- 不在范围：T3 校验器强化、T4 17 域逐域接入、T5 语音/视频接入（本稿只给挂钩点）
- 约束：不合并、不部署、不重启、不产生付费模型调用；测试只用本地 stub 与 `yanai_test`

## 0. 现状核查结论（供审查对照）

ChatGPT 已独立确认的 5 个问题，本稿逐条对应设计：

1. `backend/app/routers/chat.py` 主聊天未接知识库检索 → §4
2. `backend/app/knowledge/service.py` 只有切片、检索、文档注入隔离，无来源验证 → §2、§5
3. `backend/app/models.py` 的 `KnowledgeFile` 无来源发布日期、有效期、可信度 → §3
4. `backend/app/routers/knowledge.py` 搜索结果无完整证据来源 → §8
5. 真实性验证、引用核验、专项测试未实现 → §6、§9

## 1. 设计目标与不变量

目标（可验收的行为，不是提示词口径）：

- 回答里的事实性断言必须能追溯到一条真实存在的证据（本人文件切片或已登记来源）
- 检索为空时，系统明确输出「未查到可靠资料」，且**不发起模型请求**
- 证据过期、引文不符、数字不符、多源矛盾，必须在响应里被标注，不能被静默吞掉
- 真实性链路的任何失败都不阻断回答，但必须改变 `verdict` 并留审计
- 同一套机制被文字/语音/视频/17 域复用，不允许各域自己实现

不变量：

- 证据文本只来自数据库里的真实切片，模型不得生成 quote
- 引用编号 `E#` 只在本次回答内有效，服务端维护 marker→evidence 映射
- 真实性判定在服务端完成，模型的自述（「我有来源」）不作为证据
- 迁移可回滚，旧数据不改写、不伪造来源

## 2. 模块划分（新增 `backend/app/truthfulness/`）

| 模块 | 职责 |
| --- | --- |
| `policy.py` | 问题分类（needs_facts / casual / creative / code）、严格模式、拒答文案 |
| `sources.py` | 来源登记、trust_level 与 valid_days 策略、过期判定 |
| `retrieval.py` | 包装 `app/knowledge/service.search()`，产出带来源元数据的候选证据，含阈值/去重/预算裁剪 |
| `contract.py` | `[E#]` 标记构造与解析、句子切分、claim 类型判定 |
| `verifier.py` | 引用核验、引文相似度、数字/日期一致性、过期、矛盾 |
| `store.py` | evidence / answer_claims 落库与按 message 反查 |

调用关系：`routers/chat.py` → `truthfulness.*` → `knowledge/service.py`；`routers/knowledge.py` 只新增只读查询，不反向依赖 chat。

## 3. 数据库结构（T1）

### 3.1 新表 `sources`（来源登记）

```text
id              bigint PK
user_id         int NULL  FK users.id ON DELETE CASCADE   -- NULL = 全局来源
kind            varchar(16) NOT NULL                       -- official|paper|news|database|doc
publisher       varchar(120) NULL                          -- 机构/期刊/网站
title           varchar(255) NULL
url             text NULL                                  -- 可打开核验地址；本地文档为 NULL
file_id         int NULL  FK knowledge_files.id ON DELETE CASCADE
published_at    timestamptz NULL                           -- 资料自身发布/生效日期
fetched_at      timestamptz NULL                           -- 抓取/登记时间
content_sha256  char(64) NULL                              -- 正文快照哈希
trust_level     smallint NOT NULL default 3                -- 1 最低 … 5 最高
valid_days      int NULL                                   -- NULL = 不自动过期
status          varchar(16) NOT NULL default 'active'      -- active|stale|blocked
note            varchar(255) NULL
created_at      timestamptz NOT NULL default now()
updated_at      timestamptz NOT NULL default now()
```

索引与约束：

- `CREATE INDEX ix_sources_user_kind ON sources (user_id, kind);`
- `CREATE UNIQUE INDEX ux_sources_url ON sources (url) WHERE url IS NOT NULL;`（partial unique，避免重复登记同一链接）
- `trust_level` 加 CHECK 约束 `BETWEEN 1 AND 5`

### 3.2 新表 `evidence`（一次回答用到的证据）

```text
id          bigint PK
message_id  int NOT NULL  FK messages.id ON DELETE CASCADE
marker      varchar(8) NOT NULL          -- E1 / E2 …
source_id   bigint NULL   FK sources.id ON DELETE SET NULL
file_id     int NULL      FK knowledge_files.id ON DELETE SET NULL
chunk_idx   int NULL
quote       text NOT NULL                -- 原文片段（≤400 字，来自切片，非模型生成）
locator     jsonb NULL                   -- {page, char_start, char_end, chunk_idx}
score       numeric(4,3) NULL            -- 检索相关度
created_at  timestamptz NOT NULL default now()
```

约束：`UNIQUE (message_id, marker)`；`CREATE INDEX ix_evidence_message ON evidence (message_id);`

### 3.3 新表 `answer_claims`（回答里的事实性断言）

```text
id                bigint PK
message_id        int NOT NULL  FK messages.id ON DELETE CASCADE
idx               int NOT NULL             -- 句序
text              text NOT NULL            -- 原句（≤500 字）
claim_type        varchar(16) NOT NULL     -- verified|sourced|inference|forecast|unverified|unanswerable
evidence_markers  jsonb NOT NULL default '[]'
verifier_status   varchar(16) NOT NULL     -- ok|downgraded|rejected
verifier_note     varchar(255) NULL        -- number_mismatch / stale_source / cite_not_found …
created_at        timestamptz NOT NULL default now()
```

索引：`CREATE INDEX ix_answer_claims_message ON answer_claims (message_id);`

### 3.4 扩展表 `knowledge_files`（全部 nullable，兼容旧数据）

```text
source_kind        varchar(16) NULL
source_publisher   varchar(120) NULL
source_url         text NULL
published_at       timestamptz NULL
valid_until        timestamptz NULL
trust_level        smallint NULL
```

语义：NULL = 用户上传但未登记来源；读取时兜底 `kind=doc, trust_level=3`，但 UI 必须显示「未登记来源」，不得冒充官方资料。

## 4. 迁移方案

- 新 revision：`a1c9e7truth01_phase9_truthfulness_t1.py`
- `down_revision = "f8a3d1c2b5e7"`（当前 head）
- upgrade：
  1. `op.create_table("sources", …)` + 索引 + partial unique + CHECK
  2. `op.create_table("evidence", …)` + FK + 唯一约束 + 索引
  3. `op.create_table("answer_claims", …)` + 索引
  4. `op.add_column("knowledge_files", …)` ×6
- downgrade：逆序 drop 6 列 → 3 表（含索引随表删除）
- 数据回填：**不做**。历史文件不自动补来源，避免制造伪来源；由用户在 UI 手工登记
- 锁与耗时：纯 DDL 新增，无表重写、无 UPDATE 全表；`knowledge_files` 仅加可空列，PG 14 下为元数据操作
- 测试兼容：`backend/tests/conftest.py` 的 `ALL_TABLES` 追加 `sources, evidence, answer_claims`
- 回滚验收：`alembic downgrade base` 必须干净无残留（测试 fixture 本身就跑这条）

## 5. RAG 接入聊天主链路（`backend/app/routers/chat.py`）

接入位置：`gen()` 内、`build_memory_context(...)` 之后、`build_messages(...)` 之前（现约 `:100-111`）。

```text
retrieval = retrieve_for_chat(db, user.id, payload.content,
                              budget_chars=settings.evidence_budget_chars,
                              timeout_ms=settings.retrieval_timeout_ms)
qc      = classify(payload.content)          # needs_facts / casual / creative / code
verdict = decide(retrieval, qc, strict=settings.truthfulness_strict)
system_prompt = BASE_PROMPT + memory_block + evidence_block + truth_rules
```

`evidence_block` 固定格式（服务端生成，非模型生成）：

```text
<<<EVIDENCE_BEGIN>>>
[E1] 来源：<publisher 或 未登记>｜<published_at 或 未知>｜trust=<1-5>｜文件：<filename>#<chunk_idx>
原文：<≤400 字切片>
[E2] ...
<<<EVIDENCE_END>>>
规则：只能把 EVIDENCE 内的原文当作事实依据；每个事实句末尾标注 [E#]；
      EVIDENCE 未覆盖的内容必须写成推测并标注，或直接说明"未查到"。
```

检索实现：

- 复用 `app/knowledge/service.search()`（`:99-125`），额外做：`score >= 0.25` 过滤、同文件相邻切片去重（保留高分）、按 `file_id` 关联 `sources`/`knowledge_files` 元数据
- 预算：总字符 ≤1200（可配），超预算按 score 截断，截断后重新编号 `E1..En`
- 超时：检索在独立线程池/同步调用中限时（`retrieval_timeout_ms`，默认 800ms）；超时按 §7 降级
- T1 不做向量检索；`search()` 当前为本人切片全量扫描，文档量大时的性能问题记入 §11

消息结构不变：仍是 `system + 最近 12 条历史 + 当前用户消息`，只是 system 追加 memory/evidence/truth 三段。

## 6. SSE 协议扩展（增量，向后兼容）

事件顺序：

```text
meta（扩展） → evidence（新增） → delta… → usage → warning? → done（扩展）
```

`meta` 新增字段：`evidence_count`、`verdict`、`retrieval_ms`

新增 `evidence` 事件：

```json
{"type":"evidence",
 "verdict":"ok|insufficient|retrieval_failed|retrieval_timeout|unverified",
 "query":"…","count":2,
 "items":[{"marker":"E1","file_id":7,"filename":"报告.pdf","chunk_idx":3,"score":0.62,
           "quote":"…",
           "source":{"kind":"doc","publisher":null,"published_at":null,
                     "trust_level":3,"stale":false}}]}
```

`done` 新增可选字段：`verdict`、`rejected_claims`（整数）

兼容性落地：

- 前端 `frontend/lib/api.ts:508-523`（页面级）与 `:600-605`（回调级）各加 `case "evidence"`
- 未升级客户端：未知事件落 default 分支忽略，不报错、不断流
- `evidence.items[].quote` 只来自本人文件，事件只发给当前用户；不写入 `security_events` 的 detail（避免正文外泄）

## 7. 空检索处理与严格模式

分类（`policy.classify`，规则优先，不依赖模型）：

- `needs_facts`：时间词（最新/今年/2026/今天）、数字与比较（多少/排名/价格/税率/利率/剂量）、机构与文献（研究/论文/报告/政策/法规/指南）、专业领域（医疗/法律/金融/药）、明确检索意图（查一下/搜一下/有没有资料）
- `casual` / `creative` / `code`：其余；代码类允许无外部证据，但「编译通过/测试通过」必须来自真实执行结果（T1 只标记，不执行）

分支：

| 条件 | 行为 | verdict |
| --- | --- | --- |
| needs_facts 且 hits=0 | **短路：不发起模型请求**；发 `meta` + `evidence(count=0)` + 固定拒答 delta + `done`；写一条助手消息 | `insufficient` |
| needs_facts 且有 hits | 正常调模型，注入 evidence_block | `ok` |
| 非 needs_facts | 不注入证据，回答允许推测但需措辞标注 | `unverified` |
| strict=false | 不短路；照常调用，但 `verdict` 仍为 `insufficient`，前端显示横幅 | `insufficient` |

拒答文案（固定、可审计、不调用模型）：

> 没有在你这边的知识库里检索到能支撑这个问题的可靠资料，我不能凭猜测回答。你可以上传相关资料，或在「来源」里登记官方链接后再问。

审计：短路时 `model_usage.status="insufficient_evidence"`，不产生任何 `model_post`；`security_events` 记 `truthfulness_refusal`（detail 只含分类与命中数，不含问题正文）。

## 8. 异常降级矩阵

| 场景 | 行为 | verdict / 记录 |
| --- | --- | --- |
| 检索抛 DB 异常 | 不阻断流；strict 下按拒答短路，否则无证据继续并提示 | `retrieval_failed` |
| 检索超时（>800ms） | 无证据继续，前端提示「资料检索超时」 | `retrieval_timeout` |
| 模型返回非 JSON（若启用 JSON 模式） | 回退纯文本 + 标记抽取，整答视为未核实 | `unverified` |
| `[E#]` 指向不存在的证据 | 删除该标记，该句降级 | `cite_not_found` |
| 引文与原文相似度 < 0.6 | 该句 `downgraded`，前端标注，不删内容 | `quote_mismatch` |
| 数字/日期与证据不一致 | 保留原句 + 标「数字未核实」，`done.rejected_claims` 计数 | `number_mismatch` |
| 来源过期（`valid_until` 已过） | 引用保留，`source.stale=true`，前端橙色标注 | `stale_source` |
| 多来源互相冲突 | 保留双方，回答必须写「存在矛盾」，否则降级 | `contradiction` |
| 校验器自身异常 | 不阻断；整答 `unverified`；写 error 日志（含 trace id） | `verifier_error` |
| 客户端断连 / 预算超时 | 沿用现有 partial / outcome_unknown 语义，不二次校验 | — |

铁律：真实性链路失败不得改变业务可用性（回答照发），只改 `verdict` 与展示标注；不得静默吞掉；不得覆盖原始异常（与现有 `PartialStreamError` / `UpstreamOutcomeUnknown` 语义一致）。

## 9. 接口面

- `GET /api/v1/evidence/messages/{message_id}`：返回 evidence + claims（仅本人，越权 404）
- `GET /api/v1/sources`、`POST /api/v1/sources`、`PATCH /api/v1/sources/{id}`：手工登记来源；T1 不做自动抓取（避免网络与合规风险）
- `GET /api/v1/knowledge/search` 扩展：`hits[]` 增加 `source`、`evidence_marker`；旧字段全保留
- 其余端点不变；`/chat/stream` 请求体不变

## 10. 文件改动清单（实施时，本稿未动）

新增：

- `backend/app/truthfulness/{__init__,policy,sources,retrieval,contract,verifier,store}.py`
- `backend/migrations/versions/a1c9e7truth01_phase9_truthfulness_t1.py`
- `backend/tests/test_phase9_truthfulness_unit.py`
- `backend/tests/test_phase9_truthfulness_chat.py`
- `frontend/components/SourcesPanel.tsx`

修改：

- `backend/app/models.py`（3 表 + 6 列）
- `backend/app/routers/chat.py`（RAG 接入、evidence 事件、短路分支、异常降级）
- `backend/app/routers/knowledge.py`（search 返回来源、evidence 查询端点）
- `backend/app/config.py`（`truthfulness_strict`、`evidence_budget_chars`、`retrieval_timeout_ms`）
- `backend/tests/conftest.py`（`ALL_TABLES`）
- `frontend/lib/api.ts`（`case "evidence"`）
- `frontend/app/page.tsx`（来源面板、verdict 提示）
- `README.md`（真实性机制与验收口径）

## 11. 测试方案

### 11.1 单元（约 40 项）

- 分类：15 条（事实/闲聊/创作/代码，含误判样例）
- 检索包装：阈值、相邻切片去重、预算截断、来源元数据缺失兜底
- 合同：`[E#]` 解析、句子切分、claim 类型判定、无标记事实句
- 校验：假引用、引文不符、数字不符、过期、矛盾、marker 越界
- 来源策略：`trust_level`/`valid_days` 组合、partial unique 冲突

### 11.2 集成（约 20 项）

- 有文档：上传 → 提问 → SSE 出现 `evidence` → 回答含 `[E1]` → DB 有 evidence/claims → `GET /evidence/messages/{id}` 可回查
- 无文档 + 事实问题：`verdict=insufficient`，stub 侧 POST 次数 **= 0**，助手消息为固定文案
- 无文档 + 闲聊：正常回答，`verdict=unverified`，无 evidence 行
- 检索异常：monkeypatch `search` 抛错 → 流不中断、`retrieval_failed`
- 校验失败：构造数字不符 → 该句 `downgraded`、`done.rejected_claims` 正确
- 越权：他人 message 的 evidence 404
- 向后兼容：旧字段仍存在、未知事件被忽略、SSE 顺序符合 §6
- 迁移：`upgrade head` 后 3 表与 6 列存在，`downgrade base` 无残留

### 11.3 17 域验收挂钩（后续每域开发时执行）

- 每域最少 2 条：有来源 → 带引用；无来源 → 拒答
- 数据型域（健身/饮食/投资/彩票）追加「数字必须可追溯」断言
- 编程域追加「未真实执行不得声称测试通过」断言（需要执行器，T4 之后）

## 12. 风险与待评审问题

风险：

- 免费模型对 `[E#]` 遵守度不稳定（漏标/乱标），依赖后置校验兜底，不指望模型自觉
- `search()` 全量扫描本人切片，文档量大时慢；T1 接受，T2 后再评估 pgvector/倒排
- 拒答短路会让空知识库的新用户频繁被拒，需要前端引导与可见开关
- evidence 注入增加首包延迟（检索预算 800ms），需实测 P95
- `model_usage.status` 新增 `insufficient_evidence`，需确认统计页/导出能容忍未知值

待评审 4 问：

1. 契约用「纯文本 + `[E#]`」还是「严格 JSON」？（倾向标记制：免费模型 JSON 合规率不可控）
2. 空检索默认短路还是仍调模型强约束？（倾向短路，代价是新用户首问体验偏拒答）
3. `sources` 是否允许全局公共来源（`user_id=NULL`）？涉及多租户与内容审核责任
4. 校验失败「标注但照发」还是「删句重生成」？（倾向标注不重生成，避免二次调用与内容漂移）

## 13. 本稿不包含

- 不改任何代码、测试、配置、`.env`
- 不建数据库、不跑迁移、不跑 pytest（本轮）
- 不合并、不部署、不重启、不发起任何真实模型请求
- 不含 T3 语义级校验、T4 17 域实现、T5 语音/视频接入
