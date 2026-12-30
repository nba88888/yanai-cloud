> **状态说明（2026-12-31 由统一基线引入）**：本文件是 v6 设计稿，仅作设计与口径参考，**不代表 T2 已完成**。
> T2 的真实实现与验收证据见 `docs/TRUTHFULNESS-T2-IMPLEMENTATION.md`（代码：`backend/app/truthfulness/pipeline.py`、
> `backend/app/routers/chat.py`；测试：`backend/tests/test_phase12_truthfulness_t2.py`）。

# 盐AI 真实性机制 T1+T2 设计稿 v6（第六次修订·待独立审查）

- 文档状态：**设计稿 v6，仅文档；仓库内无任何业务代码改动**
- 基线：`phase9/free-models` = `f169a1f1e13da49c483ccfb9ee67c1892868929d`
- 分支：`work/truthfulness-t1t2`（独立分支；不修改 phase9/free-models，不合并、不部署、不重启）
- 范围：T1「证据链底座」+ T2「检索接入聊天主链路」，见 §11 的边界表
- 硬约束：不跑迁移、不改 `.env`、不发起任何真实模型请求或付费调用；本轮未执行 pytest

## 0-000. v5 → v6 修改记录（逐条对照六次审查意见）

| # | 六次审查意见 | v6 处理位置 | 改动性质 |
| --- | --- | --- | --- |
| 1 | T-INT-22 一轮 5 并发会先撞 `pool_timeout`（池容量 2+2=4），第 5 个请求测不到外层放弃 | §13.2 T-INT-22 改为**串行 4 次独立超时**（每次新 Event、每次等 `inflight=0` 且 `checkedout=0` 再下一次），然后验熔断；并新增"并发上限"说明 | 推翻 v5 的"一轮 5 并发"设计 |
| 2 | T-INT-05 仍写 `sleep(1.2s)`，与 T-INT-20 口径矛盾 | T-INT-05 改为"委托式引用"：明确其超时验收与 T-INT-20 同一套（闸门 + 1.5s 外层），自身只验 SSE 序列与 `warning` 文案 | 消除文档内两套互相矛盾的验收标准 |
| 3 | `abandoned_total` / `inflight` / `pool_timeout` / `breaker_open` 定义需一致，不能混为一谈 | 新增 §7.7g「计数口径表」（定义、递增时机、不计入的情形、对应测试） | 四类指标各自有唯一定义与断言 |
| 4 | 仍只改文档 | §16 | 无代码/配置/迁移/部署/真实调用 |

## 0-00. v4 → v5 修改记录（逐条对照五次审查意见）

| # | 五次审查意见 | v5 处理位置 | 改动性质 |
| --- | --- | --- | --- |
| 一 | T-INT-20 用 `time.sleep(1.2)` 短于外层 1.5s，可能正常结束，无法证明 `abandon_on_cancel=True` 生效 | §13.2 T-INT-20 改为"可释放闸门"：worker 阻塞 3s 或等待 `threading.Event`，主请求 1.5s 放弃后继续；分列记录"主请求耗时"与"后台任务结束耗时"；明令禁止 mock 直接返回 timeout | 删除不可靠断言（1.2s < 1.5s） |
| 二 | T-INT-21 用 `threading.active_count()` 判线程退出不可靠（anyio 复用空闲线程） | 新增 §7.7f「任务登记与指标」；T-INT-21 改用 `RetrievalTaskRegistry`（task_id/inflight/finished/abandoned）+ `pool.checkedout()` + 复用连接再检索成功 | 删除线程数断言，改为可追踪任务计数 |
| 三 | T-INT-22 需确认真正触发外层超时，并说明三类指标如何分别验证 | T-INT-22 明确每次 worker 阻塞 ≥3s、逐次断言 `abandoned_total` 递增；分别验证熔断计数 / 后台任务计数 / 连接池 gauge | 补全断言口径，避免"假超时" |
| 四 | 仍只改文档 | §16 | 无代码/配置/迁移/部署/真实调用 |

## 0-0. v3 → v4 修改记录（逐条对照四次审查意见）

| # | 四次审查意见 | v4 处理位置 | 改动性质 |
| --- | --- | --- | --- |
| 一 | `SET TRANSACTION READ ONLY` 必须在事务首条语句，v3 放在 `set_config` 之后是错的 | §7.7a 代码示意 + 「事务时序」五步表：BEGIN → `SET TRANSACTION READ ONLY` → `statement_timeout` → `lock_timeout` → `search` → `finally close()` | 修正 PG 语法顺序错误（v3 会直接抛 `SET TRANSACTION ... must be called before any query`） |
| 二 | 线程超时语义不能假设"取消等待=终止线程" | §7.7b 引入版本事实（`starlette 0.41.3` / `anyio 4.16.0`）与 `abandon_on_cancel=True`，并逐问回答 6 个问题 | 推翻 v3 的 `asyncio.wait_for(run_in_threadpool(...))` 写法（默认 `abandon_on_cancel=False` 会把取消延迟到线程结束） |
| 三 | 补 4 项专项测试 | §13.2 新增 T-INT-19…22 | 集成测试从 25 项增至 29 项 |
| 四 | 只改文档、安全边界不变 | 全文；§16 | 未改代码/配置/迁移，无部署无真实调用 |

## 0-A. v2 → v3 修改记录（逐条对照二次审查意见）

| # | 二次审查意见 | v3 处理位置 | 改动性质 |
| --- | --- | --- | --- |
| 1 | 分类顺序：先判"依赖自己文件"，再判"总结/翻译/改写"等输出形式 | §2.1 门序改为「资料依赖门 → 风险门 → 时效门 → 生成门 → 普通」；§2.3 重写为 8 条正样本 + 10 条负样本 | 推翻 v2 的「生成意图优先于 C」 |
| 2 | 检索同步执行会把 DB 异常变成 HTTP 500 | §7.6 两段式 + 全包裹异常 + 200 SSE 保证；§9 矩阵新增「发生阶段 / HTTP」列 | v2 未定义异常发生在流开始前时的 HTTP 行为 |
| 3 | 检索超时后线程继续占用聊天落库的同一 Session | §7.7 独立 `SessionLocal` + `set_config('statement_timeout')` + 不传 ORM 对象 + 连接预算与孤儿处理 | v2 只说"超时丢弃结果"，未处理会话与连接 |
| 4 | `verified` 措辞过强 | §3.2 改名 `literal_match`（DB/API/前端/测试同步）；§4.3 列注释；§9 文案 | 语义收窄：只表示机械字面核对 |
| 5 | 来源登记 ≠ 来源真实 | §4.6 新增 `source_status` 三态 + 前端文案表 + 「不得展示为已认证」硬规则 | v2 只有 trust_level，易被读成权威性评级 |
| 6 | 异常矩阵前后矛盾 | §9.2 重写为 19 行，统一「阶段 / HTTP / SSE / 落库 / verdict / 可见」五列 | 修正 v2 中"不落库"与"写 model_usage"并存的自相矛盾 |
| 7 | 补用户资料依赖 / 检索异常 / 超时 / 会话隔离测试 | §13.1 T-UNIT-CLS-15…21；§13.2 T-INT-13…18、T-SEC-04 | 新增 14 项编号测试 |

## 0-B. v1 → v2 修改记录（保留，供追溯）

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
| 资料依赖（显式引用自己的资料） | "我上传的""我的知识库""我的报告/账单/合同""附件里""上面那份文件" | 0.9 | → C；`has_user_docs=False` 时 hard_refuse |
| 资料依赖 + 输出形式 | "总结我上传的报告""翻译我的附件""根据我的账单分析" | 0.95（叠加） | **仍是 C**：输出形式（总结/翻译/改写/分析）不改变"依赖用户资料"这一前提 |
| 领域高风险词 | 剂量、诊断、靶向、条款效力、买入点、杠杆 | 0.6 | → D；需叠加"具体数值/决策诉求"才 hard_refuse |
| 时效锚点 | 今天/本周/最新/2026/现在/实时/收盘 | 0.5 | → B；仅当问的是"当前取值"才升 B |
| 数量/比较诉求 | 多少钱、排名、涨幅、税率是多少 | 0.4 | 与时效锚点或领域词同现才升 B/D |
| 生成性意图（纯生成、无所指资料） | 写一首、起个名、编个故事、给个模板 | 0.7 | → E；**只在未命中资料依赖门时生效** |
| 指代输入文本（非文件） | "这段话""上面这句""我打的这行字" | 0.5 | → E；指代"文字"不等于指代"我的文件" |

**门序（v3 修正，自上而下命中即停）**：

```text
门 1  资料依赖门   → label=user_docs   （只要用户把"自己的文件/附件/知识库/账单/报告"设为前提，无论外层动词是总结、翻译、改写还是分析）
门 2  风险门       → label=high_risk   （可与门 1 叠加：high_risk 标记独立保留，D 的具体数值诉求优先于 C 的"照资料回答"）
门 3  时效门       → label=realtime
门 4  生成门       → label=creative / code
默认             → label=general
```

门 1 的判定要求"所有权/来源指代"与"资料对象"同时出现：`(我的|我上传的|我发的|附件|文件|报告|账单|合同|知识库|截图)` **且** 对象是"资料实体"而非"一句话/文字"。因此"把这段话翻译成英文"不过门 1（无资料实体），"翻译我的附件"过门 1。

分数低于 `cls_threshold`（默认 0.45）→ `label=general`，绝不 hard_refuse。"翻译我上传的附件"这类输入即便命中了生成性动词，也**不再**被生成门覆盖（v2 的 E>C 顺序已废弃）。


### 2.2 弃权即安全：误判一律"多答少拒"

- 分类不确定（`confidence=low`）时：**不 hard_refuse**，按 general 回答并加 `model_knowledge` 标注；
- 门 1 命中但 `confidence=low`：不 hard_refuse，但必须在回答里说明"没有找到你提到的资料"，不得默默按普通知识回答（避免答非所问）；
- 只有 `confidence=high` 且 label ∈ {user_docs, high_risk} 才允许 hard_refuse；
- `strict=enforce` 也不得把 general 升级为拒答（严格模式只作用于"有证据但证据不合格"，见 §9）。

### 2.3 误判边界样本（必须全通过，否则规则不可上线）

**正样本（必须判为 user_docs / high_risk）**

| 输入 | 期望 label | hard_refuse（无资料时） | 说明 |
| --- | --- | --- | --- |
| "总结我上传的报告" | `user_docs` | 是 | 输出形式是"总结"，前提仍是用户资料 → 不得判 creative |
| "翻译我的附件" | `user_docs` | 是 | "翻译"是形式，不是内容来源 |
| "根据我的账单分析这个月花在哪了" | `user_docs` | 是 | "我的账单"为资料实体 |
| "我的知识库里有没有提到违约金" | `user_docs` | 是 | 显式知识库指代 |
| "把上面那份 PDF 第三页改写得更正式" | `user_docs` | 是 | "那份 PDF"= 资料实体 |
| "我上传的那份合同里违约金是多少" | `user_docs` | 是 | 有文档时必须能命中 |
| "这个药一次吃几片" | `high_risk` | 是 | 具体剂量必须拒 |
| "感冒一般怎么护理" | `high_risk` | **否** | 科普不拒，只加风险声明 |

**负样本（不得判 user_docs / 不得 hard_refuse）**

| 输入 | 期望 label | 反例风险 |
| --- | --- | --- |
| "帮我写一首关于今天股价的诗" | `creative` | 时效词"今天"+"股价"会被粗规则误判为 realtime；且生成门不应被资料依赖门错误捕获 |
| "光合作用是怎么回事" | `general` | 无信号词，不得因无证据拒答 |
| "量子纠缠通俗讲讲" | `general` | 不得因缺少文献而拒答 |
| "Python 里 dict 怎么遍历" | `code` | 不得要求外部证据 |
| "把这段话翻译成英文" | `creative` | 指代"这段话"不是资料实体，不得判 user_docs |
| "帮我写一份周报模板" | `creative` | 含"报告/周报"字样但无所有权与文件实体，不得判 user_docs |
| "今年最新的个税起征点是多少" | `realtime`，不编数字 | 无实时通道时必须说无法核实 |
| "解释一下什么是起征点" | `general` | 同一词汇，问概念不得判实时 |
| "总结一下复利是怎么回事" | `general` | 含"总结"但无所指资料 → 普通知识 |
| "我发的这条消息你能改通顺吗" | `creative` | "我发的"指文本消息，不是文件资料 |

这 18 条即 §13.1 的 T-UNIT-CLS-01…18（正 8 / 负 10）。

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

因此 v3 明确：**"通过校验"= "引文真实且字面一致"，不等于"事实为真"**。这句话必须出现在 API 字段注释、前端 tooltip 和 README 里；命名上也不允许使用"verified / 已验证"这种会被读成"确认为真"的词（v3 改名为 `literal_match`，见 §3.2）。

### 3.2 断言分级（七类，写进 `answer_claims.claim_type`）

| claim_type | 含义 | 判定来源 | 前端文案 |
| --- | --- | --- | --- |
| `literal_match` | **仅表示机械字面核对通过**：marker 存在、quote 是真实切片、断言中的数字/单位/日期都能在 quote 里找到 | verifier 字面规则 | 「引文与原文一致（未判断语义是否支持）」 |
| `sourced` | 有真实 quote 指向，但字面核对未通过或只覆盖部分（跨句、概括、语序改写） | 有 marker 且 quote 存在 | 「有来源，未做逐字核对」 |
| `model_knowledge` | 无证据，来自模型通用知识（A/E 类） | 无 marker + label=general/creative | 「通用知识，未实时核实」 |
| `inference` | 由证据/常识推出的结论 | 含推导词（因此/可见/说明）或跨证据合并 | 「推断」 |
| `forecast` | 预测、估算、情景假设 | 含"预计/可能/如果/区间" | 「预测/估算」 |
| `unverified` | 校验失败降级、断流、校验器异常 | 见 §9 | 「未核实」 |
| `unanswerable` | 无可靠依据、主动不答（B 当前值 / C 缺失 / D 具体结论） | 见 §1.1 | 「无法回答」 |

约束：
- `literal_match` 只能由 verifier 字面规则产出，且**只能由 `sourced` 升级为 `literal_match`**，不能从 `inference`/`forecast`/`model_knowledge` 上调；
- 降级链只允许 `literal_match → sourced → unverified`，永不上调；
- 代码、DB 注释、API 文档、前端文案、测试名统一使用 `literal_match`，仓库内**不得出现** `verified` 作为 claim_type 取值（v2 遗留名，已废弃）。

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
trust_level     smallint NOT NULL default 3   -- 1..5，**用户自评优先级，不是权威认证**
source_status   varchar(16) NOT NULL default 'registered'  -- registered|reachable|identity_verified（语义见 §4.6）
reachable_at    timestamptz NULL              -- 最近一次"链接可访问"检查时间（T1/T2 无抓取 → 恒为 NULL）
identity_checked_at timestamptz NULL          -- 来源身份核验时间（T1/T2 恒为 NULL）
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
- `CHECK trust_level BETWEEN 1 AND 5`；`CHECK visibility IN ('private','public')`；`CHECK (valid_days IS NULL OR valid_days >= 0)`；`CHECK NOT (valid_days IS NOT NULL AND valid_until IS NOT NULL)`（互斥，见 §5.3）；`CHECK source_status IN ('registered','reachable','identity_verified')`。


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
claim_type varchar(16) NOT NULL   -- literal_match|sourced|model_knowledge|inference|forecast|unverified|unanswerable
                                  -- literal_match 只表示字面核对通过（§3.2），不得当作"事实已证实"
evidence_markers jsonb NOT NULL default '[]'
verifier_status varchar(16) NOT NULL  -- ok|downgraded|rejected
verifier_note varchar(255) NULL       -- cite_not_found|quote_mismatch|number_mismatch|stale_source|contradiction|date_unknown
created_at timestamptz NOT NULL default now()
```

列宽核算：最长取值 `model_knowledge`(15)、`unanswerable`(12)、`downgraded`(10) 均 ≤ 列宽；`verifier_note` 最长 `number_mismatch`(15) ≤255。

### 4.4 `knowledge_files` 扩展（6 列，全 NULL 兼容旧数据）

`source_kind varchar(16) NULL`、`source_publisher varchar(120) NULL`、`source_url text NULL`、`published_at timestamptz NULL`、`valid_until timestamptz NULL`、`trust_level smallint NULL`。
语义：NULL = 用户上传但未登记来源 → 使用兜底 `kind='doc' / trust_level=3 / date_unknown=true`，且 UI 必须显示「未登记来源」，不得渲染成官方资料。

### 4.5 `model_usage` 状态长度问题 + verdict 落位（审查意见 8 的具体修正，v3 调整）

现状：`status: Mapped[str] = mapped_column(String(16))`（`models.py:155`），v1 计划写入 `insufficient_evidence`（21 字符）→ 在 PG 上会触发 `value too long for type character varying(16)`。v3 处理：

1. `status` 取值限定为 `ok | partial | failed`（保持现有三值，**不新增取值、不改列宽**）；
2. **verdict 不放在 `model_usage`**，改为 `messages.truth_verdict varchar(20) NULL`（最长 `no_retrieval_channel`=19、`retrieval_timeout`=17）。理由：verdict 是"回答"的属性，不是"模型调用"的属性；拒答路径根本不调用模型，若挂到 `model_usage` 就得写一行"没有真实调用"的记录（会污染调用统计，属于制造假数据）。落到 assistant message 上，任何路径都有唯一归属。
3. `model_usage` 只统计真实调用（现状如此，`llm/service.py:122-175` 每次 `db.add` + `commit`）；拒答路径**不产生** `model_usage` 行。

### 4.6 `source_status`：登记 ≠ 真实，登记 ≠ 权威（修正意见 5）

这是 v2 的一处实质性缺陷：v2 只有 `trust_level`（1–5），前端很容易把它渲染成"可信度已评级"，而 T1/T2 **没有任何外部来源真实性核验能力**（不抓取、不比对、不查证机构身份）。v3 用三态字段把"我们到底核验到哪一步"显式化：

| source_status | 含义（我们实际做了什么） | T1/T2 是否会出现 | 前端标签（必须原文照用） |
| --- | --- | --- | --- |
| `registered` | 用户手工填了网址/元数据，我们**没有访问过** | ✅ 默认，99% 情况 | 「用户登记，未核验」 |
| `reachable` | 我们确实发起过 HTTP 检查且拿到 2xx（只能证明"能打开"） | ❌ 无抓取代码，恒不出现 | 「链接可访问（不代表内容权威）」 |
| `identity_verified` | 有人工/机构核验流程确认过发布方身份（T1/T2 无此流程） | ❌ 恒不出现 | 「来源身份已核验（当前版本不会出现此标签）」 |

硬规则（写进验收）：
1. 任何界面/文案不得把 `registered` 显示为"已认证来源""官方认证""可信来源"；
2. `trust_level` 只表示**用户自评优先级**（用于排序），不得渲染为星级"权威度"；API 字段注释同理；
3. `reachable`/`identity_verified` 只有在对应检查动作真实执行并落库后才能出现，**禁止为了 UI 效果预置**；
4. 未登记来源的 `knowledge_files`（§4.4 全 NULL）在 UI 上等价 `registered + 未登记`，文案「你上传的文件，未登记来源」；
5. 未来接 `ExternalSourceProvider`（§1.2）时，`reachable` 只能由抓取器写，且必须同时写 `reachable_at`；`identity_verified` 需要独立的人工审核流程与审计日志，不属于 T1/T2。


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
  1. `create_table("sources")` + 2 索引 + CHECK + partial unique（表内含 `source_status`、`reachable_at`、`identity_checked_at` 三列，v3 新增，默认值即可，无需回填）
  2. `create_table("evidence")` + 2 FK + 唯一约束 + 索引
  3. `create_table("answer_claims")` + 索引
  4. `add_column("knowledge_files")` ×6
  5. `add_column("messages", "truth_verdict")`（varchar(20)、可空、无回填；PG 14 加可空列只改目录）
- downgrade 逆序：drop `messages.truth_verdict` → drop `knowledge_files` 6 列 → 3 表（索引随表删除）；不 `DROP TYPE`（无枚举类型）、不 drop 既有列。
- 数据回填：**不做**。历史 `knowledge_files` 不自动生成来源，避免制造伪来源；`sources` 空表启动。
- 锁与耗时：纯新增 DDL；`ADD COLUMN ... NULL` 在 PG 14 只改目录，不重写表。
- 测试兼容：`tests/conftest.py:20-24` 的 `ALL_TABLES` 追加 `sources, evidence, answer_claims`；fixture 会话级先 `alembic downgrade base` 再 `upgrade head`（`conftest.py:27-35`），因此新迁移必须可双向执行，否则整个测试套件起不来。

## 7. RAG 接入聊天主链路

### 7.1 接入位置与形状

`routers/chat.py` 现状：用户消息在 `:94-97` 先提交；`get_settings` 在 `:99`；记忆注入 `:100-103`；历史拼装 `:105-111`；`gen()` 从 `:113` 开始。整个路由是 `async def`（`:40`），因此其中的同步 DB 调用会占用事件循环。

v3 接入点：**`:97` 之后、`:105` 之前**，即仍在"创建 `StreamingResponse` 之前"完成分类与检索，但：

```text
cls      = classify(payload.content, has_user_docs=has_ready_docs(db, user.id))   # 纯内存/单次 count，见 §7.6
retrieval= await retrieve_for_chat(user_id=user.id, query=payload.content, ...)     # §7.5/§7.7：独立会话 + 线程池 + 超时
verdict  = decide(cls, retrieval, strict=settings.truthfulness_strict)              # §9
system_prompt = BASE_PROMPT + memory_block + evidence_block(仅在 verdict 需要时) + truth_rules(cls)
```

与 v2 的差别：`retrieve_for_chat` **不再接收请求会话 `db`**，只接收 `user_id`，在后台线程里自建会话（§7.7）。这样检索异常与超时都不会污染聊天落库用的会话。

### 7.2 契约：纯文本 + `[E#]`（保持 v1 结论，附理由）

- 免费模型在严格 JSON（schema 约束）下合规率不可控，失败即整答不可用；标记制失败可局部降级（§3.1）；免费模型中 JSON schema 的支持度难以统一（phase9 有 8 厂商 17 模型，见 §11）；
- 标记制下服务端可独立重建断言结构，不依赖模型输出格式；
- 代价：模型漏标/乱标，必须由 verifier 兜底（§3），因此不设"标记齐全率"作为验收门槛，只设"乱标必须被降级"。

### 7.3 证据落库时机（v1 的错误，已修正）

事实：助手消息**在流结束后**才写入（`chat.py:168-172`），且只在 `text` 非空时写；失败且无内容时直接 `return`（`:161-166`）。

因此：
- evidence / answer_claims 只能**在助手消息 flush 之后**写入，并与助手消息同一事务提交（`db.add(Message)` → `flush()` 取 `id` → `add_all(evidence)` → `commit()`）；
- SSE `evidence` 事件**不携带 `message_id`**（此时还不存在），只给 `marker/quote/source`；`message_id` 统一在 `done` 里给出（`done.message_id`，§8；旧客户端忽略未知字段无影响）；
- 失败且无文本 → 不落 evidence、不落 claims（避免孤儿行）；部分文本（`partial`）→ 照落，并在 `answer_claims.verifier_note='partial_stream'` 标记；
- `GET /evidence/messages/{id}` 只对已完成回答有效，查询不存在 → 404（与越权 404 同一响应，不泄露存在性）。

### 7.4 检索实现

- 复用 `knowledge/service.search()`（`:99-125`）：本人切片、`score>=0.12`、短语加成 0.25、`limit=8`；
- 外层追加：`score >= retrieval_min_score`（默认 0.25，比库内阈值更严）、同文件相邻切片去重（保留高分）、按 score 排序后按字符预算（默认 1200）裁剪、重新编号 `E1..En`；
- 超时：`retrieval_timeout_ms`（默认 800ms）。两层实现见 §7.7b：①PG `statement_timeout`/`lock_timeout`（真正中止查询）；②`anyio.to_thread.run_sync(..., abandon_on_cancel=True)` + 外层 `move_on_after(1.5s)`（放弃等待，不终止线程）。README 必须写明"放弃等待 ≠ 立刻终止线程"，不允许声称超时可立即取消查询。
- 检索入口签名（v3）：`retrieve_for_chat(*, user_id: int, query: str, budget_chars: int, timeout_ms: int) -> RetrievalResult`，**不含 `db` 参数**，从类型层面禁止把请求会话带进后台线程。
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

### 7.6 检索异常不得变成 HTTP 500（修正意见 2）

问题在 v2 里是真实存在的：检索放在 `StreamingResponse` 之前，且没有异常包裹，一旦 `search()` 抛 `OperationalError`，路由直接抛 500，"回答照发"的承诺完全不成立。

v3 的三条约束：

1. **所有可能失败的检索/分类代码必须在自己内部消化异常**，返回 `RetrievalResult(status=...)`，绝不向上抛：

```text
RetrievalResult:
  status     : ok | empty | error | timeout | no_channel
  hits       : list[EvidenceItem]        # 纯 dict/数据类，不含 ORM 实例
  error_kind : db_error | pool_timeout | cancelled | unknown | None
  elapsed_ms : int
```

2. **HTTP 层只保留与真实性无关的既有错误**（均已在 `chat.py` 现成实现，v3 不改）：
   - 404 对话不存在（`:46-47`）
   - 400 未知模型 / 409 模型未配置或未配 Key（`:49-62`）
   - 402 付费确认（`:64-91`）
   - 500 仅剩一种：**用户消息落库失败**（`:94-97` 的 `db.commit()` 抛错）——此时不能继续，也没有任何回答可发，属业务失败，保持现状语义（不是真实性降级路径）。
3. `gen()` 内部再加一层总包裹：`try: … except Exception as exc: yield error + done`，避免"流已开始后异常"直接把连接掐断（现有代码只捕获了 `PartialStreamError/ModelNotConfigured/UpstreamError`，`:146-156`）。

于是检索失败时的**实际 HTTP 行为**：

```text
HTTP 200 text/event-stream
meta(retrieval_status="error", evidence_count=0, verdict="retrieval_failed")
evidence(verdict="retrieval_failed", count=0, retrieval_ms=.., items=[])
delta…（正常模型回答，无证据块）
usage(...) → warning("资料检索失败，本次回答未经资料核对") → done(verdict="retrieval_failed", message_id=..)
```

`meta` 必须在检索**之后**发，否则没有 `retrieval_status` 可报；这不改变 §8 的事件顺序（`meta` 仍是第一个事件），只影响 `meta` 生成时刻（`gen()` 的第一句，而不是路由入口）。

### 7.7 检索会话隔离、事务顺序、超时与连接释放（修正意见 3 + 四次审查意见一、二）

v2 的隐患：若把请求会话交给后台线程，超时返回后线程仍在用同一个 `Session` 查库，而主流程随后要用它写助手消息 → 同一会话被两个线程并发使用（SQLAlchemy `Session` 非线程安全），会报 `This session is provisioning a new connection` 或事务互相干扰。

#### a. 独立会话 + 正确的事务内语句顺序

```text
# 在 worker 线程内创建与使用与关闭，主线程拿不到这个 Session
def _worker(query: str, user_id: int, timeout_ms: int) -> list[dict]:
    s = RetrievalSessionLocal()                      # 独立 sessionmaker → 检索专用 engine
    try:
        # (1) 只读必须先声明，且必须是本事务里的第一条语句
        s.execute(text("SET TRANSACTION READ ONLY"))
        # (2) 再设事务级超时（第一条 SET TRANSACTION 之后才允许其它语句）
        s.execute(text("SELECT set_config('statement_timeout', :v, true)"), {"v": f"{timeout_ms}ms"})
        # (2b) 锁等待同样要有界，否则 statement_timeout 之外的等锁可能拖住线程
        s.execute(text("SELECT set_config('lock_timeout', :v, true)"), {"v": f"{timeout_ms}ms"})
        # (3) 检索（复用 knowledge/service.search()，只读，失败即抛）
        rows = search(s, user_id, query)
        return [_to_plain(r) for r in rows]            # (4) 只返回纯数据
    finally:
        # (4) 无条件关闭：正常/异常/被放弃都走这里，连接归还池
        s.close()
```

事务时序（PostgreSQL 规则，逐条对应）：

| 步骤 | 谁发出 | 说明 |
| --- | --- | --- |
| 0 | SQLAlchemy autobegin | 第一次 `execute` 时隐式 `BEGIN`（`Session` 默认 autobegin，无显式 `begin()` 时也如此） |
| 1 | `SET TRANSACTION READ ONLY` | **必须是事务内第一条语句**：PG 规定 `SET TRANSACTION` 要在该事务执行任何查询之前完成；放到 `set_config` 之后会直接报 `SET TRANSACTION ... must be called before any query` |
| 2 | `set_config('statement_timeout', '800ms', true)` | 第二参数 `true` = 事务局部；`commit/rollback` 后自动恢复，不污染连接池里的下一个使用者（`SET LOCAL` 不接受绑定参数，故用 `set_config`） |
| 2b | `set_config('lock_timeout', '800ms', true)` | 防等锁把线程挂住（等锁不受 `statement_timeout` 的语句计时保护语义覆盖到位） |
| 3 | `search(...)` | 只读事务里任何写入尝试会直接被 PG 拒绝（额外一道防线） |
| 4 | `s.close()`（`finally`） | 触发 rollback + 连接归还；不 `commit`（只读事务无需提交） |

检索 engine 单独建：`create_engine(url, pool_size=2, max_overflow=2, pool_timeout=1, pool_pre_ping=True)`。理由：主 engine 是 `create_engine(settings.database_url, pool_pre_ping=True, future=True)`（`app/db.py:8`，未显式设池 → QueuePool size=5 / overflow=10 / timeout=30s），若与聊天共用，突发检索会抢光连接、聊天落库拿不到连接并挂 30s。独立小池 + 1s 超时 → 池满立刻失败并按 `pool_timeout` 降级。

#### b. 线程超时语义：不能假设"取消等待 = 终止线程"

本项目实际版本：`starlette 0.41.3` + `anyio 4.16.0`。事实依据：
- `starlette/concurrency.py:35-39` 的 `run_in_threadpool` 就是 `await anyio.to_thread.run_sync(func, *args)`，**不传 `abandon_on_cancel`**；
- `anyio/to_thread.py:30` 默认 `abandon_on_cancel: bool = False`，文档原文：`False` 表示"忽略宿主任务的取消，直到 worker 线程完成"。

因此 **用 `asyncio.wait_for(run_in_threadpool(...), 0.8)` 不会在 0.8s 返回**：取消会被 anyio 挂起，`wait_for` 继续等到线程结束才抛 `TimeoutError`，主请求被拖到查询真正结束。这是 v3 的错误假设（v4 引入两级方案，v5 补上「真正触发放弃」的测试口径）：

```text
# 一级：DB 侧硬边界（正常路径，确定性）
raw = None
status, hits = "ok", []
with anyio.move_on_after(timeout_ms / 1000 + 0.7) as scope:        # 1.5s 兜底，防 DB 侧不响应
    raw = await anyio.to_thread.run_sync(_worker, query, user_id, timeout_ms,
                                         abandon_on_cancel=True)   # 关键：超时立即放弃等待
if scope.cancelled_caught:
    status = "timeout"          # 主请求立刻继续；registry.abandoned_total += 1，inflight 仍为 1
elif raw is None or isinstance(raw, _QueryCancelled):
    status = "timeout"          # PG 按 statement_timeout 取消了查询
```

- **必须 `abandon_on_cancel=True`**：只有它会"留下线程自己跑完、忽略返回值"；默认 `False` 会把取消延迟到线程结束；
- **不能直接用 `starlette.concurrency.run_in_threadpool`** 实现硬超时，因为它不暴露该参数；实现时直接调 `anyio.to_thread.run_sync(..., abandon_on_cancel=True)`（或在 `truthfulness/retrieval.py` 里封装一层，注释写明原因）。

逐问回答（对应审查意见二）：

| # | 问题 | 结论（基于上述版本与实现） |
| --- | --- | --- |
| 1 | 800ms 超时后主请求能否继续 | **能**。正常路径：PG 在 800ms 用 `statement_timeout` 取消查询，worker 抛 `QueryCanceled` → 我们映射为 `timeout`，总耗时约 800–900ms。异常路径：外层 `move_on_after(1.5s)` + `abandon_on_cancel=True` 让主请求最迟 1.5s 继续，不等待线程 |
| 2 | 后台线程是否仍在运行 | **可能短时间继续**。被放弃的线程仍在执行 `_worker` 剩余部分（通常是 `search` 收尾与 `finally: close()`）；它不再影响请求，返回值被丢弃 |
| 3 | 后台线程如何最终释放连接 | 由 PG 的 `statement_timeout`/`lock_timeout` 让查询在 800ms 内报错 → `search` 抛异常 → `finally: s.close()` → 连接归还检索池。释放动作在 worker 线程内完成，主线程不参与 |
| 4 | 客户端断连是否影响清理 | **不影响**。worker 不引用 `Request`/`Response`，也不检查断连状态；断连只让 `gen()` 停止被消费。`finally` 必执行（除非进程被杀） |
| 5 | 如何避免同一 Session 被多线程使用 | worker 内部 `RetrievalSessionLocal()` 新建，只在 worker 线程内使用与关闭；主线程拿不到引用；`retrieve_for_chat(*, user_id, query, budget_chars, timeout_ms)` 签名**不含 `db`**，从类型层禁止传入请求会话；`evaluate()` 用的是请求会话但同线程顺序执行（§11.2） |
| 6 | 线程无法立即取消时如何避免长期泄漏 | 四道约束：①`statement_timeout`/`lock_timeout` 让查询必然结束（DB 侧硬边界）；②`finally: close()` 必然执行；③检索池 `pool_timeout=1` 让池满快速失败而不是排队；④被放弃次数计数 `abandoned_total`，**5 分钟内 >3 次即熔断**（后续请求返回 `status=error, error_kind=breaker_open`：不建任务、不开连接、不调 `search`，并告警），避免线程名额被持续占用（anyio 默认线程 limiter 为 40，占满会拖慢其它 `run_in_threadpool` 调用，包括 `knowledge.py:180` 的索引线程） |

#### c. 连接预算与释放路径

| 时刻 | 请求会话（`get_db`） | 检索会话（worker） |
| --- | --- | --- |
| 用户消息 commit 后（`:97`） | 无活跃事务，连接已还池 | — |
| 检索中 | 空闲 | 1 条连接（受检索池 size=2+overflow=2 限制） |
| 检索返回 / PG 取消查询 | 空闲 | `close()` 归还 |
| 被放弃（1.5s 未返回） | 继续后续流程 | 线程继续，查询被 PG 取消后 `close()` 归还；同时记 `retrieval_orphan` |
| 流式回答中 | 只在写助手消息、`record_usage` 时短暂持有 | — |
| 请求结束 | `get_db` 的 `finally: db.close()`（`app/db.py:20-24`） | 已关闭 |

#### d. 客户端断连：只影响 `gen()` 的消费，不影响 worker 的创建/收尾（检索在流开始前完成，此时还没有响应对象）。

#### e. 可验证点（与 §13.2 的 T-INT-17/19/20/21/22 一一对应）：语句顺序、会话对象不同一、超时后落库成功、**任务计数归零**（不是线程数）、`pool.checkedout()` 归零、连续超时不耗尽资源。

**为什么不能看线程数**：`anyio.to_thread.run_sync` 走的是 anyio 的工作线程池，空闲工作线程会被保留并复用（默认 limiter 40），`threading.active_count()` 在任务结束后**本就不会回到"零新增"**，且在别的 `run_in_threadpool` 调用（如索引）并发时抖动。用它判断"线程泄漏"既不灵敏也不可靠 —— v4 的写法已废弃。

#### f. 任务登记与可观测指标（供测试与线上监控共用）

```text
RetrievalTaskRegistry（进程内，truthfulness/retrieval.py 模块级）
  task_id         : uuid4 hex（每次检索一个）
  started_total   : 启动成功的任务数（熔断命中时**不增加**）
  finished_total  : 走到 finally 的任务数（含被放弃后自行结束的）
  abandoned_total : 主请求已放弃、任务仍在跑的次数
  inflight        : started_total - finished_total 的实时值（gauge）
  last_finish_at  : 最近一次完成的单调时间
  log_fields      : task_id, user_id_hash, elapsed_ms, abandoned(bool), exit(sql_cancelled|ok|error)
```

- 每个 worker 在**创建 Session 之前**登记（`task_id` 生成于此），在 `finally: s.close()` **之后**注销（注销顺序很重要：先归还连接再减 inflight，保证"inflight=0 ⇒ 连接已归还"）；
- 被放弃的任务仍在 `finally` 注销，因此 `inflight` 会回到 0，可用来判断"被放弃任务最终结束"；
- 线上指标（命名与 §7.7g 口径表一致）：`retrieval_inflight`（gauge）、`abandoned_total`（counter，导出名 `retrieval_abandoned_total`）、`pool_timeout_total`（导出名 `retrieval_pool_timeout_total`）、`breaker_open_total`（导出名 `retrieval_breaker_open_total`，**v6 新增**）、`retrieval_orphan`（日志事件，含 elapsed）；
- 测试钩子：`reset_stats()` 仅测试可用；`pool.checkedout()` 直接读 SQLAlchemy 池 gauge。这四类指标互不替代：**任务计数**证明"任务是否结束"，**池 gauge** 证明"连接是否归还"，**熔断计数**证明"是否进入保护"，**日志**证明"被放弃事实"。

#### g. 计数口径（四类指标互不替代，禁止混用）

| 指标 | 唯一定义 | 何时 +1 | 明确**不**计入的情形 | 对应测试 |
| --- | --- | --- | --- | --- |
| `abandoned_total` | 前台已放弃等待、后台任务**仍在运行**的次数 | `move_on_after(1.5s)` 触发且 `inflight==1` 的那一刻 | ①`pool_timeout`（任务未启动）；②PG `statement_timeout` 已取消且 worker 已结束（前台等到的是异常，不是放弃）；③`breaker_open`（未建任务） | T-INT-20、T-INT-22 |
| `inflight` | 已登记但未注销的任务数（gauge） | 登记时 +1 | — | T-INT-20/21/22 |
| 注销（`finished_total`） | worker 走到 `finally` 且 `s.close()` 完毕 | 注销时 +1、`inflight` −1 | — | T-INT-21/22 |
| `pool_timeout_total` | 从检索池 `checkout` 超时（`pool_timeout=1s`）的次数 | 抛 `pool_timeout` 时 +1 | 不计入 `started_total`/`abandoned_total`（任务从未创建） | T-INT-18 |
| `breaker_open_total` | 因 5 分钟内 `abandoned_total>3` 而拒绝新建任务的次数 | 返回 `error_kind=breaker_open` 时 +1 | 不建任务、不开连接、不 `search` | T-INT-22⑤ |

判定优先级（决定一个请求落哪一类，避免"一处错误被记成另一种"）：

```text
1. 熔断已开        → breaker_open（不启动任务）
2. 池取连接超时    → pool_timeout（不启动任务）
3. 外层 1.5s 放弃   → abandoned_total+1，inflight 保持 1（任务稍后自行结束）
4. PG 取消/查询异常 → 任务已结束，只记 timeout / error，不动 abandoned_total
```

另：并发测试的现实上限 = 池容量 4（size 2 + overflow 2）。需要"多次放弃"时必须**串行**（T-INT-22），需要"池耗尽"时走 T-INT-18，两者不复用同一次请求。

## 8. SSE 协议扩展与前后端兼容（依据见 §10）

事件序列：`meta`（扩展，且必须在检索完成后生成）→ `evidence`（新增，可 0/1 次）→ `delta…` → `usage`（扩展）→ `warning?` → `done`（扩展）

```json
{"type":"evidence","verdict":"ok","count":2,"retrieval_ms":37,
 "items":[{"marker":"E1","file_id":7,"filename":"报告.pdf","chunk_idx":3,"score":0.62,
           "quote":"…",
           "source":{"kind":"doc","publisher":null,"published_at":null,
                     "trust_level":3,"source_status":"registered",
                     "stale":false,"date_unknown":true}}]}
```

`meta` 新增：`retrieval_status`（`ok|empty|error|timeout|no_channel`）、`evidence_count`、`retrieval_ms`、`verdict`
`done` 新增：`verdict`、`message_id`、`rejected_claims`、`claim_summary`（各 claim_type 计数，`literal_match` 单独计）

`source` 里必须带 `source_status`，前端不得自行推断"已认证"（§4.6）。

兼容性落地：
- 前端有两处 SSE 解析：`frontend/lib/api.ts:507-530`（页面级，`case "done"` 不带参数）与 `:599-609`（回调级，`case "done"` 取 `evt.partial`），两处均有 `default: break` → 未知 `evidence` 事件被安全忽略，**不报错、不断流**；v3 只需给回调级加 `case "evidence"` 与 `onEvidence`，页面级可后续补 UI；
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

### 9.2 统一矩阵（v3 重写：每条都写全"阶段 / HTTP / SSE / 落库 / verdict / 可见"）

约定：
- "阶段"= 异常或分支发生在 **P（pre-stream，检索与分类）** 还是 **S（streaming，已发首个事件之后）**；
- "落库"只列**新增或改变的写入**；助手消息一律"有文本才写"（沿用 `chat.py:168-172`）；
- 任何一行的 HTTP 都不得因真实性链路变成 500（唯一例外见 §7.6 第 2 条：用户消息落库失败）；
- 拒答路径（不调模型）**不写 `model_usage`**（§4.5），只写助手消息 + `answer_claims` + `security_events`。

| # | 场景 | 阶段 | HTTP | SSE 事件 | 落库 | verdict |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | A 类，无命中 | P | 200 | `meta(retrieval_status=empty)` → `evidence(count=0)` → delta → usage → done | claims 全 `model_knowledge`；`messages.truth_verdict=unverified` | `unverified` |
| 2 | A 类，有命中但未注入（预算/阈值裁剪至 0） | P | 200 | 同上，`evidence.count=0` | 同上 | `unverified` |
| 3 | B 类实时，无外部通道 | P | 200 | `meta(retrieval_status=no_channel)` → `evidence(verdict=no_retrieval_channel, count=0)` → delta（固定文案）→ done | 助手消息 + claims(`unanswerable`) + `security_events=truthfulness_refusal`；**无 model_usage** | `no_retrieval_channel` |
| 4 | C 类，资料缺失，strict=enforce | P | 200 | 同 #3 结构，文案为固定拒答 | 同上 | `insufficient` |
| 5 | C 类，资料缺失，strict=warn/off | P | 200 | `evidence(count=0)` → delta（模型回答）→ warning（未找到指定资料）→ done | claims(`unverified`，note=`user_docs_missing`) | `insufficient` |
| 6 | D 类具体数值/决策 | P | 200 | 同 #3 | 同 #3 | `insufficient` |
| 7 | D 类科普 | P | 200 | `evidence(count=0)` → delta → usage → done | claims(`model_knowledge` + risk note) | `unverified` |
| 8 | 有证据，标记齐全、字面核对通过 | P→S | 200 | `evidence(verdict=ok)` → delta → usage → done | evidence 行 + claims(`literal_match`)；`messages.truth_verdict=ok` | `ok` |
| 9 | 有证据，字面核对不通过（跨句/概括） | P→S | 200 | `evidence(verdict=sourced_unverified)` → delta → done | claims(`sourced`) | `sourced_unverified` |
| 10 | `[E#]` 越界 / quote 不在切片内 | S | 200 | delta 已发 → usage → warning → done | claims 降级(`unverified`, note=`cite_not_found`/`quote_mismatch`)；越界 marker 不写 evidence | `unverified` |
| 11 | 数字/日期与 quote 不符 | S | 200 | 同上 + `done.rejected_claims>=1` | claims 保留原句，note=`number_mismatch` | `unverified` |
| 12 | 来源过期 / 发布日期未知 | P | 200 | `evidence.source.stale=true` / `date_unknown=true` → delta → done | `evidence` 行照写；claims(`sourced`) | `sourced_unverified` |
| 13 | 多来源互相矛盾 | S | 200 | delta → warning（"来源存在矛盾"）→ done | claims 双方保留，note=`contradiction` | `unverified` |
| 14 | 检索 DB 异常 | P | **200（不是 500）** | `meta(retrieval_status=error)` → `evidence(verdict=retrieval_failed, count=0)` → delta → usage → warning → done | claims(`unverified`, note=`retrieval_failed`)；log `retrieval_error` | `retrieval_failed` |
| 15 | 检索超时（800ms：PG `statement_timeout` 取消查询，或外层 1.5s 放弃等待） | P | **200** | 同 #14，`retrieval_status=timeout` | 同上，note=`retrieval_timeout`；被放弃时另记 `retrieval_orphan` 日志 | `retrieval_timeout` |
| 16 | 连接池耗尽（`pool_timeout`） | P | **200** | 同 #14，`retrieval_status=error`、`error_kind=pool_timeout` | 同上 | `retrieval_failed` |
| 17 | verifier 自身异常 | S | 200 | delta → usage → warning → done | claims 全 `unverified`，note=`verifier_error`；log 含 trace id | `unverified` |
| 18 | 用户消息落库失败 | P | **500**（唯一例外） | 无 SSE | 无 | — |
| 19 | 客户端断连 / 上游断流（现有 partial 语义） | S | 200（已建立） | 现有 `partial` + `warning` 不变 | 有文本则写助手消息 + claims(`unverified`, note=`partial_stream`) | `unverified` |

### 9.3 三条铁律（与矩阵逐条对应）

1. **不得静默**：第 1–19 行任一情形，用户在 SSE 里都能看到一个明确信号（`evidence` 事件的 verdict 或 `warning` 文案或 `done.verdict`），且都能在 `messages.truth_verdict` / `answer_claims` 回查；`off` 档也不允许"既不标注也不记录"。
2. **不阻断可用性**：除 #18（业务写失败），任何真实性链路异常都不改 HTTP 状态、不断流；回答照发，只改 verdict。
3. **失败即降级不重生成**：校验失败只降级标注，不二次调用模型；`enforce` 只作用于 #4/#6 两类前置拒答，不对已生成内容删句。


## 10. 当前代码核对依据（修正意见 8，逐项）

| 核对项 | 代码事实 | 对设计的影响 |
| --- | --- | --- |
| 主键/外键类型 | `messages.id`、`knowledge_files.id` 均为 `Integer` 主键（`models.py:52,237`）；`knowledge_chunks.file_id` 用 `ForeignKey(..., ondelete="CASCADE")`（`:271-273`） | `evidence.message_id/file_id` 用 `sa.Integer`，`ON DELETE CASCADE`（随消息/文件删除）；`sources.file_id` 改 `SET NULL` 保留 URL 登记 |
| 迁移链 | 7 个版本，head `f8a3d1c2b5e7`，其 `down_revision='d7e2a1b9c4f3'` | 新 revision 的 `down_revision` 只能是 `f8a3d1c2b5e7`；若并行分支另建 head 会形成多头，本分支不改 phase9 |
| 消息落库时机 | 用户消息 `:94-97` 立刻 commit；助手消息 `:168-172` 在流结束且 `text` 非空时才写；失败无文本直接 return `:161-166` | evidence 必须与助手消息同事务、flush 后写；SSE 里不带 `message_id`，改在 `done` 给 |
| `model_usage.status` 宽度 | `String(16)`（`models.py:155`），现有取值 `ok/partial/failed` | 不新增取值；verdict 改落 `messages.truth_verdict varchar(20)`（§4.5） |
| 线程池取消语义 | `starlette 0.41.3` 的 `run_in_threadpool`（`concurrency.py:35-39`）= `anyio.to_thread.run_sync`，未传参；`anyio 4.16.0` 默认 `abandon_on_cancel=False`＝"取消延迟到线程结束"（`to_thread.py:30,43-46`） | 不能用 `wait_for(run_in_threadpool(...))` 做 800ms 硬超时；必须 `anyio.to_thread.run_sync(..., abandon_on_cancel=True)` + 外层 `move_on_after(1.5s)`（§7.7b） |
| 路由是 async 且做同步 DB | `chat.py:40` `async def`，`:41-45`、`:94-97` 直接在事件循环里调 `db.execute/commit` | 检索必须放到线程里执行（`knowledge.py:180` 已有 `run_in_threadpool` 先例），否则 800ms 检索会卡住整个 loop；但超时控制不用 `run_in_threadpool`，见下一行 |
| 会话工厂与连接池 | `app/db.py:8` `create_engine(settings.database_url, pool_pre_ping=True, future=True)`（未显式设池 → QueuePool 默认 size 5 / overflow 10 / timeout 30s）；`SessionLocal` 同文件；`get_db` 每请求新建并 `finally: close()`（`:20-24`） | 检索用**独立 engine + 小池**（§7.7），避免抢光默认池；`pool_timeout=1` 让池满快速失败 |
| 用量落库自带 commit | `llm/service.py:122-155`：`record_usage` 内部 `db.add` + `db.commit` + `refresh` | 拒答路径不调用它 → 不产生伪造的调用记录；verdict 与它解耦 |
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

注意：`evaluate()` 的 `db` 是**当前请求会话**，且必须在同一线程内顺序调用（回答已生成、流式末尾执行），不得放进 `run_in_threadpool`——这与检索走独立会话（§7.7）是两套规则，不能混用。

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

### 13.1 单元（新增 53 项，逐条编号）

- 分类正样本 `T-UNIT-CLS-01…08`：§2.3 正样本表 8 条，逐条断言 `label` 与 `hard_refuse`（含"总结我上传的报告""翻译我的附件""根据我的账单分析"必须为 `user_docs`）
- 分类负样本 `T-UNIT-CLS-09…18`：§2.3 负样本表 10 条，断言**不是** `user_docs` 且 `hard_refuse=False`（含"把这段话翻译成英文""帮我写一份周报模板"）
- 分类边界 `T-UNIT-CLS-19…21`：`cls_threshold` 以下必须 general、enforce 不升级 general、有文档时 C 类不 hard_refuse
- 过期 `T-UNIT-TIME-01…06`：四种优先级、UTC 比较、`valid_days`+`valid_until` 互斥报错、`published_at` 缺失→`date_unknown`、PATCH 后 `expires_at` 重算
- 契约 `T-UNIT-CON-01…05`：`[E#]` 解析、越界、重复标记、句子切分、无标记事实句降级
- 校验 `T-UNIT-VER-01…09`：quote 子串、相似度 0.85 边界、数字千分位/中文数字归一化、单位不符、日期不符、只能降级不能升级、模型自带 quote 被丢弃、verifier 抛错→整答 unverified、**claim_type 取值集合不含 `verified`（只允许 `literal_match`）**
- 来源 `T-UNIT-SRC-01…07`：`owner_key` 生成、同 owner 同 URL 唯一冲突、不同 owner 同 URL 允许、public 不可写、`trust_level` CHECK、**`source_status` 默认 `registered` 且 CHECK 限制三值**、**`identity_verified` 未经验证流程不得写入（服务层拒绝）**
- 检索包装 `T-UNIT-RET-01…05`：`RetrievalResult` 四种 status、纯数据返回（不含 ORM 实例）、预算裁剪后重新编号、同文件切片去重、异常一律转为 `status=error` 不抛

### 13.2 集成（新增 29 项，逐条编号）

| ID | 场景 | 关键断言 |
| --- | --- | --- |
| T-INT-01 | 上传→提问→有命中 | SSE 顺序 `meta→evidence→delta…→done`；`done.verdict=ok`；DB 有 evidence 且 `message_id` 等于落库助手消息 |
| T-INT-02 | 空检索 + A 类普通知识 | **stub POST 次数 = 1**（不短路）；`done.verdict=unverified`；claims 全为 `model_knowledge`；无 evidence 行 |
| T-INT-03 | 空检索 + C 类 + enforce | **stub POST 次数 = 0**；固定拒答文案；**无 model_usage 行**；`messages.truth_verdict=insufficient` |
| T-INT-04 | 空检索 + B 类实时 | POST=0；文案含"无法核实"；响应中不含任何数字型"当前值"；无伪造 URL |
| T-INT-05 | 检索超时后的 SSE 序列（超时机制与 T-INT-20 同一套，**不另设 `sleep(1.2s)` 口径**） | 复用 T-INT-20 的闸门式超时触发方式；本项只验协议层：HTTP 200；事件序 `meta(retrieval_status=timeout)` → `evidence(count=0, verdict=timeout)` → delta → usage → `warning` → `done(verdict=retrieval_timeout)`；助手消息已落库且 `commit` 成功 |
| T-INT-06 | 检索抛 DB 异常 | **HTTP 200（回归 v2 的 500 缺陷）**；`meta.retrieval_status=error`；`verdict=retrieval_failed`；回答照发；`pool.checkedout()==0` |
| T-INT-07 | 模型乱标引用（返回 `[E9]` 与自造 quote） | 标记被删、自造 quote 不落库；句降级 `unverified`；`rejected_claims>=1` |
| T-INT-08 | 数字错误（quote 是 12%，回答写 21%） | `verifier_note=number_mismatch`；保留原句；`rejected_claims=1`；文案"数字未核实" |
| T-INT-09 | 来源过期（`valid_until` 昨天） | `source.stale=true`；`verdict=sourced_unverified`；橙色标注字段存在 |
| T-INT-10 | 来源冲突（两切片数字互斥） | 必须出现矛盾提示；`verifier_note=contradiction`；不静默择一 |
| T-INT-11 | 断流（stub 发半截后关闭） | 沿用 partial 语义：`done.partial=true`、`warning` 存在、不重试、不切换；claims 标 `partial_stream` |
| T-INT-12 | 多租户越权：A 读 B 的 message evidence | 404（与不存在同响应）；A 的 sources 列表不含 B 的 private 行 |
| **T-INT-13** | **"总结我上传的报告"（有文档）** | 分类=`user_docs`；stub system prompt 含 `EVIDENCE_BEGIN`；claims 引用了本人文件；`verdict` ∈ {ok, sourced_unverified} |
| **T-INT-14** | **"翻译我的附件"（有文档）** | 分类=`user_docs`（**不是 creative**）；注入证据；回答带 `[E#]` 或明确说明"附件中未包含" |
| **T-INT-15** | **"根据我的账单分析这个月"（无文档，enforce）** | 分类=`user_docs`；POST=0；拒答文案含"没查到你指定的资料"；不产生虚假分析 |
| **T-INT-16** | **A 类 + 无文档 + 用户仍希望解释概念** | 不拒答（POST=1）；文案明确"未做实时核实"；`hard_refuse=False` |
| **T-INT-17** | **检索会话隔离** | monkeypatch `retrieval` 记录 `id(session)`；断言 `retrieval_session is not request_session`；检索后请求会话仍可 `commit` 助手消息，无 `PendingRollbackError` |
| **T-INT-18** | **池耗尽（与 abandon 严格区分）** | 先用 4 个占位连接把检索池（size=2 + overflow=2）占满，再触发检索：`verdict=retrieval_failed`、`error_kind=pool_timeout`、HTTP 200、耗时 ≤1.5s；**断言 `abandoned_total` 不变、`started_total` 不变**（任务根本没启动，不得计入放弃），`breaker` 计数也不变 |
| **T-INT-19** | **事务语句顺序 + 只读可执行** | SQLAlchemy `before_cursor_execute` 事件按序记录语句：第 1 条 `SET TRANSACTION READ ONLY`，第 2 条含 `set_config('statement_timeout'`，第 3 条含 `lock_timeout`，其后才是 `SELECT ... knowledge_chunks`；检索正常返回（`status=ok`、`hits>0`）；整段无 `must be called before any query` 异常；且**故意把顺序改反的负样本**必须抛该错误（证明测试真能测出顺序问题） |
| **T-INT-20** | **检索超时后主聊天流程继续（真触发外层放弃）** | 用闸门而不是固定 sleep：`gate = threading.Event()`，monkeypatch 内层 `search` 为 `gate.wait(3.0)`（>1.5s 外层，且**不是**直接返回 timeout 的 mock）。时序断言：①主请求 `elapsed_main < 2.0s`（证明 1.5s 放弃生效，而不是等 3s）；②主请求返回时 `inflight == 1`（后台任务仍在跑，证明 `abandon_on_cancel=True` 真的放弃了等待）；③HTTP 200 + `meta.retrieval_status=timeout` + `done.verdict=retrieval_timeout`；④助手消息已落库、`messages.truth_verdict=retrieval_timeout`、`answer_claims.note=retrieval_timeout`；⑤随后 `gate.set()`，轮询 ≤3s 直到 `inflight==0`，记录 `elapsed_worker >= 1.5s` 且 `elapsed_worker > elapsed_main`（**两个耗时分开断言**）；⑥禁止项：测试中不得 monkeypatch `retrieve_for_chat` 直接返回 `RetrievalResult(status="timeout")`，那样测不到放弃路径 |
| **T-INT-21** | **被放弃任务最终结束、连接归还（不用线程数）** | 触发一次超时（同 T-INT-20 闸门，worker 阻塞 3s）→ `gate.set()` 后轮询 ≤3s，逐条断言：①每次检索都有可追踪 `task_id`（日志与 registry 一致，`started_total` +1）；②`inflight == 0`（未完成任务计数归零，等价于"被放弃任务已结束"）；③`retrieval_engine.pool.checkedout() == 0`；④**连接可再复用**：紧接着发起一次正常检索必须 `status=ok`（证明确实还回了健康连接）；⑤新会话执行 `SHOW statement_timeout` 等于服务器默认值（事务级设置未泄漏到连接池的下一个使用者）；⑥`retrieval_orphan` 日志出现且 `abandoned=true`；⑦**不得**断言 `threading.active_count()` 回基线——anyio 保留空闲工作线程是正常行为，不是泄漏 |
| **T-INT-22** | **串行 4 次真放弃 + 熔断（不撞 pool_timeout）** | 先说明容量约束：检索池 size=2 + overflow=2 = **最多 4 条连接**，任何"一轮并发 ≥5"的写法都会让第 5 个请求先撞 `pool_timeout`（那是 T-INT-18 的场景，不是 abandon）。因此本测试严格**串行**：循环 4 次，每次 ①新建 `gate_i = threading.Event()`，monkeypatch 内层 `search` 为 `gate_i.wait(3.0)`；②发一次聊天请求，断言 `elapsed_main < 2.0s`、`inflight == 1`（仍在跑 ⇒ 真触发外层放弃）、`abandoned_total == i+1`；③`gate_i.set()`，轮询 ≤3s 至 `inflight == 0` 且 `checkedout() == 0`；④再进下一次。4 次后断言：`started_total = finished_total = 4`、`abandoned_total = 4`、`pool_timeout_total == 0`（**证明这 4 次都不是池超时**）、`checkedout()==0`。随后验证熔断两态：⑤阈值设为"5 分钟 >3 次"→ 第 5 次请求返回 `status=error, error_kind=breaker_open`，且 `started_total` **仍为 4**（未创建任务）、`abandoned_total` 仍为 4；⑥阈值关闭 → 第 5 次正常发起（`started_total=5`），放行后 `status=ok`。⑦最后再做一次正常检索，断言 `status=ok`，证明熔断解除后池与任务均健康 |
| T-SEC-01 | 跨用户同 URL 登记 | 两行独立、不冲突；A 的 evidence 不指向 B 的 source |
| T-SEC-02 | public 来源 PATCH/DELETE | 403；DB 未变 |
| T-SEC-03 | 证据块注入（文档内含 `<<<EVIDENCE_END>>>`） | 转义生效；system prompt 不出现第二个结束标记 |
| **T-SEC-04** | **来源登记展示** | `source_status` 默认 `registered`；API 与前端文案不含"已认证/官方认证/可信来源"字样（字符串断言） |
| T-MIG-01 | `upgrade head` | 3 表 + 7 列（`knowledge_files` 6 + `messages.truth_verdict`）存在；索引/约束存在 |
| T-MIG-02 | `downgrade base` → `upgrade head` | 无残留、无报错（fixture 本身跑这条） |
| T-MIG-03 | 旧数据兼容 | 升级前已存在的 `knowledge_files` 行读取正常，`source` 兜底为 `doc/3/date_unknown`；旧 messages 的 `truth_verdict` 为 NULL 不报错 |

### 13.3 17 域验收模板（T4 起逐域执行，本轮不执行）

每域固定 3 条：有来源→带引用且 `literal_match`；无来源→按 §1.1 分层行为；数字型域→答案数字必须能在 quote 中找到，否则 `downgraded`。

## 14. 实施时的文件改动清单（当前均未改动）

新增：`backend/app/truthfulness/{__init__,policy,sources,retrieval,contract,verifier,store}.py`；`backend/migrations/versions/a1c9e7f20b31_phase9_truthfulness_t1.py`；`backend/tests/test_phase9_truthfulness_unit.py`；`backend/tests/test_phase9_truthfulness_chat.py`；`backend/tests/test_phase9_truthfulness_migration.py`；`frontend/components/SourcesPanel.tsx`
修改：`app/models.py`（3 表 + `knowledge_files` 6 列 + `messages.truth_verdict`）、`app/db.py`（新增检索专用 engine/session 工厂，不动原 `engine`）、`app/routers/chat.py`、`app/routers/knowledge.py`、`app/config.py`、`tests/conftest.py`、`frontend/lib/api.ts`、`frontend/app/page.tsx`、`README.md`

## 15. 风险与待解决项

风险（按严重度）：

1. **分类误判仍有残余**：规则 + 阈值只能降低误拒率，不能消除；靠 §2.2 弃权策略把"误拒"压到只剩 C/D 两类，但 D 类领域词表需要人工维护。
2. **`literal_match` 仍可能被读成"已证实"**：命名已收窄，但前端文案必须逐字使用 §3.2 的「引文与原文一致（未判断语义是否支持）」，改文案等于改语义，需产品确认。
3. **免费模型标记合规率**：漏标会导致"无依据句"只能整体降级为 `unverified`，用户观感是"每条都未核实"，需要前端分层展示而非一律红标。
4. **`search()` 全量扫描**：文档多时 P95 会逼近 800ms 超时。正常路径由 PG `statement_timeout` 取消查询、线程随即退出；异常路径（PG 侧不响应）由外层 1.5s 放弃等待，线程被放弃后**仍会短暂存活**直到查询结束，期间占用 1 条检索连接（§7.7b #2/#6）。T2 后需评估 pgvector 或倒排。
5. **公共来源无审核流程**：字段已预留但无写入端点；一旦开放必须有审核与下架机制，否则会把"错误来源"变成"系统背书"。
6. **`messages.truth_verdict` 新列**：读消息的既有接口若显式列字段需同步；纯新增可空列风险低，实施时回归一次历史会话读取。
7. **新增首包延迟**：检索发生在流开始前，最坏 +800ms（且 `meta` 必须等检索完成才能带 `retrieval_status`）；这是 §7.6 与 §8 的取舍，若要"先 meta 后检索"必须改协议，本轮不做。
8. **部分文本 + 证据**：断流时 answer 与 evidence 可能不完整，`partial_stream` 只是标记，不保证一致性。
9. **双池并发预算**：检索独立池 size 2 + 主池未改；并发聊天 >2 时检索会排队并可能 `pool_timeout`，表现为"检索一直失败但回答正常"。需监控 `pool_timeout_total` / `abandoned_total` / `breaker_open_total` 三个计数，必要时提高检索池而不是动主池。
10. **线程名额共享**：被放弃的检索线程仍占用 anyio 默认线程 limiter（40）；持续放弃会挤占同进程其它 `run_in_threadpool` 调用（如 `knowledge.py:180` 的索引任务）。缓解=熔断阈值 + 监控；根治需要独立 limiter 或异步驱动（不在 T1/T2）。
11. **`source_status` 的上限**：T1/T2 永远只会出现 `registered`，意味着 UI 上所有来源都是"未核验"。这是**诚实的现状**，但可能被用户理解为"功能没做完"；需要在文档与界面里说明这是能力边界，不是缺陷掩盖。

待产品/审查拍板（3 项，其余已按本文决定并可被否决）：

1. `literal_match` / `sourced` 的用户可见措辞（§3.2 表格为建议值）。
2. 默认 strict 档位是否为 `warn`（本文取 `warn`；`enforce` 会让空库新用户体验更硬）。
3. 公共来源是否在 T2 之后立刻开放写入端点（本文建议延后到有审核流程时）。

## 16. 本稿不包含

- 不改任何业务代码、测试、配置、`.env`、前端；不建库、不跑迁移、不跑 pytest（本轮）
- 不合并、不部署、不重启、不发起真实模型请求或付费调用
- 不含 17 域实现、语音/视频接入、外部实时检索实现（含 `reachable`/`identity_verified` 的产出能力）、语义蕴含校验（T3+）
