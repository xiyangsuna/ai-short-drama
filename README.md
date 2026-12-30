# AI短剧 · 短视频 · 漫剧工坊
一句话：一条流水线做 AI 短剧、AI 短视频、AI 漫剧——选题→剧本→角色卡→分镜→生图→生视频→配音→字幕→成片，模型可插拔、角色一致性锁定、成本可算。
在线/本地：docker compose up --build 后打开 http://localhost:5173（前端）/ http://localhost:8000/health（后端）
## 架构（v0.2）
React+Vite+TS 工作台 → FastAPI 单体（项目/剧集 · 角色卡 · 剧本 · 分镜 · 任务 · 账本六模块）→ SQLite 单文件持久化（`DRAMA_DB_PATH`，默认 `./data/drama.db`）；LLM/生图/生视频/TTS 均为 provider 薄适配，Key 只走环境变量。成片口径全链路统一竖屏 **720x1280**。PostgreSQL + Milvus 是 v1.0 的迁移目标，v0.2 不接（本地零配置优先）。
## v0.2 做了什么
- **数据存得住**：项目/剧集/角色/分镜/任务/成本账本全部落 SQLite，重启不丢。
- **角色卡资产化**：外貌/服装/音色/参考图/seed 结构化建卡，锁定后自动注入每一镜提示词（标签固定用角色名），修改留版本痕；锁定卡不可直接改/删。
- **分镜拆得对**：按台词轮次切镜（不再写死 3 镜），每镜单动作、单运镜、4–15 秒、台词 ≤2 句四项校验，违规在 API 和前端双处标出；相邻同场镜头带首/尾帧衔接字段。
- **成本算得清**：每镜自动记草稿 480p / 成片 720p 两档预估 credits（本地预估费率，非 provider 真实报价），项目总价可查（`GET /api/costs?project_id=`）。
- **任务逐条审批**：付费生成任务先 `pending_approval`，批准前不调用 provider；无 provider 时状态 `prompt_only`，只出提示词任务单。
- **Muse 桥接（协议层已接入）**：新增 provider 类型 `muse`。Muse 视频生成是 Muse 智能体在对话里调用的工具、没有对外 API，因此走桥接协议分工——后端出任务/审批/账本，智能体领取生成后回填。任务创建后 `awaiting_agent`，审批通过经 `GET /api/jobs/export?provider=muse&status=approved` 导出清单（分镜提示词/台词/时长/720x1280/角色卡引用），`POST /api/jobs/{id}/result` 回填结果（任务置 completed、分镜挂 `video_ref`），`POST /api/jobs/{id}/fail` 回填失败原因（置 failed，可 `/retry` 回到 approved 再导出，不静默失败）。账本口径：estimated 用本地费率、actual 置 null、标注 `billing=muse_internal_unpriced`（无对外单价，不编造价格）。协议与边界详见 `docs/muse-bridge.md`。
## 诚实边界
v0.2.0 无 LLM Key 时 engine=rule 模板降级并在响应里标注原因，不假装真实生成；有 Key 走 OpenAI 兼容接口（`LLM_API_KEY`/`LLM_BASE_URL`/`LLM_MODEL`），LLM 路径待 Key 实测。生图/其他生视频 provider 的真实调用未接入（v0.3），`VIDEO_PROVIDER=none` 时只出提示词任务单。Muse 桥接目前只完成协议层接入，**真实生成实测尚未进行**（等主会话按桥接协议领取任务实测后回填补录），不要把协议接入当作已实测生成。生成内容标注 AI 生成。
## 本地实测（2026-12-30，分支 feat/v0.2-workbench）
- 后端 pytest：19 passed（数据落库重启不丢、角色卡锁定/版本、分镜切镜与四项校验、账本两档汇总、rule 降级标注、任务审批流、Muse 桥接状态流转/导出/回填/失败重试/账本未定价标注）。
- 黄金集 `GET /api/eval`：20/20（剧本结构完整度 + 分镜四项规则 + 720x1280 口径）。
- 前端：`npm run build`（tsc + vite）本地构建通过。
## 快速开始
后端：`python -m venv .venv && .venv/bin/pip install -r requirements.txt && .venv/bin/uvicorn app.main:app --port 8000`
前端：`cd frontend && npm install && npm run dev`（:5173，/api 与 /health 已代理到 :8000）
测试：`.venv/bin/python -m pytest tests/ -q`；黄金集：启动后端后访问 `GET /api/eval`
## 开发方式
OpenSpec 先行（openspec/changes/ai-short-drama-v02），版本计划 docs/versions/README.md。
