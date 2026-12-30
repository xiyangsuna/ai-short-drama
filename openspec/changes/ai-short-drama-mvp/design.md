# Design
## 架构
React+Vite+TS → FastAPI → PostgreSQL（业务）+ Milvus（角色/素材向量）+ ffmpeg（剪辑）。
## 借用决策（铁律）
| 能力 | 借用 | 许可证/说明 |
|---|---|---|
| 规格 | OpenSpec @fission-ai/openspec | MIT，validate --strict |
| 后端 | FastAPI | MIT |
| 向量 | Milvus + pgvector 备选 | Apache-2.0 / PostgreSQL License |
| 剪辑 | ffmpeg | LGPL，外部进程调用 |
| 生视频 | Kling/Runway/Pika 官方 API 薄适配 | 各平台条款，Key 走环境变量 |
## 降级链
LLM: llm > rule 模板；生成: provider > none（只出提示词与任务单，不假装成片）。
## 角色一致性
角色卡锁定外貌/服装/音色/seed，分镜提示词自动注入角色描述。
