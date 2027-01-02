# 版本计划（严格 SemVer）
| 版本 | 内容 | 门禁 |
|---|---|---|
| v0.1.0 | MVP 骨架：剧本/分镜/任务单+工作台 | pytest+黄金集20/20 |
| v0.2.0 | 数据层 SQLite 持久化+角色卡一致性（锁定注入/版本留痕）+真分镜拆解（台词切镜/四项校验/首尾帧衔接）+LLM 双轨接入+成本账本（草稿/成片两档）+任务逐条审批+工作台（分支 feat/v0.2-workbench，待合并） | pytest 14 passed+黄金集20/20+前端构建通过（2026-12-30 本地实测）；LLM 真实调用待 Key 实测 |
| v0.3.0 | 生图/生视频 provider 接入（Kling等） | 真实生成1集 |
| v0.4.0 | TTS 配音+字幕+ffmpeg 成片 | 成片720x1280验证 |
| v0.5.0 | 漫剧模式：条漫分镜+动态漫 | 样例1话 |
| v1.0.0 | 三线闭环+成本账本+发布包（数据层迁 PostgreSQL+Milvus） | 端到端实测 |
未来预留 v1.1–v2.0 共10版：多账号矩阵、爆款选题库、A/B封面、数据回填、团队协作等逐版定义。

## G9 项目目录镜像双轨（平台线）
- SQLite 为唯一事实源（为准）；目录镜像是交换面，根目录走环境变量 `DRAMA_MIRROR_DIR`（默认 `./data/mirrors`）。
- 结构：`<base>/<project_id>/project.json`（项目+集数元信息）、`script.md`（按集渲染：钩子/冲突/反转/场景台词）、`shots.json`（分镜全字段）、`assets/assets.json`（角色卡数据+场景占位清单）、`exports/exports.json`（exports 表记录索引）。
- 接口：`POST /api/projects/{id}/mirror/export` 导出、`GET /api/projects/{id}/mirror/verify` 对比 DB 与镜像（标题/集数/分镜数/每镜 dialogue、duration_sec、prompt/角色数，diff 具体到镜号与字段）、`POST /api/projects/{id}/mirror/import` 回读校验+摘要——只校验不覆盖 DB（响应 `overwritten=false` 并写明），覆盖入库不在本功能范围。

## G10 provider 可编程路由（平台线）
- 表：`provider_routes`（task_type 唯一、chain JSON、cost_cap_credits、enabled）、`route_decisions`（每次决策留痕，含 chain 快照与 job_id）。
- 默认种子（幂等）：script→[llm, rule]、video→[muse, none]、tts→[local, muse, none]；只在现有 provider 集合 rule/muse/none/local/llm 内路由，不接任何付费供应商、不新增真实外呼。
- 决策规则：规则禁用或无规则 → 降级 none；est_credits 超过 cost_cap_credits → 跳过 chain 并降级 none；否则取 chain 首位。每次决策落一条 route_decisions。
- 接口：`GET/PUT /api/provider-routes[/{task_type}]`（未知或与任务不相符的 provider 返回 400 友好文案）、`POST /api/provider-routes/decide`、`GET /api/provider-routes/decisions`（可按 task_type 过滤）。
- 接线：`POST /api/jobs` 未显式传 provider 且未设 VIDEO_PROVIDER 环境变量时，用 decide(type) 结果填 provider，决策与 job 关联（job_id 回填）；job 响应带 `route_decision`。
