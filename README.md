# AI短剧 · 短视频 · 漫剧工坊
一句话：一条流水线做 AI 短剧、AI 短视频、AI 漫剧——选题→剧本→分镜→生图→生视频→配音→字幕→成片，模型可插拔、角色一致性锁定、成本可算。
在线/本地：docker compose up --build 后打开 http://localhost:5173（前端）/ http://localhost:8000/health（后端）
## 架构
React+Vite+TS → FastAPI → PostgreSQL + Milvus + ffmpeg；LLM/生图/生视频/TTS 均为 provider 薄适配，Key 走环境变量。
## 诚实边界
v0.1.0 无 Key 时 engine=rule 模板降级、video_provider=none 只出提示词任务单，不假装成片；真实生成待 Key 实测。生成内容标注 AI 生成。
## 快速开始
make setup && make run   # 后端 :8000
make frontend            # 前端 :5173
make check               # ruff+pytest
make eval                # 黄金集
## 开发方式
OpenSpec 先行（openspec/changes/ai-short-drama-mvp），vibe coding 组件见 docs/vibe-coding.md，版本计划 docs/versions/README.md。
