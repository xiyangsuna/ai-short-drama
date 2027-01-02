# ai-short-drama v0.2 设计

## 架构
React+Vite+TS 工作台 → FastAPI 单体（六模块，内部函数调用，不拆微服务）→ Provider 薄适配（LLM/生图/生视频/TTS）→ SQLite 单文件 + 本地素材目录 → ffmpeg（v0.2 只定 720x1280 口径与任务单，真实拼接 v0.4）。

## 数据模型（SQLite，app/db.py）
- `projects` 标题/类型/题材/集数/状态
- `episodes` 集号/钩子/冲突/反转/结尾钩子/scenes(JSON)/engine
- `characters` 外貌/服装/音色/参考图/seed/锁定/版本号；`character_versions` 存每次变更快照
- `shots` 镜号/场/景别/运镜/动作/台词/时长/提示词/首尾帧引用/分辨率/violations(JSON)
- `jobs` 类型/档位/provider/状态/审批状态
- `cost_ledger` 镜/model/档位/分辨率/时长/预估 credits

## 核心规则（app/storyboard.py）
- 切镜：场景 → 台词轮次 → 每轮按句切成 ≤2 句的镜；无台词场出 1 个动作镜。
- 时长：按台词字数估算（3 + 字数/6）并钳制 4–15 秒。
- 校验 `validate_shot`：时长 4–15、台词 ≤2 句、动作不含多动作标记（；/同时/然后再）、运镜只含 1 个运镜关键词。API 保存与前端编辑共用同一规则。
- 注入：仅已锁定角色卡拼入提示词（姓名标签固定，含 seed/参考图）；未锁定不注入。
- 衔接：相邻同集同场镜头互填 head_frame_ref / tail_frame_ref。
- 定价：本地预估费率（非真实报价）——draft_480p 2 credits/s、final_720p 6 credits/s、final_1080p 10 credits/s；账本默认记草稿/成片两档。

## 剧本双轨（app/scripts.py）
有 Key：POST `{LLM_BASE_URL}/chat/completions`（OpenAI 兼容，JSON 模式），解析 episodes 结构；任何异常降级 rule 并在 note 写明异常类型。无 Key：rule 模板，note 写明未配置 Key。返回始终带 engine 与 ai_generated。

## API
保留 `GET /health`、`GET /api/eval`；`POST/GET /api/projects`（落库）、`GET /api/projects/{id}`（含剧集与角色卡）；`POST/GET /api/characters`、`GET/PUT/DELETE /api/characters/{id}`（锁定后 PUT/DELETE 返回 409）、`POST /api/characters/{id}/lock`、`GET /api/characters/{id}/versions`；`POST /api/scripts/generate`（可带 project_id 落库）；`POST /api/storyboards`（可带 project_id：读已存剧集/角色卡、落分镜与账本）；`PUT /api/shots/{id}`（保存时复验 violations）；`POST/GET /api/jobs`、`POST /api/jobs/{id}/approve`；`GET /api/costs?project_id=`、`GET /api/costs/rates`。

## 前端（frontend/src/main.tsx）
单页工作台：项目新建/选择、角色卡表单+锁定开关+版本展示、剧本区（engine 徽标 + 降级 note 常驻）、分镜表行内编辑（本地同规则校验标红，总时长/双档成本随改随算，保存回后端复验）、任务面板（状态/审批按钮）、账本汇总（后端落库数）。
