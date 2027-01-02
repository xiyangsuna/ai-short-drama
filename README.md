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
v0.2.0 无 LLM Key 时 engine=rule 模板降级并在响应里标注原因，不假装真实生成；有 Key 走 OpenAI 兼容接口（`LLM_API_KEY`/`LLM_BASE_URL`/`LLM_MODEL`），LLM 路径待 Key 实测。生图/其他生视频 provider 的真实调用未接入（v0.3），`VIDEO_PROVIDER=none` 时只出提示词任务单。Muse 桥接已完成一次真实生成回填实测（2026-12-30）：主会话用 Muse Video 真实生成 1 镜（酒店大堂，白裙女子被嘲讽后抬眼回击「你会后悔今天说的每一个字」，5.0 秒、720x1280、无字幕无 BGM），文件为 `~/workspace/video-projects/a0071cbe-240a-5f0d-96bb-8711b3b94b3e/media-generation-hotel-lobby-reveal-shot-0-af31fd9f-8fae-428e-b932-b3db973095e7.mp4`；随后在独立测试库走桥接全流程回填（建项目→角色卡锁定→rule 剧本→拆出 5 镜→第 1 镜建 provider=muse 任务→审批通过→导出清单在列→回填该文件与时长），任务状态置 `completed`、对应分镜 `video_ref` 已挂上该文件，全程留档于 `~/workspace/ai-short-drama-v02/bridge-e2e-log.json`。目前仅实测回填 1 镜，其余镜头尚未生成，不要把单镜实测当作整集已生成。生成内容标注 AI 生成。
## 差距清单进展（2026-12-31，分支 feat/v0.2-workbench）
- **G1 整集拼接导出（已完成）**：新增 mastering 模块——按分镜台词+时长生成 SRT（时间轴与镜头对齐，`GET /api/projects/{id}/episodes/{ep}/subtitles` 下载）；TTS 三路抽象并标注 engine（muse 桥接台词清单任务 `POST .../tts-jobs`、本地引擎运行时探测、`none` 降级标注 audio=none）；整集导出 `POST /api/projects/{id}/episodes/{ep}/export`：缺镜返回明确清单拒绝拼残集，FFmpeg 按镜序拼接统一 720x1280/30fps，字幕可烧录或外挂（软字幕轨+独立 SRT），产物入库可下载。本地 TTS 实测结论（2026-12-31）：edge-tts/espeak/espeak-ng 命令与 pyttsx3/edge_tts/gTTS 模块均未安装；ffmpeg flite 滤镜存在但只有英文声库，中文探针产物仅约 0.19s，判定念不了中文——故本机导出为仅字幕并标注 audio=none，不冒充有配音。G1 硬验收 E2E 已跑通（桥接实测项目 5 镜，第 1 镜真实视频、其余 4 镜复用同一真实 mp4 作测试素材并在导出记录/日志中明确标注）：成片 25.0s（=各镜时长之和）、720x1280、含软字幕轨、无音轨（audio=none），日志 `~/workspace/ai-short-drama-v02/g1-e2e-log.json`，成片在导出目录 `episode-1/final.mp4`。
- **配音实测（2026-12-31，已完成）**：G1 时本机无可用中文 TTS、导出只能 audio=none；本轮改走 Muse 桥接 TTS——主会话用 Muse 语音真实生成 5 条台词音频（反派男声 2 条、林晚清冷女声 3 条，ffprobe 实测时长 1.68/1.64/2.72/1.36/2.60s，均短于对应镜时长），经 `POST /api/jobs/{id}/result` 逐条回填（job 2–6 全 `completed`），再走整集导出（`subtitle_mode=external` 软字幕轨、`use_tts=true`，`audio_engine=muse`）：成片 ffprobe 核验——h264 视频 720x1280、AAC 音轨、mov_text 字幕轨保留、总时长 25.0s（=各镜之和）；音轨抽查：台词段平均音量约 -22dB（真实人声）、台词结束后的填充段 -91dB（静音），即台词自每镜起点对齐、余下静音、未拉伸音频。期间修复 mastering 一处从未被带音频导出触发过的 bug：concat 滤镜输入须按段交错 `[v0][a0][v1][a1]...`（原实现先视频后音频导致滤镜链接报错），修复后 pytest 30 passed。测试素材复用标注保留：第 1 镜为真实生成视频，第 2–5 镜仍复用同一真实 mp4 作测试素材、非真实分镜成片；配音为真实生成。日志 `~/workspace/ai-short-drama-v02/tts-e2e-log.json`，交付成片 `~/workspace/ai-short-drama-v02/exports/episode1-with-audio.mp4`。
- **成本口径（已完成）**：账本纳入 failed/retry 生成尝试，`/api/costs` 增加废片率与成品分钟成本（含废片）；任务带 `unit_estimate`，前端生成按钮文案带预估 credits。
- **G2 分发包（已完成）**：导出整集同时产出 distribution 包：封面（首镜帧提取，失败给占位标注）、AI 生成标识文案、metadata.json（抖音口径：标题/题材/集号/总集数/时长/竖屏规格/AI 标识声明/合规自检清单）。
- **G3 样片先行阶段门（已完成）**：项目 `production_stage`（sample/full），sample 阶段第 4 集起建生成任务返回 409 明确提示，阶段切换留痕（stage_history）。
- **G4 模板起项（已完成）**：3 个题材模板包（豪门逆袭/重生复仇/甜宠），`POST /api/projects/from-template` 一键生成项目骨架（角色卡草稿+首集结构），首集第一场为开头铺垫，内容标注 engine=template。
- **G5 批量+多 take（已完成）**：`POST /api/jobs/batch` 整集批量建 muse 任务（共用 batch_id）；回填视频自动成为新 take 并选定，`GET/POST /api/shots/{id}/takes` 与选定接口管理多 take。
- 本地实测（2026-12-31）：pytest 30 passed；前端 npm build 通过。

## 本地实测（2026-12-30，分支 feat/v0.2-workbench）
- 后端 pytest：19 passed（数据落库重启不丢、角色卡锁定/版本、分镜切镜与四项校验、账本两档汇总、rule 降级标注、任务审批流、Muse 桥接状态流转/导出/回填/失败重试/账本未定价标注）。
- Muse 桥接回填实测（2026-12-30）：独立测试库全流程 10 步全 HTTP 200，真实生成文件（5.0 秒 / 720x1280 / H.264）回填后 job 状态 completed、分镜 video_ref 挂载成功，日志见 `bridge-e2e-log.json`。
- 黄金集 `GET /api/eval`：20/20（剧本结构完整度 + 分镜四项规则 + 720x1280 口径）。
- 前端：`npm run build`（tsc + vite）本地构建通过。
## G16 分发数据回填与 ROI（人工录入 / CSV 导入）
分发数据**不做任何自动抓取**：平台播放/收入/投放成本只能人工录入或 CSV 导入，所有接口返回都带 `data_origin: "manual_backfill"`，每条记录的 `source` 标注录入方式（`manual` / `csv_import`）。这与 `exports` 表（整集导出/分发包的产物记录）无关，不要混用。
- 表：`distribution_stats`（id、project_id、episode 可空=全剧、platform、stat_date、plays、revenue、ad_cost、source、created_at）。
- `POST /api/distribution-stats`：人工录入一条（校验项目存在、platform 非空、stat_date 为 YYYY-MM-DD、数值非负，负数由 pydantic 返回 422）。
- `GET /api/distribution-stats?project_id=`：列表 + 汇总（summary）；`GET /api/distribution-stats/summary?project_id=`：单独汇总。
- `POST /api/distribution-stats/import?project_id=`：CSV 导入，**原始 body 为 text/csv**（不用 multipart）。格式：首行表头固定 `platform,episode,stat_date,plays,revenue,ad_cost`，episode 可空（=全剧），其余数值可空按 0 计；逐行校验，返回 `imported` / `skipped` 与 `skipped_details`（行号+原因+原始行），坏行不静默吞；表头不符返回 400。
- `DELETE /api/distribution-stats/{id}`：删除一条，汇总随之更新；不存在返回 404。
- ROI 口径：`ROI = (revenue - ad_cost) / ad_cost`，只用货币收入与投放成本；`ad_cost` 为 0 时 ROI 返回 `null` 并在 `roi_note` 说明无法计算，不编造。汇总同时给出 `total_plays / total_revenue / total_ad_cost` 与按集分组小计 `by_episode`，并并列生产成本对照 `cost_credits`（与 `GET /api/costs` 同口径的账本预估总额 totals.grand_total）——生产成本为 credits 预估口径，与货币收入不可直接相减，仅并列展示（见返回的 `cost_note`）。
- 前端：项目页「分发数据（人工回填）」卡含录入表单、CSV 导入入口、可删记录列表与 ROI 卡，卡上明示「人工回填数据，非平台自动抓取」；ROI 为 null 时显示「暂无投放成本，无法计算」。

## 快速开始
后端：`python -m venv .venv && .venv/bin/pip install -r requirements.txt && .venv/bin/uvicorn app.main:app --port 8000`
前端：`cd frontend && npm install && npm run dev`（:5173，/api 与 /health 已代理到 :8000）
测试：`.venv/bin/python -m pytest tests/ -q`；黄金集：启动后端后访问 `GET /api/eval`
## 开发方式
OpenSpec 先行（openspec/changes/ai-short-drama-v02），版本计划 docs/versions/README.md。
