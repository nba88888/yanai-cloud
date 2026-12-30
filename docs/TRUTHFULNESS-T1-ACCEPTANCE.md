# 盐AI 真实性机制 T1 最终验收（只读复核）

复核人：豆包（MainAgent）
复核时间：2026-12-30 08:00—08:20（UTC+8）
复核性质：只读。本轮未修改任何业务代码、未写迁移、未合并、未部署、未重启线上服务、未发起任何真实模型请求（含付费与免费）。

## 0. 复核基线

仓库：github.com/nba88888/yanai-cloud
分支：work/truthfulness-t1-impl
被测 SHA：71e5dbec8c61a1e2c1728a0be48ec7ca62fc5c46（工作区干净，仅未跟踪的 node_modules/.next 由 gitignore 覆盖）
设计稿：work/truthfulness-t1t2 的 docs/TRUTHFULNESS-T1-T2-DESIGN.md，SHA aecab60，811 行（v6）
CI 证据：run 52643166225（被测 SHA = 71e5dbe）backend + frontend 两个 job 全步骤 success；run 52642763105（391ad59）同。
本轮实测环境：PostgreSQL 14.25（127.0.0.1:5432，库 yanai_test）、Python 3.12.11（共享 venv）、Node 与 Next 14.2.21、Chromium（无头，/usr/local/bin/chromium）。

本轮真实动作（都在本机、可复现）：
- 起 uvicorn 127.0.0.1:8011（DATABASE_URL 指向 yanai_test），`GET /api/v1` 返回 200。
- `API_PROXY_TARGET=http://127.0.0.1:8011 npx next build` 返回 rc=0，`next start -p 3011` 首页 200。
- 两个真实 HTTP 全流程脚本（注册两个账号 → 上传文件 → 登记/改/删来源 → 查证据 → 检索）写入 evidence/t1-acceptance/。

---

## 1. 设计稿 v6 逐项只读对照

说明：T1 的交付边界是「数据层 + 接口 + 校验原语」，聊天主链路接入属 T2（设计稿 §11.1）。以下对照只判定 T1 范围内条目；T2 条目单列为"未实现（非 T1 缺陷）"。

### 1.1 断言分级（§3.2 七类 + 降级链）

条目：claim_type 七类取值、禁止 verified、降级链只能向下
结论：符合
证据：`backend/app/truthfulness/policy.py:6-23` CLAIM_TYPES 为 {literal_match, sourced, model_knowledge, inference, forecast, unverified, unanswerable}，无 verified；DOWNGRADE_CHAIN :25-28 仅 literal_match→sourced→unverified；`contract.py:34` downgrade() 只按链走一步，`contract.py:42` assert_known_claim_type() 对未登记取值抛错。
补充事实：`literal_match` 的产出约束由 verifier 实现（`verifier.py:118` _quote_is_real + `verifier.py:141` verify_answer），T1 未接聊天链路，故七类中只有 verifier 单测覆盖，未在真实回答里产出。

### 1.2 sources 表（§4.1 按所有者唯一）

条目：owner_key 为 `u:<id>` / `public`，唯一约束是 (owner_key, url_sha256) 的 partial unique，不再全局唯一 URL
结论：符合
证据：`backend/app/models.py:394` class Source；:400 `ux_sources_owner_url` 唯一约束；`sources.py:58` owner_key_for；:67 normalize_url + url_sha256；:334 visible_owner_keys（本人 + public）。
真实行为：同一 URL 由 A 再登记 → 400「该链接已登记过（同一账号同一链接只允许一条）」；同一 URL 由 B 登记 → 201（跨账号不冲突），与设计一致。

### 1.3 evidence / answer_claims 两表（§4.2、§4.3）

条目：证据快照表、逐句断言表
结论：符合（表结构与索引）
证据：`models.py:452` class Evidence（FK source_id → sources.id、FK message_id → messages.id、message_id 索引）；`models.py:479` class AnswerClaim（claim_type/sentence/evidence_markers JSONB，text 列用 sa_text 别名避免与 sqlalchemy.text 撞名）。
真实行为：`GET /api/v1/evidence/messages/1`（本人消息）返回 200，结构 `{message_id, truth_verdict, claims[], evidence[], verdict, disclosure{...}}`，claims/evidence 为空数组（该消息是我用 psql 直插、无 claim 行），说明读路径不造数据、空即空。

### 1.4 knowledge_files 六列（§4.4 全 NULL 兼容）

条目：新增 source_kind 等 6 列且可空
结论：符合
证据：`models.py:272` source_kind（另五列同段）；迁移 a1c9e7f20b31 为 add_column nullable=True，旧行不受影响。
补充：迁移未给旧行回填任何默认值，符合"全 NULL 兼容"。

### 1.5 messages.truth_verdict（§4.5）

条目：verdict 落 messages，长度足够容纳七值
结论：符合
证据：`models.py:74` truth_verdict String(20) nullable；`policy.py:30-41` VERDICTS 七值最长 20 字符（no_retrieval_channel）。

### 1.6 source_status 三态（§4.6 登记≠真实）

条目：T1 只可能出现 registered；服务层拒绝写入 reachable/identity_verified；文案固定「用户登记，未核验」，不得出现"已认证"
结论：符合
证据：`sources.py:173` _reject_unverifiable_status；`policy.py` SOURCE_STATUS_LABELS 三档文案；`routers/sources.py:54` 序列化时 label 兜底取 registered；`routers/knowledge.py:231` 检索命中固定 source_status_label = registered。
真实行为：POST source_status=reachable → 403「当前版本没有任何来源核验动作，禁止写入 reachable/identity_verified」；PATCH source_status=identity_verified → 同一个 403。
前端：`SourcesPanel.tsx:158` 直接渲染 source_status_label，面板与后端文案同源；文件内无"认证/官方认证"字样（grep 全文件无匹配）。

### 1.7 过期计算单一入口（§5.1、§5.2、§5.3）

条目：resolve_expiry 唯一定义，优先级 valid_until → published_at+valid_days → fetched_at+valid_days → 永不过期但 date_unknown；naive 时间视为非法；stale 用 UTC 比较
结论：符合
证据：`sources.py:108` resolve_expiry（:99 _require_utc 拒绝 naive；:128-131 valid_days 与 valid_until 互斥）；:329 is_stale；Expiry 带 basis 字段但仅内部使用，未暴露到 API。
真实行为：PATCH published_at 不带时区 → 400「published_at 必须是带时区的时间（UTC）」（不静默按本地时区）；带 +08:00 且 valid_days=180 → 200，expires_at=2027-05-19T00:00:00+08:00（= published_at 2026-11-20 + 180 天），换算关系正确。
偏差（记录，不改）：`_serialize`（routers/sources.py:35-60）不返回 basis 字段，故 API 无法直接看出"过期是按哪条规则算的"；设计稿 §5.1 只要求内部 Expiry 带 basis，未要求接口暴露，故不判为缺陷，仅列为可观测性待改进。

### 1.8 跨用户 file_id 归属（上一轮修复项，本轮重点复核）

条目：来源登记与修改都必须校验 file_id 属于当前用户，跨用户与不存在同文案
结论：符合，且真实调用验证通过
证据：`sources.py:184` ensure_file_owned（SELECT KnowledgeFile.user_id 后比对；不存在与不属于返回同一句"file_id 不存在或不属于当前账号"）；:238 create_source、:265 update_source 均调用；:207 起 patch 也接受 file_id（schemas.py:206）。
真实行为：
- A 用自己 file_id 登记 → 201，file_id 正确落库；
- B 用 A 的 file_id → 400「file_id 不存在或不属于当前账号」；
- A 用不存在的 99999999 → 400，同一句文案（不泄露存在性）；
- A PATCH file_id=0 → 400「file_id 非法」。

### 1.9 接口面（§12）

条目：GET /evidence/messages/{id} 仅本人、他人/不存在统一 404；GET /sources 本人+public；POST 只写本人；PATCH 仅本人（public 行 403）；DELETE 软删 blocked；knowledge/search 增 source{} 与 date_unknown 且旧五字段保留
结论：符合
证据：`routers/sources.py:63/79/108/120/129` 五个端点；`store` 侧消息归属见 `backend/app/truthfulness/store.py`（load_message_truth 按 conversation.user_id 过滤）。
真实行为：
- B 读 A 的消息证据 → 404「消息不存在」（不是 403，符合"统一 404"）；
- B PATCH/DELETE A 的来源 → 403「来源不存在或无权修改」；
- 匿名 GET /sources → 401；匿名 POST /sources → 403（CSRF 中间件先于鉴权拦截，见 §3 问题 3）；
- DELETE 两次都 200（幂等），第二次 status=blocked；
- 检索 hits 键为 [chunk_idx, date_unknown, file_id, filename, score, snippet, source]，旧五字段全在，新增 source/date_unknown。

### 1.10 迁移与回滚（§6）

条目：单一 head a1c9e7f20b31，可 downgrade base 再 upgrade head
结论：符合（由 CI 实跑证明，本轮只读未重复执行）
证据：`backend/migrations/versions/a1c9e7f20b31_phase9_truthfulness_t1.py`，down_revision=f8a3d1c2b5e7；CI run 52643166225 的步骤 9 真实执行 `alembic downgrade base` + `alembic upgrade head` + `alembic current`，输出 a1c9e7f20b31 (head)，pytest 迁移测试 4 passed。
说明：本轮为了"只读"，没有再次对 yanai_test 做降级/升级（会改库状态），此项证据全部来自已归档 CI 原始日志 evidence/ci-52642763105/ 的第 9 步。

### 1.11 T2 范围条目（§7.x 检索池/超时/熔断/abandoned，§8 SSE 事件，§9 strict 矩阵，§13 T-INT-*、T-UNIT-CLS-*）

结论：未实现（属 T2，不计 T1 缺陷）
证据：仓库内无检索专用 engine、无 `abandon_on_cancel`、无 breaker 计数、`/chat/stream` 未加 evidence 事件；`docs/TRUTHFULNESS-T1-IMPLEMENTATION.md` 已如实标注 T-INT-01..11、13..22 与 CLS-01..21 未实现。

---

## 2. 来源登记面板的真实页面操作证据

结论：未验证（浏览器级操作没有拿到有效证据，按用户要求明确标注，不用静态代码冒充）

已做过的真实尝试（两次，均留痕）：
1. 起真实前端 `next build`(rc=0) + `next start -p 3011`（首页 200），后端 uvicorn :8011 走 API 代理；启动 Chromium 无头并连 CDP。
   第一次：CDP 握手被 Chromium 拒绝（403，"Rejected an incoming WebSocket connection from the http://127.0.0.1:9333 origin"）——这是调试端口 origin 校验，不是产品缺陷。
   第二次：加 `--remote-allow-origins=*` 后连上，但在 `Page.navigate`/`Page.captureScreenshot` 阶段 20 s 内无响应，脚本超时退出；未取得任何截图或 DOM 断言。
2. 因此页面级"点击登记/提交/错误提示"这一层没有可信证据，标记未验证。

替代证据（真实、但不是页面操作）：
- 真实后端 HTTP 全流程：evidence/t1-acceptance/api-transcript.txt、api-transcript-2.txt（状态码与响应原文）。
- 前端与后端契约的静态一致性：`SourcesPanel.tsx:35-90` 调用 `api.listSources/createSource/patchSource/deleteSource`，`lib/api.ts` 中四方法路径分别是 GET/POST /api/v1/sources、PATCH/DELETE /api/v1/sources/{id}，与后端 routers/sources.py 的五个端点逐一对得上；字段读取（source_status_label/stale/date_unknown/owned/status/trust_level_meaning）都在 `_serialize` 的返回键里。
- CI 里 `npx tsc --noEmit` 与 `next build` 均 success（证明能编译，不证明能点）。

---

## 3. 权限隔离、数据安全、迁移回滚复核

权限隔离（全部为真实调用结果，非文档引用）：
- 跨用户 file_id：B 用 A 的文件登记来源 → 400；不存在 id → 同一文案 400（不可探测存在性）。
- 跨用户读他人消息证据：404「消息不存在」，不泄露"存在但无权"。
- 跨用户改/删他人来源：403「来源不存在或无权修改」。
- 未登录：GET /sources 401；POST /sources 403（CSRF 先拦）。
- 越权状态写入：reachable / identity_verified 一律 403，堵住"登记=核验"的口子。
- 软删除：DELETE 只置 status=blocked，行保留，二次 DELETE 幂等 200。

数据安全：
- 来源 URL 只接受 http/https（ftp → 400）；URL 规范化后取 sha256 做唯一键，避免同链接多写法绕过。
- 时间一律要求带时区，naive 直接 400，不做本地时区猜测（防止过期判定被时区污染）。
- 前端文案固定「用户登记，未核验」，列表里没有"已认证/权威"字样；trust_level 附带「用户自评优先级，不是权威认证」说明（`_serialize:52`、`SourcesPanel.tsx:167`）。

迁移回滚：
- head 唯一、可 downgrade base 再 upgrade head（CI 实跑，4 passed）。
- 迁移全部 add_column nullable，未改既有列类型，旧数据无感。

---

## 4. 剩余问题清单

P1-1 页面级操作未验证。无头 Chromium 的 CDP 两次尝试均未产出截图/DOM 断言，登记面板的"点击—提交—错误提示—停用"闭环没有真实页面证据。建议下轮用带图形界面的浏览器或安装 playwright 后补做。
P1-2 软删除行仍出现在来源列表且无"已停用"标识。真实调用：DELETE 后 GET /sources 仍返回该行，source_status 仍是 registered，只多一个 status=blocked；`SourcesPanel.tsx:169` 只在 `status === "active"` 时渲染"停用"按钮，blocked 行会以正常样式展示、只是按钮消失。设计稿未规定列表是否过滤 blocked，属未定义行为，需拍板（过滤 / 显示灰化+"已停用"）。
P2-1 匿名写接口返回 403 而非 401。`POST /api/v1/sources` 未登录时被 CSRF 中间件先拦（403 "CSRF token missing"），鉴权没轮到。若对外文档写"未登录 401"，与实测不符；建议文档按实际写，或让 CSRF 放行未认证请求由鉴权返回 401。
P2-2 检索命中无登记来源时 `date_unknown` 为 null 而不是 false。真实返回：`{"source": null, "date_unknown": null}`。前端若用 `if (hit.date_unknown)` 判断没问题，但类型定义若是 boolean 则不严谨，需在 lib/api.ts 里声明为 boolean|null 或后端统一成 false。
P2-3 `GET /api/v1/sources/{id}` 不存在（405）。前端当前不需要单条查询（只用列表），设计稿 §12 也没要求，故不算缺陷，但后续若做详情页会缺端点。
P2-4 过期规则 basis 未对外暴露（见 1.7），排障时看不出过期是 valid_until 还是 published_at+days 算的。
P2-5 T1 未实现清单（T2 范围，需在 T2 开工时逐条补）：CLS-01..21、T-INT-01..11 与 13..22、检索专用 engine 与事务顺序、两层超时与 abandon_on_cancel、熔断 breaker_open、pool_timeout/abandoned_total/inflight 计数、/chat/stream 的 evidence 事件、evaluate() 接线、17 域与语音视频复用。
P3-1 设计稿 §15 三个待拍板项仍未定：literal_match/sourced 的用户可见措辞、默认 strict 是否 warn、公共来源写入端点是否延后。
P3-2 跨任务遗留（与本分支无关，勿在 T1 分支修）：phase9 client.py 的"EOF 截断当成功"缺陷（修复只在 work/phase8-review 的 8643c0b）；两分支白名单口径不一致（phase8 三个 :free vs phase9 free_tier 8 厂商 17 模型）。

---

## 5. 未验证项清单

未验证-1 来源登记面板的真实页面操作（点击、表单提交、toast、停用按钮、过期与"发布日期未知"标记的实际渲染）——浏览器取证失败，见 §2。
未验证-2 公共来源（owner_key=public）行的只读展示与 PATCH 403 的端到端行为——本轮未向库中插入 public 行，只有单测覆盖；真实 HTTP 未打。
未验证-3 已登记来源与 knowledge/search 的联合展示（hit.source 非空时的完整对象与 source_status_label）——本轮上传的文件未绑定来源，故 hits 里 source 为 null；联合路径只有单测覆盖。
未验证-4 迁移回滚在本轮环境重跑——为保持只读未再对 yanai_test 执行 downgrade/upgrade，证据来自 CI 原始日志。
未验证-5 T2 全部条目（检索池、超时、熔断、SSE 事件、strict 矩阵）——未实现，无代码可验。
未验证-6 浏览器在真实用户设备（iOS Safari / 手机端）上的表现——本轮只在本机无头 Chromium 尝试，未覆盖移动端。

---

## 6. 证据索引

evidence/t1-acceptance/api-transcript.txt：第一轮真实 HTTP 调用（含我第一版请求体字段写错导致的 400/422，保留原样，作为"错误响应也是真实响应"的留痕）。
evidence/t1-acceptance/api-transcript-2.txt：第二轮修正请求体后的真实调用，权限、状态机、过期、证据读取的主证据。
evidence/ci-52642763105/：CI 原始日志（含第 7/8/9/10 步 pytest 与 alembic 全量输出）。
docs/TRUTHFULNESS-T1-TEST-REPORT.md、docs/TRUTHFULNESS-T1-CI-REPORT.md：此前本地与 CI 的测试记录（本轮只引用其对应的 CI run，不以其代替本轮实测）。

## 7. 验收结论

T1 代码与设计稿 v6 的 T1 范围一致：数据模型、接口面、归属校验、状态只读性、过期单一入口、迁移可回滚，均能在代码行号与真实 HTTP 调用上对上。上一轮的两个安全问题（跨用户 file_id）已修复并有真实越权调用证据。

不通过项只有一项且是证据缺口：页面级操作未验证（P1-1）。据此建议：T1 可判"代码符合、证据不完整"，补齐页面证据并拍板 P1-2 的 blocked 行展示口径后即可验收；在此之前不开 T2。
