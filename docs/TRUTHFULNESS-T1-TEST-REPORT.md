# 真实性机制 T1 本地测试报告（真实执行记录）

执行对象：分支 `work/truthfulness-t1-impl`，提交 `a152313ff5eec0b5104db6580316fa2ce5af3c05`（测试开始前 `git status` 为 0 个未提交改动，即测试针对该提交本身）。

## 0. 环境

    CPU/OS        Linux 6.6.95.bck.4-rc6-amd64 x86_64，Ubuntu 22.04.5 LTS
    Python        3.12.11（虚拟环境 backend/.venv）
    Node / npm    v22.24.0 / 10.9.9
    数据库        PostgreSQL 14.25 (Ubuntu 14.25-0ubuntu0.22.04.2)，库 yanai_test，角色 yanai
    后端依赖      fastapi 0.115.6、starlette 0.41.3、anyio 4.16.0、SQLAlchemy 2.0.36、alembic 1.14.0、
                  psycopg 3.2.3、pydantic 2.14.4、pytest 8.3.4、httpx 0.28.1
    前端依赖      next 14.2.21、react 18.3.1、typescript 5.9.3（package.json 声明 ^5.7.2）
    运行位置      本地容器（云计算主机），非 CI；GitHub Actions 没有该分支的运行记录，本报告不代表 CI 结论
    环境准备      PostgreSQL 与前端 node_modules 在本次会话内安装（容器重建后系统包不保留），安装不属于测试项

时区统一为 Asia/Shanghai（CST，UTC+0800）。

## 1. T1 单元测试

    命令    python -m pytest tests/test_phase9_truthfulness_unit.py -q
    开始    2026-12-30 07:50:10
    结束    2026-12-30 07:50:20
    耗时    10s（pytest 自报 7.55s）
    结果    32 passed / 0 failed / 0 skipped / 0 error，退出码 0
    错误信息  无

覆盖：T-UNIT-TIME-01..06、SRC-01..07、CON-01..05、VER-01..09、RET-01..05（共 32 项）。

## 2. T1 API 测试

    命令    python -m pytest tests/test_phase9_truthfulness_api.py -q
    开始    2026-12-30 07:50:22
    结束    2026-12-30 07:50:34
    耗时    12s（pytest 自报 10.03s）
    结果    13 passed / 0 failed / 0 skipped / 0 error，退出码 0
    错误信息  无

覆盖：来源登记默认 registered、禁用文案断言（已认证/官方认证/可信来源/已验证）、伪造 identity_verified 被拒、
expires_at 重算、validity 冲突 400、软删除、T-SEC-01/02/04、T-INT-12 越权 404、证据返回结构、
**跨用户 file_id 越权（POST 与 PATCH）**、knowledge/search 的 source 字段。

## 3. 数据库迁移与回滚

### 3a. 迁移测试（pytest）

    命令    python -m pytest tests/test_phase9_truthfulness_migration.py -q
    开始    2026-12-30 07:50:36
    结束    2026-12-30 07:50:42
    耗时    6s（pytest 自报 3.80s）
    结果    4 passed / 0 failed / 0 skipped，退出码 0
    错误信息  无

### 3b. Alembic 真实回滚 + 升级（CLI）

    命令    alembic downgrade base ; alembic current ; alembic upgrade head ; alembic current
    开始    2026-12-30 07:50:42
    结束    2026-12-30 07:50:48
    耗时    6s
    结果    downgrade 退出码 0（回滚到空库，日志末行 "Running downgrade 526f851fd439 -> , create users..."）
            upgrade 退出码 0（末行 "Running upgrade f8a3d1c2b5e7 -> a1c9e7f20b31, phase9 truthfulness T1..."）
            `alembic current` 最终输出 `a1c9e7f20b31 (head)`
    错误信息  无

说明：`tests/conftest.py` 的会话级 fixture 本身也执行 `downgrade base → upgrade head`，因此每项测试都在真实迁移链上跑。

## 4. 后端完整回归

    命令    python -m pytest tests -q
    开始    2026-12-30 07:50:50
    结束    2026-12-30 07:52:01
    耗时    71s（pytest 自报 68.82s）
    结果    155 passed / 0 failed / 0 skipped / 0 error，退出码 0
    错误信息  无

对照基线：本分支上一提交 `ef0bbaa` 时为 153 passed；本次新增 2 项（跨用户 file_id 越权、knowledge/search source 字段）。

## 5. 前端

### 5a. TypeScript 类型检查

    命令    npx tsc --noEmit
    开始    2026-12-30 07:52:04
    结束    2026-12-30 07:52:09
    耗时    5s
    结果    退出码 0，除 npm 版本提示外无任何诊断输出（0 error / 0 warning）
    错误信息  无

### 5b. Next.js 生产构建

    命令    npx next build（先 rm -rf .next，避免复用旧产物）
    开始    2026-12-30 07:52:10
    结束    2026-12-30 07:53:24
    耗时    74s
    结果    退出码 0，"✓ Compiled successfully"；路由 / 29 kB（First Load 116 kB）、/_not-found 873 B
    错误信息  无

## 6. 汇总

    项目                     通过   失败   跳过   耗时   退出码
    T1 单元测试              32     0      0      10s    0
    T1 API 测试              13     0      0      12s    0
    迁移测试                 4      0      0      6s     0
    Alembic 回滚+升级        —      —      —      6s     0
    后端完整回归             155    0      0      71s    0
    前端 tsc                 0 错误 —      —      5s     0
    前端 next build          构建成功 —     —      74s    0

测试窗口：07:50:06（环境采集）→ 07:53:24，合计约 3 分 18 秒。本轮无失败项，因此不存在"修复前后"对照；
上一轮（`ef0bbaa`）的 153 passed 仅作为基线记录，未用于替代本轮结果。

## 7. 未执行项

    未执行  T-UNIT-CLS-01..21（分类门）          原因：分类门属聊天链路决策，T2 才接线
    未执行  T-INT-01..11、13..22（20 项集成）    原因：依赖聊天主链路检索 / evidence 事件 / 检索池，T2 才实现
    未执行  T-INT-18..22（池与熔断）             原因：检索专用 engine 与任务登记属 T2
    未执行  评测/真实模型调用                    原因：本轮不产生任何付费调用，不发真实模型请求

## 8. 边界

- 只在本机（容器）执行，未合并、未部署、未重启任何服务、未触发 GitHub Actions。
- 前端只做静态类型检查与生产构建，未做浏览器端人工走查；`SourcesPanel` 的交互行为未做 E2E 测试。
