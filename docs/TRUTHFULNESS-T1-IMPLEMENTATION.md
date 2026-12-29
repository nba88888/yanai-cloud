# 真实性机制 T1 实施对照（对应设计稿 v6）

对照文件：`docs/TRUTHFULNESS-T1-T2-DESIGN.md`（v6，提交 `aecab60`）。
本文件只记录「设计条目 → 是否落地 → 代码/测试证据」，不做能力夸大。

## 1. 数据层（v6 §4）

| 设计条目 | 状态 | 证据 |
| --- | --- | --- |
| `sources` 表（owner_key/visibility/.../source_status/expires_at） | 已实现 | `backend/app/models.py::Source`、迁移 `a1c9e7f20b31` |
| `sources` 5 条 CHECK + partial unique `(owner_key,url_sha256)` | 已实现 | 迁移内 `ck_sources_*`、`ux_sources_owner_url`；测试 `test_mig_01_check_constraints_exist` |
| `evidence` 表（`UNIQUE(message_id, marker)`） | 已实现 | `models.py::Evidence`；迁移建索引 `ux_evidence_message_marker` |
| `answer_claims` 表 | 已实现 | `models.py::AnswerClaim`；索引 `ix_answer_claims_message` |
| `knowledge_files` 六列（全 NULL 兼容旧数据） | 已实现 | `models.py::KnowledgeFile`；`test_mig_03_legacy_rows_readable` |
| `messages.truth_verdict varchar(20)` 可空、无回填 | 已实现 | `models.py::Message`；`test_mig_03_legacy_rows_readable` |
| verdict 不落 `model_usage` | 已实现 | 未改 `ModelUsage`；`status` 仍三值 |
| 不做数据回填（不制造伪来源） | 已实现 | 迁移无 UPDATE/INSERT；`sources` 空表启动 |

## 2. 迁移（v6 §6）

| 条目 | 状态 | 证据 |
| --- | --- | --- |
| revision `a1c9e7f20b31`，`down_revision=f8a3d1c2b5e7` | 已实现 | `backend/migrations/versions/a1c9e7f20b31_phase9_truthfulness_t1.py` |
| upgrade 顺序：sources → evidence → answer_claims → knowledge_files×6 → messages | 已实现 | 同上 |
| downgrade 逆序、可双向执行 | 已实现 | 同上；`tests/conftest.py` 会话级 `downgrade base → upgrade head` 每次真实执行 |
| `conftest.ALL_TABLES` 追加三表 | 已实现 | `backend/tests/conftest.py:23` |

## 3. 七模块骨架（v6 §14）

| 模块 | 状态 | 说明 |
| --- | --- | --- |
| `truthfulness/policy.py` | 已实现 | 七类 claim_type（无 `verified`）、7 个 verdict、3 态 source_status 与固定文案、`TRUST_LEVEL_MEANING` |
| `truthfulness/sources.py` | 已实现 | `owner_key_for` / `normalize_url` / `url_sha256` / `resolve_expiry`（唯一过期入口）/ 写库校验 / `ensure_file_owned` |
| `truthfulness/contract.py` | 已实现 | `[E#]` 抽取、去标记、切句、降级链（只降不升） |
| `truthfulness/verifier.py` | 已实现（v0 机械校验） | 子串/相似度、数字与日期集合包含、单位归一化、多源冲突、过期、异常降级；**不做语义蕴含** |
| `truthfulness/retrieval.py` | 骨架 | 纯数据 `RetrievalResult/RetrievalHit`、去重、预算裁剪、重编号；**未接 DB、未接聊天**（T2） |
| `truthfulness/store.py` | 已实现 | 证据/断言写入原语 + `load_message_truth`（仅本人） |
| `truthfulness/__init__.py` | 已实现 | 统一导出 |

## 4. 接口面（v6 §12）

| 接口 | 状态 | 证据 |
| --- | --- | --- |
| `GET /api/v1/sources`（本人 + public 只读） | 已实现 | `app/routers/sources.py`；`test_sources_create_defaults_registered` |
| `POST /api/v1/sources`（只写本人，`source_status` 只接受 registered） | 已实现 | 同上；`test_sources_reject_fake_verified_status` |
| `PATCH /api/v1/sources/{id}`（仅本人；public 403；有效期重算 expires_at） | 已实现 | `test_patch_recomputes_expires_at`、`test_sec_02_public_row_not_writable_by_user` |
| `DELETE /api/v1/sources/{id}`（软删 `status='blocked'`） | 已实现 | `test_delete_is_soft` |
| `GET /api/v1/evidence/messages/{id}`（仅本人，他人/不存在统一 404） | 已实现 | `test_int_12_evidence_cross_tenant_404`、`test_evidence_payload_shape` |
| `GET /api/v1/knowledge/search` 增 `source{}` / `date_unknown`，旧字段保留 | 已实现 | `app/routers/knowledge.py`；`test_knowledge_search_exposes_source_fields` |
| `/chat/stream` 增 evidence 事件与字段 | **未实现（T2）** | 聊天主链路未改动 |

## 5. 安全边界（本轮新增）

| 条目 | 状态 | 证据 |
| --- | --- | --- |
| 来源登记/修改必须校验 `file_id` 属于当前用户 | 已实现 | `sources.py::ensure_file_owned`；`create_source`、`update_source`（含 PATCH `file_id`） |
| 跨用户 file_id 与不存在 file_id 返回同一错误（不泄露存在性） | 已实现 | `test_sources_reject_cross_user_file_id` |
| PATCH 越权后库内 `file_id` 不被改动 | 已实现 | 同上（`db_session.get(...).file_id is None`） |
| public 行任何用户不可写 | 已实现 | `test_sec_02_public_row_not_writable_by_user` |
| 文案不含「已认证/官方认证/可信来源/已验证」 | 已实现 | `test_sec_04_labels_have_no_authentication_claim`、`test_knowledge_search_exposes_source_fields` |

## 6. 测试覆盖对照（v6 §13）

单元（v6 共 53 项）：

| 组 | 设计编号 | 已实现 | 说明 |
| --- | --- | --- | --- |
| 过期 | T-UNIT-TIME-01..06 | 6/6 | `tests/test_phase9_truthfulness_unit.py` |
| 契约 | T-UNIT-CON-01..05 | 5/5 | 同上 |
| 校验 | T-UNIT-VER-01..09 | 9/9 | 同上 |
| 来源 | T-UNIT-SRC-01..07 | 7/7 | 同上（含跨用户 file 归属在 api 层） |
| 检索包装 | T-UNIT-RET-01..05 | 5/5 | 同上（只测纯数据与原语） |
| 分类 | T-UNIT-CLS-01..21 | 0/21 | **未实现**：分类门是聊天链路决策，属 T2；policy 目前只有常量，没有分类器 |

集成（v6 共 29 项）：

| 组 | 已实现 | 说明 |
| --- | --- | --- |
| T-SEC-01..04 | 4/4 | `tests/test_phase9_truthfulness_api.py` |
| T-MIG-01..03 | 3/3 | `tests/test_phase9_truthfulness_migration.py` |
| T-INT-01..11、13..22 | 0/20 | **未实现**：全部依赖聊天主链路 / 检索接入（T2） |
| T-INT-12 | T1 部分 1/1 | 越权读 evidence 404 已测；来源列表隔离在 `test_sec_01` |

## 7. 前端

| 条目 | 状态 | 证据 |
| --- | --- | --- |
| `frontend/components/SourcesPanel.tsx` | 已实现（登记/停用/状态标签，无"认证"字样） | 组件文件 |
| `frontend/lib/api.ts` 来源与证据类型/方法 | 已实现 | `SourceItem`/`SourcesList`/`MessageEvidence` + `api.listSources/createSource/patchSource/deleteSource/getMessageEvidence` |
| `frontend/app/page.tsx` 挂载"来源登记"视图 | 已实现 | NAV + `view === "sources"` |
| 验证方式 | 真实执行 | `npx tsc --noEmit` 通过；`npx next build` 通过（日志见提交说明） |

## 8. 明确未做（不得当成已完成）

1. 聊天主链路检索、evidence SSE 事件、`evaluate()` 接线（T2）。
2. 分类门与 21 项 CLS 单元测试（T2）。
3. 检索专用 engine/池、`move_on_after` + `abandon_on_cancel`、熔断与 `RetrievalTaskRegistry`（T2）。
4. `source_status=reachable/identity_verified`：无抓取与人工核验流程，服务层直接拒绝写入。
5. 17 域、语音/视频主助手、外部实时来源（T4 及以后）。
