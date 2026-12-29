# Phase 8 第一阶段·收尾验收报告（2026-12-29 21:00–22:05）

> 【历史快照】本报告写于 2026-12-29 旧 Key 阶段。此后已发生：旧 Key 撤销、新 Key 封箱入库、
> 白名单三轮加固、旧的重试/跨厂商备用整体删除，后按产品策略改为白名单内受控重试与切换（单条消息最多 3 次 POST）。
> 2026-12-30 第三轮又加入状态码分级（429 可切、402/401/403/400 fail-fast、5xx 与连接失败有限重试、
> 读/写超时按结果未知不重试不切换）、150 秒整链时间预算、空回答记 empty_response、每次 POST 一条 model_post 审计。
> 文中提到的「可切换备用」与当时的错误文案已不代表当前代码，以最新代码与测试为准。

版本：v0.7.0 基线 + Phase 8 第一阶段
分支：phase8/free-models（远端已同步，未合并 main）
最新提交：85027f4（此后本报告的提交见文末）
基线：bd66354（v0.7.0）

## 一、旧 Key 状态：仍有效，未撤销（需你处理）

  结论：截至 20:56 实测，旧 Key 仍能通过 OpenRouter 鉴权，说明尚未在控制台删除
  证据：GET https://openrouter.ai/api/v1/key → HTTP 200，label sk-or-v1-****cf9e，usage_usd 0
  风险：该 Key 明文出现过在聊天里，建议到 openrouter.ai/settings/keys 删除并新建

## 二、新 Key：尚未配置（等你给密文）

  结论：本轮未拿到新 Key，因此"用新 Key 重新真实调用"这一步仍未执行
  已有真实调用证据来自旧 Key（见第五节），不重复计为新 Key 的验收

## 三、RSA 封箱通道：已自测通过，可用

  公钥来源：服务器本机 `/home/user/.yanai-secrets/or_pub.xml`（由私钥导出，无第三方参与）
  私钥：`/home/user/.yanai-secrets/or_key_priv.pem`，权限 600，只在本机，用完可整对删除重生成
  算法：RSA-4096 + OAEP（MGF1-SHA1），PowerShell 用 `RSACryptoServiceProvider.Encrypt(..., $true)`，
        与 Python `cryptography` 的 OAEP(SHA1) 互通
  解密脚本：`/home/user/.yanai-secrets/unseal.py`，只把明文写进 backend/.env（chmod 600），
        输出仅掩码（形如 sk-or-v1-T****0000），不打印、不落日志、不写 Git
  自测：用假串 "sk-or-v1-****TEST" 走完整链路 → 加密 684 字节密文 → 解密 → 掩码写入临时文件 →
        校验通过；临时文件已删除
  拒绝条件：解出的内容不以 sk-or-v1- 开头、长度异常或含空格时，脚本直接拒绝写入（fail-closed）

## 四、2026-12-29 20:56 复核：.env 加载优先级（三场景实跑）

  场景A 部署注入优先
  结论：进程环境已有 OPENROUTER_API_KEY 时，.env 不覆盖它
  证据：`OPENROUTER_API_KEY=injected-by-deploy python -c ...` → 取到的值来自进程环境

  场景B 仅有 .env
  结论：正常读到 .env 并可用
  证据：`env -u OPENROUTER_API_KEY python -c ...` → True，掩码 sk-or-****cf9e

  场景C 环境变量为空串
  结论：视为显式关闭，api_key_for 返回 None（部署时若想用 .env，不要留空串）
  证据：`OPENROUTER_API_KEY= python -c ...` → None

## 五、真实调用与端到端（沿用 20:13–20:18 的真实记录）

  真实厂商回答
  结论：拿到真实回答，非 stub
  证据：nemotron-3.5-lightning-free 返回 232 字，usage 34/763，source=provider

  真实 429 被正确拦截
  结论：glm-5.3-free 被上游限流时抛 FreeQuotaError，明确"不会自动切换到任何收费模型"，未产生费用
  证据：evidence/free-model-live-20261229-121322.json

  端到端（SSE / 多轮 / 落库）
  结论：三轮真实对话，delta 片段 15 / 7 / 5；DB 6 条消息；usage_summary 6 次调用 874/9411 tokens
  证据：evidence/e2e-free-chat-real.json

## 六、平台 6 次 vs 厂商 7 次：差异已核实

  平台侧 6 条
  证据：`select * from model_usage` 共 6 行，全部 openrouter/nemotron-3.5-lightning-free，
        分属 conversation 3（20:14–20:15）与 conversation 4（20:17–20:18）各 3 轮

  厂商侧 7 次
  证据：GET /api/v1/key → free_model_daily_requests.used = 7

  差 1 的来源
  结论：是 tools/free-model-live-check.py 那一次直连成功调用；该脚本不走业务路由、不写 model_usage，
        所以平台不记，但厂商记 1 次

  被 429 拦下的请求不计入厂商额度
  结论：另有一次 glm-5.3-free 的 429 请求，实测未增加厂商计数
  证据：打一次 glm 后连续 12 秒轮询 /api/v1/key，used 恒为 7（7 / 7 / 7 / 7 / 7）

## 七、真实浏览器验收（Chromium headless + puppeteer-core，真实页面）

  限流提示
  结论：在真实浏览器页面里看到完整提示，并明确写出不切付费
  证据：evidence/browser-check-logs.txt 第 2 段，页面文本原文：
        "免费额度已用完或触发限流（HTTP 429）。本平台不会自动切换到任何收费模型；
         请稍后重试（免费额度按天重置），或显式选择其他模型。上游原文：{...code:429...}"

  流式打字效果：结论是"没有观察到逐字打字"，原因是上游而非前端
  证据一（前端实现是正确的）：onDelta 累加 setStreamText、streamText 渲染为 .streaming 气泡
  证据二（后端也是逐行转发）：client.py 用 `async for line in res.aiter_lines()` 逐帧 yield
  证据三（时序实测）：直连 8000 时 4 个 delta 全部落在 0.02 秒内；经 Next 代理 3 个 delta 落在 0.0 秒内
  证据四（DOM 实测）：MutationObserver 抓到 25 次变更，但 .streaming 气泡的文本长度只有一个取值（65 字符）
  判定：免费模型 nemotron-3.5-lightning-free 首包即全文，属于上游行为；
       换到真流式的上游后前端会逐字显示——这一条本轮未能实测，列入未完成

  截图
  证据：evidence/shots/browser-observe-done.png（会话渲染完成）、evidence/shots/browser-stream-done.png
  说明：限流提示那次只有 DOM 文本与日志留存（截图在整理时被误删），文本来源为真实页面 innerText

## 八、自动化测试

  结论：91 项全部通过，跑了两轮（均在真实 .env 存在、真实 PostgreSQL 下）
  证据：pytest -q tests → 91 passed / 182.25s；另一轮 91 passed / 151.44s
  说明：包含基线 82 项 + Phase 8 新增 9 项

## 九、Git 与工作区保护（盘点，未做任何破坏性操作）

  Key 从未进入 Git
  证据：`git log --all -S "sk-or-v1-（旧 Key 前缀，已脱敏）"` 空结果；`git check-ignore -v backend/.env` 命中 .gitignore

  两个 worktree 各自独立
  证据：yan-ai-cloud（16111d9，phase8/agents-digital-human，未提交改动保持原样）
        yan-ai-cloud-p8a（85027f4，phase8/free-models）
  未做：没有 reset --hard、没有 clean、没有 stash、没有改 main、没有碰对方工作区

## 十、费用

  usage_usd = 0，累计 7 次成功请求全部打 `:free` 零价条目；
  未绑卡、未充值、未开自动充值、未调用任何付费模型。

## 附：本轮新增未完成项

  1. 新 Key 尚未替换，旧 Key 仍未撤销
  2. 逐字打字效果未在真流式上游上验证
  3. 限流提示的截图缺失（仅留 DOM 文本）
  4. 未打 tag、未出 Release ZIP（按你的要求，等确认后再做）
