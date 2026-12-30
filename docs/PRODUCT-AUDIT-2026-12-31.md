# 盐AI 全仓库审计（2026-12-31）

本文件只记录**从仓库本身读出来的事实**：分支、代码量、测试、迁移、CI。所有结论都可用文中命令复现。

## 1. 分支拓扑（事实）

10 个分支不是并行分叉，而是从 `main`（810dd40 初始提交）逐阶段叠加的一条链：

```
main 810dd40
└─ 6930a8d 第二阶段 PostgreSQL 接入
   └─ 96a7a03 第三阶段 会话/设备
      └─ 3aa2259 第四阶段 模型适配层
         └─ 3a9d4d5 第五阶段 长期记忆
            └─ ef5ba00 第六阶段 知识库
               └─ bd66354 第七阶段 专业工作台
                  ├─ d137d68 deploy 单容器镜像
                  │  └─ 28f8d6d → c2e0ce0 → a5940cd → b4eb972 → 9cb3bab（phase8 设备中心）
                  │     └─ bb6290e → f169a1f → 450c135 → be89da3（phase9 免费模型）
                  │        ├─ 5894dd1 → c55465f → fb02004 → 3a1154c（phase10 刷新恢复）
                  │        └─ d3694c1 → 81312a1（bcrypt 72 字节）
                  └─ 20c557d phase7 审查修复（未进入前面任何分支）
```

用标记提交实测的覆盖情况：

| 分支 | 含 phase7 主体 | 含 deploy | 含 device 中心 | 含 phase9 | 含 phase10 | 含 bcrypt |
|---|---|---|---|---|---|---|
| phase7/pro-workspace | 是（含审查修复） | 否 | 否 | 否 | 否 | 否 |
| phase8/device-center | 是 | 是 | 是 | 否 | 否 | 否 |
| phase9/free-models | 是 | 是 | 是 | 是 | 否 | 否 |
| fix/session-restore-phase10 | 是 | 是 | 是 | 是 | 是 | 否 |
| fix/bcrypt-72byte-limit | 是 | 是 | 是 | 是 | 否 | 是 |

结论：**没有任何单分支包含全部成果**。最全的是 `fix/session-restore-phase10`（含 phase9 + phase10），
外加 `phase8` 的命令白名单收紧、`fix/bcrypt-72byte-limit` 的密码修复、`phase7` 的审查修复三块增量。

## 2. 统一基线

新建分支 `product/unified`，以 `3a1154c`（fix/session-restore-phase10）为基，依次合并：

| 合并来源 | 内容 | 冲突 |
|---|---|---|
| phase8/device-center | 设备任务中心 + 命令白名单收紧 + 12 项并发测试 + 55 项命令负面测试 | 无 |
| fix/bcrypt-72byte-limit | 72 字节密码上限与测试 | 无 |
| phase7/pro-workspace | 专业工作台审查修复（主题/壁纸/账号态隔离） | 6 个文件手工合并 |

手工合并的 6 个文件：`.gitignore`（两侧条目并集）、`frontend/package.json`（playwright 固定 1.49.1）、
`frontend/package-lock.json`（以固定版本重建）、`frontend/playwright.config.ts`（保留 desktop/tablet/mobile 三项目）、
`frontend/e2e/helpers.ts`（以设备中心版本为基，追加 phase7 的两个界面检查工具）、`frontend/app/page.tsx`（两侧 ref 与账号清理逻辑都保留）。

## 3. 迁移

`alembic heads` → 单一 head `a7c4e1b9d2f6`，无多头。迁移文件 8 个，覆盖 users/conversations/messages、devices、model_usage、memories、knowledge、preferences、device hardening。

## 4. 测试与 CI 现状（合并后实测）

| 项 | 结果 |
|---|---|
| 后端 pytest（真实 PostgreSQL 14，含 Alembic 降级到底再升级） | 220 passed |
| 前端 tsc --noEmit | 通过 |
| 前端 npm run build | 通过 |
| Playwright 桌面 | 9 passed |
| Playwright 平板 + 手机 | 4 passed |
| 真 HTTP 验收 `tools/api-tests/phase8.sh` | 57 项全过（phase8 分支上实测） |
| 真点击脚本 `tools/e2e-phase8.mjs` | 30 项全过（phase8 分支上实测） |

合并时暴露并修掉的**真实断言失配**（不是产品缺陷，但旧断言会让 CI 长期红）：

1. `tests/test_phase7_workspace.py` 假设"没有 Key 时 configured_count 必须为 0"，而 phase9 引入了
   `requires_key=False` 的免密钥通道（Pollinations），该通道无 Key 时本来就可用 → 改为
   "需要 Key 的模型全部未连接、免密钥通道已连接"，并把"配了 GROQ Key 只点亮 groq 模型"改成集合差断言。
2. `frontend/e2e/workspace.spec.ts` 硬编码"模型中心 8 张卡片、8 个未连接标记" → 改为按
   `/api/v1/models` 的真实返回计算。
3. `workspace.spec.ts` 断言"Windows 电脑助手是占位页、写着桌面通道未实现" → 第八阶段后这里是真实设备中心，
   改为断言 `bridge-disclaimer` 明确写"尚未接入 / 不能远程控制电脑 / 可控制电脑=false"。

同时新增产品代码（不是文档）：`YANAI_DISABLE_KEYLESS=1` 开关，允许关闭匿名免费通道，
使"没有 Key 就明确不可用"可被离线/内网/合规场景强制，也让 E2E 不再依赖公网免费接口。

## 5. 整合风险与下一步

风险：
- `frontend/package-lock.json` 被三个分支各改过，已按固定 playwright 1.49.1 重建，需 CI 复核 `npm ci`。
- phase7 的旧 E2E 断言与 phase8/phase9 的真实状态存在 3 处冲突（已修），后续每次合并都要跑全量 E2E。
- 目前所有阶段都只覆盖 Web + 后端，`mobile/` 与 Windows 客户端目录尚不存在，属于待开发而非待整合。

下一步（按依赖顺序）：手机端 React Native + Expo 工程 → Windows 客户端与 Bridge → 用户通讯/视频 → 彩票/理财 → 账号后台 → 真实性系统接入。
