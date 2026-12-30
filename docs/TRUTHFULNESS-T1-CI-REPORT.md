# T1 独立验收准备报告（本地实跑 + CI 工作流）

被测代码提交：`540e34d5c56367831a22b5a74f2474a8d6f5e018`（分支 `work/truthfulness-t1-impl`）

**CI 真实运行（已成功）**

    workflow      .github/workflows/truthfulness-t1.yml（远端确认存在，state=active）
    run id        52642763105
    运行 SHA      391ad59bc1181b410e8c855a82dad0556fe1f5f7（该提交 = 540e34d + 工作流文件）
    链接          https://github.com/nba88888/yanai-cloud/actions/runs/52642763105
    结论          success（backend + frontend 两个 job 全部步骤 success）
    CI 内真实计数 32 passed（单元）/ 13 passed（API）/ 4 passed（迁移）/ 155 passed（全回归）
                  alembic current = a1c9e7f20b31 (head) / next build "✓ Compiled successfully"
    原始日志      evidence/ci-52642763105/（按 job 与步骤逐文件保存，从 Actions 下载的原始 txt）

> 更正：本文件初版写成"已新增工作流"，但当时因 gh 令牌缺 `workflow` scope 被 GitHub 拒绝推送，
> 分支上确实没有该文件。后经 `gh auth refresh -s workflow` 授权，提交 `391ad59` 才真正推上去并触发运行。
测试前 `git rev-parse HEAD` 记录于 `evidence/t1-verify-540e34d/commit.txt`，全部日志均在该目录，未做任何篡改或回填。

> 说明：本报告与原始日志由后续的文档提交引入（只新增 `docs/` 与 `evidence/` 文件，不改任何代码）。
> 因此"被测代码 SHA"=`540e34d`，日志提交 SHA 见文末；CI 在最新提交上重复跑同一套测试，覆盖同一份代码。

## 1. 环境（本地执行，非 CI）

    OS            Ubuntu 22.04.5 LTS，内核 Linux 6.6.95.bck.4-rc6-amd64 x86_64
    Python        3.12.11（backend/.venv）
    Node / npm    v22.24.0 / 10.9.9
    数据库        PostgreSQL 14.25（Ubuntu 14.25-0ubuntu0.22.04.2），库 yanai_test（角色 yanai）
    后端依赖      fastapi 0.115.6 / starlette 0.41.3 / anyio 4.16.0 / SQLAlchemy 2.0.36 /
                  alembic 1.14.0 / psycopg 3.2.3 / pytest 8.3.4 / httpx 0.28.1
    前端依赖      next 14.2.21 / react 18.3.1 / typescript 5.9.3
    时区          Asia/Shanghai（CST，UTC+0800）

CI 侧环境（工作流文件 `.github/workflows/truthfulness-t1.yml`）：`ubuntu-22.04` + `postgres:14` service 容器 + Python 3.12 + Node 22。

## 2. 逐项结果（原始日志在 evidence/t1-verify-540e34d/）

1. T1 单元测试
   命令：`python -m pytest tests/test_phase9_truthfulness_unit.py -q`
   结果：32 passed / 0 failed / 0 skipped，rc=0
   日志：`local-t1-unit.log`

2. T1 API 测试
   命令：`python -m pytest tests/test_phase9_truthfulness_api.py -q`
   结果：13 passed / 0 failed / 0 skipped，rc=0
   日志：`local-t1-api.log`

3. 迁移与回滚
   命令：`python -m pytest tests/test_phase9_truthfulness_migration.py -q`
         `alembic downgrade base` → `alembic current` → `alembic upgrade head` → `alembic current`
   结果：4 passed / 0 failed；downgrade rc=0、upgrade rc=0，`alembic current` 末行 `a1c9e7f20b31 (head)`
   日志：`local-t1-migration.log`、`local-alembic-*.log`

4. 后端完整回归
   命令：`python -m pytest tests -q`
   结果：155 passed / 0 failed / 0 skipped，rc=0
   日志：`local-backend-full.log`

5. 前端
   命令：`rm -rf .next && npx tsc --noEmit && npx next build`
   结果：tsc rc=0（0 诊断，日志为空即无错误）；next build rc=0，`✓ Compiled successfully`，路由 `/` 29 kB
   日志：`local-frontend-tsc.log`、`local-frontend-build.log`

6. 未执行项
   T-UNIT-CLS-01..21（分类门）、T-INT-01..11 与 13..22（聊天链路集成、检索池、熔断）：依赖 T2 接入，**未执行**。
   浏览器端人工走查 / E2E：**未执行**。

## 3. CI 工作流

- 文件：`.github/workflows/truthfulness-t1.yml`
- 触发：push 到 `work/truthfulness-t1-impl`，或手动 `workflow_dispatch`
- 内容：两个 job
  - `backend`：PG 14 service → 安装 requirements + requirements-dev → 单元 / API / 迁移（含真实 downgrade+upgrade）/ 全回归，全部 `tee` 到 `evidence/ci-*.log` 并作为 artifact 上传（`if: always()`）
  - `frontend`：`npm ci` → `npx tsc --noEmit` → `npx next build`，日志同样 artifact 上传
- 不做：不部署、不调用模型、不需要任何 API Key（env 只设测试库地址与测试用 SECRET_KEY）

## 4. 边界

- 未合并、未部署、未重启任何服务、未修改其它分支。
- 本地日志为原始 pytest/alembic/next 输出全文，未做汇总替代。
