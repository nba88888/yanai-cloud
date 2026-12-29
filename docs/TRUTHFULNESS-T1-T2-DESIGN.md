# 盐AI 真实性机制 T1+T2 设计稿 v2（修订版·待二次独立审查）

- 文档状态：**设计稿 v2，仅文档；仓库内无任何业务代码改动**
- 基线：`phase9/free-models` = `f169a1f1e13da49c483ccfb9ee67c1892868929d`
- 分支：`work/truthfulness-t1t2`（独立分支；不修改 phase9/free-models，不合并、不部署、不重启）
- 范围：T1「证据链底座」+ T2「检索接入聊天主链路」，见 §11 的边界表
- 硬约束：不跑迁移、不改 `.env`、不发起任何真实模型请求或付费调用；本轮未执行 pytest

## 0. v1 → v2 修改记录（逐条对照审查意见）

| # | 审查意见 | v2 处理位置 | 改动性质 |
| --- | --- | --- | --- |
| 1 | 空知识库不等于完全不能回答 | §1 可答性分层（五类问题 × 四档策略） | 推翻 v1「needs_facts 且 0 命中就短路」的全局规则 |
| 2 | 分类规则要完善 + 误判边界测试 | §2 多维打分 + 弃权阈值 + 负样本表 | v1 单靠关键词，改为分数 + 置信度 + 硬拒白名单 |
| 3 | 引用校验能力边界 | §3 断言分级 + verifier 只能降级不能升级 | 明确「相似度≠语义支持」，删除 v1 的隐式承诺 |
| 4 | sources 多租户 / 全局 URL 唯一 | §4.1 `owner_key` + 按 owner 唯一 + public 只读 | 删除 `ux_sources_url` 全局唯一索引 |
| 5 | valid_days / valid_until / published_at 统一 | §5 过期计算单一函数 + 优先级 + UTC + 未知日期 | 新增物化列 `expires_at`、互斥校验 |
| 6 | 严格模式与降级矩阵统一 | §9 三档 strict + 12 行矩阵（含"是否发模型""是否落库""前端可见性"） | 合并 v1 §7 与 §8 |
| 7 | T1/T2 实际范围 + 复用契约 | §11 范围表 + `TruthContext` 契约（标注未实现） | 把"预留挂钩"从能力描述降级为契约描述 |
| 8 | 外键/迁移/落库时机/状态长度/SSE 兼容 | §10 逐项代码依据；§7.3 落库时机修正；§4.3 `status` 长度 | v1 的"流式期间写 evidence"不成立，已修正 |
| 9 | 补 9 类专项测试 | §13.2 新增 T-INT-01…T-INT-12、T-SEC-01…03、T-MIG-01…03 | 测试数从"约 60"改为逐条编号 |

被 v1 保留的结论：契约仍用「纯文本 + `[E#]` 标记」，理由见 §7.2；校验失败仍「标注照发不重生成」，理由见 §9.3。

## 1. 空知识库语义：可答性分层（修正意见 1）

核心原则：**知识库为空不是"禁止回答"的充分条件**。真实性的最小承诺是"不把没根据的东西说成有根据"，不是"没有资料就不说话"。

### 1.1 问题分五类，策略四档

| 类别 | 判定要点 | 知识库为空时的行为 | claim_type | 用户可见标注 |
| --- | --- | --- | --- | --- |
| **A 普通知识**（稳定常识：概念、原理、语法、通识、写作/翻译/改写） | 不依赖"当前时刻"、不依赖用户私有资料、非高风险领域 | **允许基于模型知识回答**（不短路、不拒答） | `model_knowledge` | 「基于通用知识，未做实时核实」 |
| **B 实时/时效**（价格、股价、汇率、税率、政策、比分、新闻、开奖、天气、"最新/今年"） | 含时效锚点或随时间变化量 | **不编造数值**：说明本版本没有接入实时外部检索，无法给出当前值；给出"可在哪核验"而非伪造链接 | `unanswerable` | 「缺少可核验的实时来源」 |
| **C 用户指定资料**（"根据我上传的报告/我的知识库"、明确引用文件） | 用户显式把资料设为前提 | **硬拒答**：明确"没查到你指定的资料"，不猜测、不替代 | `unanswerable` | 「未检到你指定的资料」 |
| **D 专业高风险**（诊断、用药剂量、诉讼策略、投资买卖点、合同条款效力） | 领域白名单 + 具体决策/数值诉求 | 分两级：**具体数值/结论 → 硬拒答**；一般性科普 → 允许回答但强制风险声明 | `unanswerable` / `model_knowledge` | 「高风险领域，需专业来源/专业人士」 |
| **E 创作 / 代码 / 闲聊** | 生成性、无事实真值 | 正常回答；代码类「跑通了/测试通过」必须有真实执行结果，否则只能写"未执行" | `inference` | 无强制标注（代码例外） |

"硬拒答"仅两类：**C（用户指定资料缺失）** 和 **D 的具体数值/结论诉求**。A 与 E 永不因空库被拒；B 只拒绝给数值，不拒绝解释概念。

### 1.2 实时类（B）的外部检索通道：设计接口，不谎称已实现

T1/T2 **不接入**任何外部实时检索（无抓取、无第三方 API、无计费）。为避免"设计上有、代码里没有"的误解，这里只定义接口形状，并明确状态为**未实现**：

```text
class ExternalSourceProvider(Protocol):
    name: str                                    # 例: "official_gov_cn"
    async def lookup(self, query: str, *, deadline_ms: int) -> list[SourceCandidate]
# 候选必须携带 url / publisher / published_at / retrieved_at / content_sha256
# 无法核验的候选一律 status="rejected"，不允许进 evidence_block
```

实现落点：T2 之后单独立项（涉网络出口、robots/ToS、内容审核、缓存与时效），**不进 T1/T2 交付物**。在接口落地前，B 类回答固定走 §1.1 的"无法核验"路径，这也是当前唯一诚实的表述。

### 1.3 与"不编造"的关系

分层不是放宽真实性，而是把"能不能说"与"说的东西有没有依据"分开：
- 允许说（A/E）→ 必须标注知识来源等级（`model_knowledge`），不得声称"已查证/有资料显示"；
- 不允许说（B 数值 / C 缺失 / D 具体结论）→ 输出固定拒答文案，不产生任何模型调用；
- 中间态（D 科普、A 带时效暗示）→ 照答但降级标注。

## 2. 问题分类规则与误判边界（修正意见 2）

### 2.1 不用"关键词命中即拒答"，改为加权分数 + 弃权

`policy.classify(text, *, has_user_docs: bool) -> QueryClass` 输出：

```text
QueryClass:
  label        : general | realtime | user_docs | high_risk | creative | code
  score        : float 0..1        # 支持该 label 的加权证据强度
  confidence   : low | mid | high
  reasons      : list[str]         # 命中的信号名，仅用于审计与调试
  hard_refuse  : bool              # 只有 C 缺失 / D 具体数值 才可能为真
```

信号族（加权，任一单信号不足以判定）：

| 信号族 | 例 | 权重 | 说明 |
| --- | --- | --- | --- |
| 显式资料引用 | "我上传的""我的知识库""这份报告里""附件" | 0.9 | → C；`has_user_docs=False` 时直接 hard_refuse |
| 领域高风险词 | 剂量、诊断、靶向、条款效力、买入点、杠杆 | 0.6 | → D；需叠加"具体数值/决策诉求"才 hard_refuse |
| 时效锚点 | 今天/本周/最新/2026/现在/实时/收盘 | 0.5 | → B；仅当问的是"当前取值"才升 B |
| 数量/比较诉求 | 多少钱、排名、涨幅、税率是多少 | 0.4 | 与时效锚点或领域词同现才升 B/D |
| 生成性意图 | 写、改成、翻译、润色、脚本、函数 | 0.7 | → E（覆盖 B：写一首关于股价的诗是 E） |
| 用户私有前提 | 我的文件、我的账单、我的体检报告 | 0.8 | → C |

判定顺序（短路优先，避免"创作被当成查事实"）：**E 生成性意图 > C 显式资料引用 > D 高风险 > B 时效 > A 普通**。分数低于 `cls_threshold`（默认 0.45）→ `label=general`，绝不 hard_refuse。

### 2.2 弃权即安全：误判一律"多答少拒"

- 分类不确定（`confidence=low`）时：**不 hard_refuse**，按 general 回答并加 `model_knowledge` 标注；
- 只有 `confidence=high` 且 label ∈ {user_docs, high_risk} 才允许 hard_refuse；
- `strict=enforce` 也不得把 general 升级为拒答（严格模式只作用于"有证据但证据不合格"，见 §9）。

### 2.3 误判边界负样本（必须通过，否则规则不可上线）

| 输入 | 期望 | 反例风险 |
| --- | --- | --- |
| "帮我写一首关于今天股价的诗" | `creative`（不拒答） | 时效词"今天"+"股价"会被粗规则误判为 realtime |
| "光合作用是怎么回事" | `general` | 无信号词，不得因无证据拒答 |
| "量子纠缠通俗讲讲" | `general` | 含"多少"以外的量词时不得误判 |
| "Python 里 dict 怎么遍历" | `code` | 不得要求外部证据 |
| "我上传的那份合同里违约金是多少" | `user_docs` + `hard_refuse`（无文档时） | 有文档时必须能命中 |
| "这个药一次吃几片" | `high_risk` + `hard_refuse` | 必须拒具体剂量 |
| "感冒一般怎么护理" | `high_risk` 但**不** hard_refuse | 科普不拒 |
| "今年最新的个税起征点是多少" | `realtime`，不编数字 | 无实时通道时必须说无法核实 |
| "解释一下什么是起征点" | `general` | 同一词汇，问概念不得判实时 |
| "把这段话翻译成英文" | `creative`（生成性优先） | 含"这段话"不得判 user_docs |

这 10 条同时是 §13.1 的单元测试用例（T-UNIT-CLS-01…10）。

## 3. 引用校验的能力边界与断言分级（修正意见 3）

### 3.1 verifier 能做什么、不能做什么

能（机械校验，可复现）：
1. `marker` 是否存在于本次注入的 `E1..En`（越界 → 删标记并降级）；
2. 模型给出的引文字符串是否是**某一真实切片**的子串（归一化后）或相似度 ≥ `quote_min_sim`（默认 0.85，比 v1 的 0.6 更严，因为只做字面比对）；
3. 断言中的数字/百分比/日期是否出现在其引用的 quote 里（数字集合包含关系，含千分位、中文数字、单位归一化）；
4. 来源时效（§5）与多来源冲突（同一 claim 引用的 quote 相互矛盾词对命中）。

**不能**：
- 不能证明「quote 语义上支持该断言」（文本蕴含需要语义模型，T1 不做，T3 再评估）；
- 不能证明「该来源本身权威/正确」；
- 不能把模型自己写出的引文当作证据（模型产出的 quote 一律丢弃，只用于比对，不落库、不展示）；
- 不因校验通过就把断言升级为"已证实"。

因此 v2 明确：**"通过校验"= "引文真实且字面一致"，不等于"事实为真"**。这句话必须出现在 API 字段注释、前端 tooltip 和 README 里，不允许用"已验证"这种会被读成"确认为真"的措辞。

### 3.2 断言分级（六类，写进 `answer_claims.claim_type`）

| claim_type | 含义 | 判定来源 | 前端文案 |
| --- | --- | --- | --- |
| `verified` | 引文与断言字面高度一致（数字、单位、主体都出现在 quote 内） | verifier 机械通过 | 「引文已核对」 |
| `sourced` | 有真实 quote 指向，但语义支持未验证（字面不足或跨句推理） | 有 marker 且 quote 存在 | 「有来源，未充分验证」 |
| `model_knowledge` | 无证据，来自模型通用知识（A/E 类） | 无 marker + label=general/creative | 「通用知识，未实时核实」 |
| `inference` | 由证据/常识推出的结论 | 含推导词（因此/可见/说明）或跨证据合并 | 「推断」 |
| `forecast` | 预测、估算、情景假设 | 含"预计/可能/如果/区间" | 「预测/估算」 |
| `unverified` / `unanswerable` | 未核实 / 无法回答 | 校验失败降级、B/C/D 拒答 | 「未核实」/「无法回答」 |

约束：`verified` 只能由 verifier 机械规则产出，且**只能由 `sourced` 升级到 `verified`**，不能从 `inference` 升；verifier 一旦判定失败，只允许降级（`verified→sourced→unverified`），永不上调。

## 4. 数据模型（修正意见 4、5、8）

### 4.1 `sources`：按所有者唯一，不再全局唯一 URL

```text
id              bigint PK
owner_key       varchar(40) NOT NULL      -- "u:<user_id>" 或 "public"（系统登记）
user_id         int NULL  FK users.id ON DELETE CASCADE  -- public 行为 NULL
visibility      varchar(8) NOT NULL default 'private'    -- private|public
kind            varchar(16) NOT NULL      -- official|paper|news|database|doc
publisher       varchar(120) NULL
title           varchar(255) NULL
url             text NULL                 -- 必须可打开核验；本地文档为 NULL
url_sha256      char(64) NULL             -- url 归一化(去 utm/去尾斜杠/小写 host)后的 SHA-256
file_id         int NULL  FK knowledge_files.id ON DELETE SET NULL
published_at    timestamptz NULL
fetched_at      timestamptz NULL
content_sha256  char(64) NULL
trust_level     smallint NOT NULL default 3   -- 1..5
valid_days      int NULL                      -- 相对窗口
valid_until     timestamptz NULL              -- 绝对截止
expires_at      timestamptz NULL              -- 物化结果（§5 单一函数计算）
date_unknown    boolean NOT NULL default false -- published_at 缺失且属时效敏感类型
status          varchar(16) NOT NULL default 'active'  -- active|stale|blocked
note            varchar(255) NULL
created_at / updated_at timestamptz NOT NULL default now()
```

索引与约束：

- `CREATE UNIQUE INDEX ux_sources_owner_url ON sources (owner_key, url_sha256) WHERE url_sha256 IS NOT NULL;`
  —— **不使用 `(user_id, url)` 唯一**：PG 中 NULL 互不相等，`user_id IS NULL` 的公共行会失去唯一性；用非空 `owner_key` 才能让"个人来源"和"公共来源"各自去重、互不冲突。
- `CREATE INDEX ix_sources_owner_kind ON sources (owner_key, kind);`
- `CHECK trust_level BETWEEN 1 AND 5`；`CHECK visibility IN ('private','public')`；`CHECK (valid_days IS NULL OR valid_days >= 0)`；`CHECK NOT (valid_days IS NOT NULL AND valid_until IS NOT NULL)`（互斥，见 §5.3）。

访问控制（多租户）：

| 操作 | private（`owner_key='u:<me>'`） | public（`owner_key='public'`） |
| --- | --- | --- |
| 读 | 仅本人 | 所有登录用户只读 |
| 写/改/删 | 仅本人 | **任何用户不可写**；仅运维/迁移脚本（无对外端点） |
| 检索参与 | 仅本人会话 | 可在本人会话中作为候选，但 evidence 行仍绑定本人 message |

查询谓词统一为 `Source.owner_key.in_([f"u:{user.id}", "public"])`，且在 `retrieval` 层硬编码，不允许业务调用方自行拼。同一 URL 被两个用户登记 → 两行，`owner_key` 不同，不冲突、不串用；个人 A 的 evidence 不会因为 URL 相同而指向 B 的来源（evidence 存 `source_id`，不存 url）。

公共来源现状：**当前没有任何公共来源数据，也没有写入端点**（T1 只预留字段与只读谓词），避免"设计了但没人审"的内容责任问题。

### 4.2 `evidence`（一次回答的证据快照）

```text
id          bigint PK
message_id  int NOT NULL FK messages.id ON DELETE CASCADE   -- 必须是已落库的助手消息
marker      varchar(8) NOT NULL
source_id   bigint NULL FK sources.id ON DELETE SET NULL
file_id     int NULL    FK knowledge_files.id ON DELETE SET NULL
chunk_idx   int NULL
quote       text NOT NULL        -- 只来自真实切片/来源正文，≤400 字
locator     jsonb NULL
score       numeric(4,3) NULL
created_at  timestamptz NOT NULL default now()
```

`UNIQUE (message_id, marker)`；`CREATE INDEX ix_evidence_message ON evidence (message_id);`
理由：`messages.id` 是 `Integer` 主键（`models.py:52`），`evidence.message_id` 用 `sa.Integer` 外键即可，无需 bigint 不匹配。

### 4.3 `answer_claims`

```text
id bigint PK
message_id int NOT NULL FK messages.id ON DELETE CASCADE
idx int NOT NULL
text text NOT NULL                -- ≤500 字
claim_type varchar(16) NOT NULL   -- verified|sourced|model_knowledge|inference|forecast|unverified|unanswerable
evidence_markers jsonb NOT NULL default '[]'
verifier_status varchar(16) NOT NULL  -- ok|downgraded|rejected
verifier_note varchar(255) NULL       -- cite_not_found|quote_mismatch|number_mismatch|stale_source|contradiction|date_unknown
created_at timestamptz NOT NULL default now()
```

列宽核算：最长取值 `model_knowledge`(15)、`unanswerable`(12)、`downgraded`(10) 均 ≤ 列宽；`verifier_note` 最长 `number_mismatch`(15) ≤255。

### 4.4 `knowledge_files` 扩展（6 列，全 NULL 兼容旧数据）

`source_kind varchar(16) NULL`、`source_publisher varchar(120) NULL`、`source_url text NULL`、`published_at timestamptz NULL`、`valid_until timestamptz NULL`、`trust_level smallint NULL`。
语义：NULL = 用户上传但未登记来源 → 使用兜底 `kind='doc' / trust_level=3 / date_unknown=true`，且 UI 必须显示「未登记来源」，不得渲染成官方资料。

### 4.5 `model_usage` 状态长度问题（审查意见 8 的具体修正）

现状：`status: Mapped[str] = mapped_column(String(16))`（`models.py:155`），v1 计划写入 `insufficient_evidence`（21 字符）→ 在 PG 上会触发 `value too long for type character varying(16)`，直接 500。v2 改两处：

1. `status` 取值限定为 `ok | partial | failed | no_evidence`（最长 11，现列宽够用，**不改列宽**，零迁移风险）；
2. 新增 `truth_verdict varchar(20) NULL`（最长取值 `no_retrieval_channel`=19 / `retrieval_timeout`=17，够用），承载 §9 的 verdict，便于统计页与审计；`error` 列继续只放失败原因文本。

## 5. 过期计算统一规则（修正意见 5）

### 5.1 单一函数，任何地方不得各自算

```text
def resolve_expiry(published_at, fetched_at, valid_days, valid_until, *, now) -> Expiry:
    # 优先级 1：valid_until（绝对时间）优先，直接采用
    # 优先级 2：published_at + valid_days
    # 优先级 3：fetched_at   + valid_days   （仅当 published_at 缺失）
    # 优先级 4：都没有 → 永不过期，但 date_unknown=True
```

`Expiry(expires_at: datetime|None, basis: "valid_until"|"published_at"|"fetched_at"|"none", date_unknown: bool, stale: bool)`

### 5.2 时区与比较

- 全链路 UTC：库内 `timestamptz`，Python 一律 `datetime.now(timezone.utc)`，禁止 `datetime.now()` 裸调用（无 tzinfo 的 naive 时间直接视为非法输入并报错，不静默按本地时区解释）；
- `stale = expires_at is not None and expires_at <= now_utc`；
- 前端只做展示时区转换，不参与过期判定。

### 5.3 冲突与未知

- `valid_days` 与 `valid_until` 同时给出 → 写库前拒绝（400 / 校验异常），不"后者覆盖前者"；迁移与旧数据中若同时存在，读取时按 `valid_until` 处理并置 `note='both_validity_set'`；
- `published_at` 缺失：时效敏感 `kind ∈ {news, database}` 或 `label=realtime` → `date_unknown=True`，**不判过期**但回答里必须写"发布日期未知"，且不得把该来源当"最新"；
- `fetched_at` 缺失且 `published_at` 也缺失 → `expires_at=NULL`，`date_unknown=True`；
- `expires_at` 是物化列：写入时计算，读取时直接用；`valid_days`/`valid_until`/`published_at` 任一被 PATCH → 同事务重算 `expires_at`（并有测试 T-UNIT-TIME-04 覆盖）。

## 6. 迁移方案（含修订）

- 新 revision：`a1c9e7f20b31_phase9_truthfulness_t1.py`
  （v1 写的 `a1c9e7truth01` 含非十六进制字符，虽 alembic 不校验，但为与现有 12 位风格一致改为 `a1c9e7f20b31`）
- `down_revision = "f8a3d1c2b5e7"` —— 已核对为当前唯一 head（`migrations/versions/` 共 7 个版本，链 `526f851fd439 → 2ddb5c2264c3 → e1cc086f6005 → b1be196a7eab → c6d1f0a6e5b1 → d7e2a1b9c4f3 → f8a3d1c2b5e7`）
- upgrade 顺序：
  1. `create_table("sources")` + 2 索引 + CHECK + partial unique
  2. `create_table("evidence")` + 2 FK + 唯一约束 + 索引
  3. `create_table("answer_claims")` + 索引
  4. `add_column("knowledge_files")` ×6
  5. `add_column("model_usage", "truth_verdict")`（可空，无回填）
- downgrade 逆序：drop `truth_verdict` → 6 列 → 3 表（索引随表删除）；不 `DROP TYPE`（无枚举类型）、不 drop 既有列。
- 数据回填：**不做**。历史 `knowledge_files` 不自动生成来源，避免制造伪来源；`sources` 空表启动。
- 锁与耗时：纯新增 DDL；`ADD COLUMN ... NULL` 在 PG 14 只改目录，不重写表。
- 测试兼容：`tests/conftest.py:20-24` 的 `ALL_TABLES` 追加 `sources, evidence, answer_claims`；fixture 会话级先 `alembic downgrade base` 再 `upgrade head`（`conftest.py:27-35`），因此新迁移必须可双向执行，否则整个测试套件起不来。

## 7. RAG 接入聊天主链路

### 7.1 接入位置与形状

`routers/chat.py` 现状：用户消息在 `:94-97` 先提交；`get_settings` 在 `:99`；记忆注入 `:100-103`；历史拼装 `:105-111`；`gen()` 从 `:113` 开始。

v2 接入点：**`:97` 之后、`:105` 之前**（同步段完成分类与检索，避免在 `gen()` 里做 DB 查询；`gen()` 只负责发 SSE）。

```text
cls      = classify(payload.content, has_user_docs=...)      # §2
retrieval= retrieve_for_chat(db, user.id, payload.content, budget_chars=.., timeout_ms=..)  # §7.4
verdict  = decide(cls, retrieval, strict=settings.truthfulness_strict)                      # §9
system_prompt = BASE_PROMPT + memory_block + evidence_block(仅在 verdict 需要时) + truth_rules(cls)
```

### 7.2 契约：纯文本 + `[E#]`（保持 v1 结论，附理由）

- 免费模型在严格 JSON（schema 约束）下合规率不可控，失败即整答不可用；标记制失败可局部降级（§3.1）；免费模型中 JSON schema 的支持度难以统一（phase9 有 8 厂商 17 模型，见 §11）；
- 标记制下服务端可独立重建断言结构，不依赖模型输出格式；
- 代价：模型漏标/乱标，必须由 verifier 兜底（§3），因此不设"标记齐全率"作为验收门槛，只设"乱标必须被降级"。

### 7.3 证据落库时机（v1 的错误，已修正）

事实：助手消息**在流结束后**才写入（`chat.py:168-172`），且只在 `text` 非空时写；失败且无内容时直接 `return`（`:161-166`）。

因此：
- evidence / answer_claims 只能**在助手消息 flush 之后**写入，并与助手消息同一事务提交（`db.add(Message)` → `flush()` 取 `id` → `add_all(evidence)` → `commit()`）；
- SSE `evidence` 事件**不携带 `message_id`**（此时还不存在），只给 `marker/quote/source`；`message_id` 通过 `done` 之后的 `usage` 或额外 `done.message_id` 返回（v2 选择在 `done` 里给 `message_id`，旧客户端忽略未知字段无影响）；
- 失败且无文本 → 不落 evidence、不落 claims（避免孤儿行）；部分文本（`partial`）→ 照落，并在 `answer_claims.verifier_note='partial_stream'` 标记；
- `GET /evidence/messages/{id}` 只对已完成回答有效，查询不存在 → 404（与越权 404 同一响应，不泄露存在性）。

### 7.4 检索实现

- 复用 `knowledge/service.search()`（`:99-125`）：本人切片、`score>=0.12`、短语加成 0.25、`limit=8`；
- 外层追加：`score >= retrieval_min_score`（默认 0.25，比库内阈值更严）、同文件相邻切片去重（保留高分）、按 score 排序后按字符预算（默认 1200）裁剪、重新编号 `E1..En`；
- 超时：`retrieval_timeout_ms`（默认 800ms）。实现方式：在 `run_in_threadpool` 中执行 `asyncio.wait_for`；超时后**不取消 DB 连接上的查询**（SQLAlchemy 同步会话无法安全中断），而是记录 `retrieval_timeout`、丢弃结果、按 §9 降级。这是能力边界，必须写进 README（"超时只停止等待，不能保证查询立刻中止"）。
- T1/T2 不做向量检索；`search()` 是本人全量切片扫描，文档量大时慢，见 §15。

### 7.5 证据块格式（服务端生成，不是模型生成）

```text
<<<EVIDENCE_BEGIN>>>
[E1] 来源：<publisher 或 未登记>｜发布：<YYYY-MM-DD 或 未知>｜trust=<1-5>｜文件：<filename>#<chunk_idx>
原文：<≤400 字切片，<<< / >>> 按 untrusted_block 同规则转义>
<<<EVIDENCE_END>>>
规则：只能把 EVIDENCE 内原文当事实依据；事实句末尾标注 [E#]；无依据的内容必须标注为推断或说明未查到。
```

复用 `untrusted_block()`（`:128-142`）的转义与注入标记逻辑，避免证据块被文件内容"逃逸"。

## 8. SSE 协议扩展与前后端兼容（依据见 §10.5）

事件序列：`meta`（扩展）→ `evidence`（新增，可 0/1 次）→ `delta…` → `usage`（扩展）→ `warning?` → `done`（扩展）

```json
{"type":"evidence","verdict":"ok","count":2,"retrieval_ms":37,"date_unknown":false,
 "items":[{"marker":"E1","file_id":7,"filename":"报告.pdf","chunk_idx":3,"score":0.62,
           "quote":"…","source":{"kind":"doc","publisher":null,"published_at":null,
                                 "trust_level":3,"stale":false,"date_unknown":true}}]}
```

`done` 新增：`verdict`、`message_id`、`rejected_claims`、`claim_summary`（各类型计数）。

兼容性落地：
- 前端有两处 SSE 解析：`frontend/lib/api.ts:507-530`（页面级，`case "done"` 不带参数）与 `:599-609`（回调级，`case "done"` 取 `evt.partial`），两处均有 `default: break` → 未知 `evidence` 事件被安全忽略，**不报错、不断流**；v2 只需给回调级加 `case "evidence"` 与 `onEvidence`，页面级可后续补 UI；
- `done` 的新增字段对旧客户端是纯增量（旧代码只读 `partial`）；
- `meta` 只加字段不加语义变更，旧客户端 `onMeta` 收到未知字段无影响（`evt as never` 强转）；
- 事件里不含 `user_id`；`quote` 仅本人文件内容，不写 `security_events.detail`（该列 `String(255)`，`models.py:132`）。

## 9. 严格模式与降级矩阵（统一修正意见 6）

### 9.1 三档 strict

| 档位 | 含义 | 默认 |
| --- | --- | --- |
| `off` | 只记录 verdict，不改变输出，不插入提示 | — |
| `warn` | 记录 + 在回答后追加可见提示 + `verdict` 徽标 | ✅ 默认 |
| `enforce` | C（指定资料缺失）与 D（高风险具体数值）硬拒答；其余仍 warn | — |

配置项：`truthfulness_strict: off|warn|enforce`（默认 `warn`）、`retrieval_min_score`、`evidence_budget_chars`、`retrieval_timeout_ms`、`cls_threshold`。`config.py:27` 是 `extra="ignore"` 的 pydantic-settings，新增项按现有风格加带类型默认值字段即可，未知环境变量不影响启动。

### 9.2 统一矩阵（每行都写明：是否发模型 / 是否落库 / 用户是否可见 / verdict）

| # | 场景 | 发模型? | 落库 | 用户可见 | verdict |
| --- | --- | --- | --- | --- | --- |
| 1 | A/E 类，检索有命中但未注入 | 是 | evidence 不落、claims 记 `model_knowledge` | 标注「通用知识」 | `unverified` |
| 2 | A 类，无任何命中 | 是 | claims 记 `model_knowledge` | 标注「未实时核实」 | `unverified` |
| 3 | B 类（实时），无外部通道 | **否**（固定文案） | `model_usage.status=no_evidence`，`truth_verdict=no_retrieval_channel` | 「无法核实当前值 + 可核验方向」 | `no_retrieval_channel` |
| 4 | C 类，指定资料缺失，strict=enforce | **否** | 同上，`truth_verdict=no_evidence` | 固定拒答文案 | `insufficient` |
| 5 | C 类，指定资料缺失，strict=warn/off | 是 | claims `unverified` | 回答 + 「未找到你指定的资料」横幅 | `insufficient` |
| 6 | D 类具体数值/决策 | **否** | `no_evidence` | 拒给数值 + 专业渠道 | `insufficient` |
| 7 | D 类科普 | 是 | claims `model_knowledge` + 风险声明 | 风险声明 | `unverified` |
| 8 | 有证据，`[E#]` 全部可解析且引文一致 | 是 | evidence + claims(`verified`) | 徽标：「引文已核对」 | `ok` |
| 9 | 有证据，引文不足/跨句 | 是 | claims(`sourced`) | 「有来源，未充分验证」 | `sourced_unverified` |
| 10 | `[E#]` 越界 / quote 不在切片内 | 是 | claims 降级 + `verifier_note` | 标记被删、句标注「未核实」 | `unverified` |
| 11 | 数字/日期与 quote 不符 | 是 | claims 保留 + `number_mismatch` | 「数字未核实」+ `rejected_claims+1` | `unverified` |
| 12 | 来源过期 / 发布日期未知（时效类） | 是 | `source.stale` / `date_unknown` | 橙色「来源已过期」/「发布日期未知」 | `sourced_unverified` 或 `unverified` |
| 13 | 多来源互相矛盾 | 是 | claims 保留双方，`contradiction` | 必须显示「来源存在矛盾」 | `unverified` |
| 14 | 检索 DB 异常 | 是（无证据） | `truth_verdict=retrieval_failed` | 顶部提示「资料检索失败」 | `retrieval_failed` |
| 15 | 检索超时 | 是（无证据） | `retrieval_timeout` | 「资料检索超时」 | `retrieval_timeout` |
| 16 | verifier 自身异常 | 是 | 整答 `unverified`，`verifier_error` | 「未完成核实」 | `unverified` |
| 17 | 客户端断连 / 上游断流（现有 partial 语义） | — | 有文本则落，claims 标 `partial_stream` | 现有 warning 文案不变 | `unverified` |

### 9.3 三条铁律

1. **不得静默**：任何降级至少在 `done.verdict` + `warning` 文案 + 前端徽标 中出现，且必须落库可回查；`off` 档也不允许"既不标注也不记录"。
2. **不阻断可用性**：真实性链路异常不改 HTTP 状态、不断流（除 #17 沿用现有流式语义）；回答照发，只改 verdict。
3. **失败即降级不重生成**：校验失败只降级标注，不二次调用模型（避免费用、延迟与内容漂移）；`enforce` 也只在 §9.1 的两类前置拒答，不对已生成内容删句。

## 10. 当前代码核对依据（修正意见 8，逐项）

| 核对项 | 代码事实 | 对设计的影响 |
| --- | --- | --- |
| 主键/外键类型 | `messages.id`、`knowledge_files.id` 均为 `Integer` 主键（`models.py:52,237`）；`knowledge_chunks.file_id` 用 `ForeignKey(..., ondelete="CASCADE")`（`:271-273`） | `evidence.message_id/file_id` 用 `sa.Integer`，`ON DELETE CASCADE`（随消息/文件删除）；`sources.file_id` 改 `SET NULL` 保留 URL 登记 |
| 迁移链 | 7 个版本，head `f8a3d1c2b5e7`，其 `down_revision='d7e2a1b9c4f3'` | 新 revision 的 `down_revision` 只能是 `f8a3d1c2b5e7`；若并行分支另建 head 会形成多头，本分支不改 phase9 |
| 消息落库时机 | 用户消息 `:94-97` 立刻 commit；助手消息 `:168-172` 在流结束且 `text` 非空时才写；失败无文本直接 return `:161-166` | evidence 必须与助手消息同事务、flush 后写；SSE 里不带 `message_id`，改在 `done` 给 |
| `model_usage.status` 宽度 | `String(16)`（`models.py:155`），现有取值 `ok/partial/failed` | v1 的 `insufficient_evidence`(21) 会溢出 → 改 `no_evidence`(11) + 新增 `truth_verdict varchar(20)` |
| `security_events.detail` | `String(255)`（`:132`） | 审计只写分类与计数，不写问题原文，避免截断与内容外泄 |
| SSE 前端解析 | `api.ts:507-530`、`:599-609` 两处 switch，均有 `default: break` | 新增 `evidence` 事件对旧客户端安全；只需回调级加 handler |
| 检索实现 | `service.search()` `:99-125`，阈值 0.12、`limit=8`、短语 +0.25、本人切片全量扫描 | 外层加严阈值与预算；性能风险见 §15 |
| 文档注入隔离 | `untrusted_block()` `:128-142`，`INJECTION_PATTERNS` `:15-24` | 证据块复用同一转义；evidence 注入不引入新的指令执行面 |
| 配置 | `config.py` pydantic-settings，`extra="ignore"`（`:27`） | 新增 5 个配置字段即可，不影响既有 `.env` |
| 测试清理 | `conftest.py:20-24` 的 `ALL_TABLES` 显式列表；`:27-35` 会话级 `downgrade base` → `upgrade head` | 必须同步加 3 张表，否则 TRUNCATE 漏表导致测试互相污染；迁移不可回滚会让全部测试起不来 |

## 11. T1/T2 实际范围与复用契约（修正意见 7）

### 11.1 本阶段交付边界（事实性声明）

| 项 | T1 | T2 | 状态 |
| --- | --- | --- | --- |
| `sources/evidence/answer_claims` 表 + 迁移 | ✅ | — | 设计完成，代码未写 |
| `truthfulness/` 七模块骨架 | ✅ | 扩展 | 设计完成，代码未写 |
| 只读接口 `/evidence/messages/{id}`、`/sources` CRUD | ✅ | — | 设计完成，代码未写 |
| 聊天主链路检索 + evidence 事件 + 标记注入 | — | ✅ | 设计完成，代码未写 |
| verifier v0（机械校验） | — | ✅ | 设计完成，代码未写 |
| 17 域逐域接入 | — | — | **未实现**，只有 §11.3 契约 |
| 语音/视频主助手接入 | — | — | **未实现**，只有 §11.3 契约 |
| 外部实时来源检索（B 类） | — | — | **未实现**，只有 §1.2 接口形状 |
| 语义蕴含校验 | — | — | **未实现**（T3 评估） |

### 11.2 单一入口契约（各域复用，不允许各写一套）

```text
async def evaluate(*, db, user_id, query, answer_text, cls, retrieval, strict) -> TruthOutcome
TruthOutcome: verdict / evidence[] / claims[] / notices[] / usage_status / truth_verdict
```

禁止事项：任何域自行拼接 evidence 文本、自行判定"有无来源"、自行决定是否标注。所有域只能调用 `evaluate()` 并使用其返回的 `notices`。

### 11.3 17 域与语音/视频如何复用（明确标注"未实现"）

- **17 域**：每域在生成回答后调用同一 `evaluate()`；域特有的"必须可追溯的数字"（热量、心率区间、净值、开奖号、赔率）通过 `domain_rules` 声明式配置（哪些字段必须命中 quote 的数字），不写域内代码分支。T4 才逐域实现，本轮不写。
- **文字主助手**：T2 即接入，是唯一已完成设计的通道。
- **语音/视频主助手**：同一 `evaluate()`，但两类断言天然无法核验——语音转写文本（ASR 误差）与画面内容（"我看到画面里有…"）。契约要求：ASR 来源标记为 `unverified`（不得声称逐字准确）；画面描述若无截帧哈希与目标检测结果，只能标 `unverified` 并提示"无法确认"；**当前无 ASR、无视频理解、无截帧留存代码（应用代码中 websocket/webrtc/getUserMedia 命中 0）**，因此这部分是纯契约，不是能力。
- **AI 编程域**："测试通过/已部署"必须有真实执行记录（命令、退出码、日志哈希），否则只能写"未执行"。当前设备任务通道只有配对码/任务队列/审批/回执（`docs/DEVICE-AGENT-PROTOCOL.md`），无测试执行器，故此条在 T4 之后才可能落地。

## 12. 接口面（增量，不改既有契约）

- `GET /api/v1/evidence/messages/{message_id}` → `{verdict, truth_verdict, claims[], evidence[]}`；仅本人，他人/不存在统一 404
- `GET /api/v1/sources`（本人 + public 只读列表）、`POST /api/v1/sources`（只写本人）、`PATCH /api/v1/sources/{id}`（仅本人；public 行 403）、`DELETE`（软删 `status='blocked'`）
- `GET /api/v1/knowledge/search`：`hits[]` 增 `source{...}`、`date_unknown`；旧字段保留（`knowledge.py:184-203` 现有五个字段不动）
- `/chat/stream`：请求体不变；响应仅增事件与字段（§8）

## 13. 测试方案（修正意见 9）

现状基线：仓库自带证据 `evidence/pytest-190905.txt` 为 `106 passed`；本轮未跑测试，不声称任何通过数。

### 13.1 单元（新增约 46 项）

- 分类 `T-UNIT-CLS-01…10`：§2.3 的 10 条负样本，逐条断言 `label` 与 `hard_refuse`
- 分类补充 `T-UNIT-CLS-11…14`：阈值弃权（score<0.45 必须 general）、enforce 不升级 general、有文档时 C 类不 hard_refuse、生成性优先覆盖时效
- 过期 `T-UNIT-TIME-01…06`：四种优先级、UTC 比较、`valid_days`+`valid_until` 互斥报错、`published_at` 缺失→`date_unknown`、PATCH 后 `expires_at` 重算
- 契约 `T-UNIT-CON-01…05`：`[E#]` 解析、越界、重复标记、句子切分、无标记事实句降级
- 校验 `T-UNIT-VER-01…08`：quote 子串、相似度 0.85 边界、数字千分位/中文数字归一化、单位不符、日期不符、只能降级不能升级、模型自带 quote 被丢弃、verifier 抛错→整答 unverified
- 来源 `T-UNIT-SRC-01…05`：`owner_key` 生成、同 owner 同 URL 唯一冲突、不同 owner 同 URL 允许、public 不可写（服务层拒绝）、trust_level CHECK

### 13.2 集成（新增 18 项，逐条编号）

| ID | 场景 | 关键断言 |
| --- | --- | --- |
| T-INT-01 | 上传→提问→有命中 | SSE 顺序 `meta→evidence→delta…→done`；`done.verdict=ok`；DB 有 evidence 且 `message_id` 等于落库助手消息 |
| T-INT-02 | 空检索 + A 类普通知识 | **stub POST 次数 = 1**（不短路）；`done.verdict=unverified`；claims 全为 `model_knowledge`；无 evidence 行 |
| T-INT-03 | 空检索 + C 类 + enforce | **stub POST 次数 = 0**；固定拒答文案；`model_usage.status=no_evidence`、`truth_verdict=insufficient`；无 model_post |
| T-INT-04 | 空检索 + B 类实时 | POST=0；文案含"无法核实"；**响应中不含任何数字型"当前值"**；无伪造 URL |
| T-INT-05 | 检索超时（monkeypatch sleep 1.2s，timeout=800ms） | 流不中断；`verdict=retrieval_timeout`；`warning` 出现；耗时 < 2s |
| T-INT-06 | 检索抛 DB 异常 | 流不中断；`verdict=retrieval_failed`；回答照发 |
| T-INT-07 | 模型乱标引用（返回 `[E9]` 与自造 quote） | 标记被删、自造 quote 不落库；句降级 `unverified`；`rejected_claims>=1` |
| T-INT-08 | 数字错误（quote 是 12%，回答写 21%） | `verifier_note=number_mismatch`；保留原句；`rejected_claims=1`；前端文案"数字未核实" |
| T-INT-09 | 来源过期（`valid_until` 昨天） | `source.stale=true`；`verdict=sourced_unverified`；橙色标注字段存在 |
| T-INT-10 | 来源冲突（两切片数字互斥） | 必须出现矛盾提示；`verifier_note=contradiction`；不静默择一 |
| T-INT-11 | 断流（stub 发半截后关闭） | 沿用现有 partial 语义：`done.partial=true`、`warning` 存在、不重试、不切换；claims 标 `partial_stream` |
| T-INT-12 | 多租户越权：A 用户读 B 的 message evidence | 404（与不存在同响应）；A 的 sources 列表不含 B 的 private 行 |
| T-SEC-01 | 跨用户同 URL 登记 | 两行独立、不冲突；A 的 evidence 不指向 B 的 source |
| T-SEC-02 | public 来源 PATCH/DELETE | 403；DB 未变 |
| T-SEC-03 | 证据块注入（文档内含 `<<<EVIDENCE_END>>>`） | 转义生效；system prompt 不出现第二个结束标记 |
| T-MIG-01 | `upgrade head` | 3 表 + 7 列（6 + truth_verdict）存在；索引/约束存在 |
| T-MIG-02 | `downgrade base` → `upgrade head` | 无残留、无报错（fixture 本身跑这条） |
| T-MIG-03 | 旧数据兼容 | 升级前已存在的 `knowledge_files` 行读取正常，`source` 兜底为 `doc/3/date_unknown` |

### 13.3 17 域验收模板（T4 起逐域执行，本轮不执行）

每域固定 3 条：有来源→带引用且 `verified`；无来源→按 §1.1 分层行为；数字型域→答案数字必须能在 quote 中找到，否则 `downgraded`。

## 14. 实施时的文件改动清单（当前均未改动）

新增：`backend/app/truthfulness/{__init__,policy,sources,retrieval,contract,verifier,store}.py`；`backend/migrations/versions/a1c9e7f20b31_phase9_truthfulness_t1.py`；`backend/tests/test_phase9_truthfulness_unit.py`；`backend/tests/test_phase9_truthfulness_chat.py`；`backend/tests/test_phase9_truthfulness_migration.py`；`frontend/components/SourcesPanel.tsx`
修改：`app/models.py`、`app/routers/chat.py`、`app/routers/knowledge.py`、`app/config.py`、`tests/conftest.py`、`frontend/lib/api.ts`、`frontend/app/page.tsx`、`README.md`

## 15. 风险与待解决项

风险（按严重度）：

1. **分类误判仍有残余**：规则 + 阈值只能降低误拒率，不能消除；靠 §2.2 弃权策略把"误拒"压到只剩 C/D 两类，但 D 类领域词表需要人工维护。
2. **`verified` 措辞可能被误读**：字面一致 ≠ 事实为真；已在 §3.1 规定 UI/API 文案，但需要产品确认字眼（建议用「引文已核对」而不是「已验证」）。
3. **免费模型标记合规率**：漏标会导致"无依据句"只能整体降级为 `unverified`，用户观感是"每条都未核实"，需要前端分层展示而非一律红标。
4. **`search()` 全量扫描**：文档多时 P95 会逼近 800ms 超时，超时只停等待不能中断查询，可能出现连接占用；T2 后需评估 pgvector 或倒排。
5. **公共来源无审核流程**：字段已预留但无写入端点；一旦开放必须有审核与下架机制，否则会把"错误来源"变成"系统背书"。
6. **`truth_verdict` 新列**：统计页/导出若按固定列名渲染需同步；纯新增可空列风险低但需在实施时回归一次报表页。
7. **新增首包延迟**：检索同步发生在流开始前，最坏 +800ms；需要实测 P95 并考虑"先 meta 后检索"的优化（会改变 SSE 顺序，暂不做）。
8. **部分文本 + 证据**：断流时 answer 与 evidence 可能不完整，`partial_stream` 只是标记，不保证一致性。

待产品/审查拍板（3 项，其余已按本文决定并可被否决）：

1. `verified` 的用户可见措辞（「引文已核对」vs「有来源」）。
2. 默认 strict 档位是否为 `warn`（本文取 `warn`；`enforce` 会让空库新用户体验更硬）。
3. 公共来源是否在 T2 之后立刻开放写入端点（本文建议延后到有审核流程时）。

## 16. 本稿不包含

- 不改任何业务代码、测试、配置、`.env`、前端；不建库、不跑迁移、不跑 pytest（本轮）
- 不合并、不部署、不重启、不发起真实模型请求或付费调用
- 不含 17 域实现、语音/视频接入、外部实时检索实现、语义蕴含校验（T3+）
