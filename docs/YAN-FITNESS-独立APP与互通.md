# YAN FITNESS：独立健身与饮食 APP 与盐AI 的互通方案

## 定位

YAN FITNESS 是独立应用（独立 Expo 工程 `yanfitness/`、独立包名 `com.yanfitness.app`），不是盐AI 的一个页面，也不是两个分开的 APP。
健身与饮食共用：同一账号、同一份身体档案、同一套训练与营养数据中心、同一个教练判断逻辑。

## 数据模型（`backend/app/fitness/models.py`，9 张表）

| 表 | 作用 |
| --- | --- |
| `fitness_profiles` | 身体档案：身高、出生年份、性别、活动量、目标、目标体重、每周训练天数；健康数据授权位 `consent_health/consent_at` |
| `fitness_measurements` | 体重、体脂、腰围/胸围/臀围/臂围/腿围随日期的变化 |
| `fitness_exercises` | 内置动作库（20 个中文动作，含要点与常见错误，无外部付费素材） |
| `fitness_plans` | 按目标与周频率编排的计划，`days` 为 JSONB |
| `fitness_sessions` | 每次训练：日期、时长、主观强度、状态 |
| `fitness_set_logs` | 逐组记录：动作、第几组、重量、次数、RPE |
| `fitness_meals` | 每餐：日期、餐次、来源（手动/拍照）、热量与三大营养素、明细 JSONB |
| `fitness_nutrition_targets` | 每人每天唯一一条目标：热量、蛋白、碳水、脂肪 + 计算依据 |
| `fitness_share_tokens` | 给盐AI 等外部系统的只读互通令牌（哈希存储、可撤销） |

## 联动逻辑（`backend/app/fitness/engine.py`）

1. Mifflin-St Jeor 算基础代谢，乘活动系数得日常消耗；
2. 按目标调整热量（减脂 -18%、增肌 +10%、维持不变）；
3. 蛋白按体重给（减脂 2.0g/kg、增肌 1.8、维持 1.6），脂肪占 25% 热量，其余给碳水；
4. **当天有训练记录时**，按 MET×时长估算额外消耗，只补回一半并落到碳水/蛋白上，重算当天目标；
5. 训练记录写入后自动重算当天目标（`rebuild_target`），这就是"训练目标自动关联每日营养目标"；
6. 每周复盘把训练完成量、热量偏差、体重变化合成中文结论与建议。

## 接口（`/api/v1/fitness/*`，全部复用盐AI 登录态 Bearer）

档案与授权：`GET/PUT /profile`；测量：`POST/GET /measurements`；动作库：`GET /exercises`；
训练：`POST /plans`、`GET /plans/active`、`POST /sessions`、`GET /sessions`、`GET /sessions/{id}`、`POST /sessions/{id}/sets`；
饮食：`GET /foods`、`POST /nutrition/estimate`、`POST /meals`、`GET /nutrition`、`GET /nutrition/target`；
汇总：`GET /summary/weekly`、`GET /overview`；
隐私：`GET /export`、`DELETE /data`（必须输入"删除我的健身饮食数据"）；
互通：`POST/GET /share-tokens`、`DELETE /share-tokens/{id}`、`GET /interop/summary?token=...`。

未授权健康数据时，档案以外的写入一律 403 并给出中文说明；读取动作库不受限制。

## 与盐AI 的安全互通

不共享数据库、不做隐式耦合：用户主动签发只读令牌（scope=summary，仅存 SHA-256/HMAC 哈希），
盐AI 凭令牌读取"目标、最新体重、近 7 天训练与营养汇总"，可随时撤销；令牌不含聊天内容与邮箱。

## 本轮的真实完成度

已实现并有测试覆盖：档案与授权门、测量与趋势、计划生成、逐组记录与递进建议、饮食记录与营养估算、每日目标联动、周复盘、导出/删除、只读互通令牌、独立 APP 五个页面（今天/训练/饮食/进度/我的）。
尚未实现、明确不冒充：
- AI 姿态识别与自动纠正（需端上姿态模型；当前提供训练录像 + 要点与常见错误自查）；
- 食物"自动识别"（当前是拍照留档 + 从内置食物库勾选确认份量后计算，不做假识别）；
- 接入 Apple 健康/HealthKit 与 Google Fit（未做，需要原生模块与用户授权流程）；
- 正式 HTTPS 域名未提供，故无"内置正式地址"的可安装正式包。

## 第二轮修订（当前体重口径、训练收尾、真实识别与健康导入）

1. **当前体重不再用目标体重冒充**：`latest_weight()` 只取真实测量记录，缺失时 `/nutrition/target` 返回 400
   并提示"目标体重不能代替当前体重"；目标依据 `basis.weight_kg` 可核对。饮食记录本身不再因缺体重被阻断，
   `GET /nutrition` 会返回 `target: null` 与 `target_hint`。
2. **训练完整流程**：`POST /sessions` 只创建 `in_progress` 记录（不预写时长，避免还没练就算消耗）；
   `POST /sessions/{id}/sets` 逐组记录；`POST /sessions/{id}/finish` 写入真实时长（1-600 分钟）与 RPE 1-10，
   完成后按训练量重算当天营养目标；`POST /sessions/{id}/skip` 取消且不计入；`GET /sessions/active` 恢复进行中的训练。
   重复结束返回 409。
3. **AI 食物识别（真实调用，默认关闭）**：`POST /nutrition/recognize`（multipart 图片，≤8MB，JPEG/PNG/WebP）
   走 OpenAI 兼容视觉接口（默认 `glm-4v-flash`，仅当部署者配置 `YANFITNESS_VISION_API_KEY` 才启用）。
   返回候选食物并映射到内置食物库（`slug`/`in_library`），一律 `requires_confirmation=true`，不自动记账；
   未配置时返回 503 并如实说明，绝不用手动挑选冒充识别。`GET /capabilities` 公开能力状态。
4. **姿态识别仍然是未实现**：`POST /vision/pose-analysis` 明确返回 501 与原因（缺端上姿态模型），
   APP 里按钮叫"查询姿态分析能力"，会原样显示服务端答复，不做假分析。
5. **Apple 健康同步（官方导出文件路线）**：`POST /health/import` 支持 Apple 健康 App 导出的 `export.zip` 或 `export.xml`，
   只解析体重、体脂、步数、活动能量、运动时长；按 `external_id` 去重，体重写入测量记录并触发目标重算；
   `GET/DELETE /health/samples` 可查看与删除导入样本。样本表 `fitness_health_samples`（迁移 `c3d8e5f71a02`）。
6. **独立运行与子路径**：`yanfitness/src/utils/url.ts` 统一地址处理，正式包强制 https 且禁回环，
   支持把服务挂到 `/yanai` 子路径（`joinUrl("https://host/yanai", "/api/v1/...")`）；
   Jest 里有一条用例扫描源码，确保不跨工程引用盐AI 前端。
   具体到本仓库的部署形态：盐AI 挂在 `xiaobei.wang` 的 `/yanai/` 下（页面 `/yanai/`、API `/yanai/backend/`），
   因此 YAN FITNESS 正式包的内置基地址应为 `https://<域名>/yanai/backend`，客户端会把 `/api/v1/...` 直接拼在后面。

接口补充：`GET /capabilities`、`GET /sessions/active`、`POST /sessions/{id}/finish`、`POST /sessions/{id}/skip`、
`POST /nutrition/recognize`、`POST /vision/pose-analysis`、`POST /health/import`、`GET/DELETE /health/samples`。
