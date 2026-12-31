# ai-short-drama v0.2 任务清单

- [x] 1. SQLite 数据层（六表 + character_versions）与项目 API 落库
- [x] 2. 角色卡 CRUD + 锁定/解锁 + 版本留痕（锁定后改/删返回 409）
- [x] 3. 分镜拆解：台词切镜、四项校验、首尾帧衔接、720x1280 口径统一（含 docs/versions 中 1280x720 旧口径修正）
- [x] 4. 剧本双轨：LLM（OpenAI 兼容）接入 + rule 降级与 engine/note 标注
- [x] 5. 成本账本：每镜两档预估落库 + 项目汇总接口
- [x] 6. 任务逐条审批流（provider=none 时 prompt_only）
- [x] 7. 黄金集升级：结构完整度 + 分镜四项规则 + 口径校验（20 例）
- [x] 8. 前端工作台：角色卡管理 / 分镜表可编辑 / 任务与账本面板
- [x] 9. pytest 覆盖数据层、角色卡、分镜、账本、降级、审批（本地实测 14 passed）
- [x] 10. 前端本地构建验证（tsc + vite build 通过）
- [x] 13. G1 整集拼接导出：SRT 生成/下载、TTS 三路抽象（muse 桥接/本地探测/none 降级标注）、FFmpeg 拼接（缺镜拒拼）、导出入库与下载；G1 E2E 实测通过（25.0s/720x1280/软字幕/audio=none，素材复用已标注）
- [x] 14. 成本口径：废片率 + 成品分钟成本（含废片）+ unit_estimate + 前端按钮标价
- [x] 15. G2 分发包：封面帧/AI 标识/抖音口径 metadata.json/合规自检清单
- [x] 16. G3 样片阶段门：production_stage + 前 3 集限制 + 切换留痕
- [x] 17. G4 模板起项：3 个题材模板包 + 一键骨架（含开头铺垫场，engine=template 标注）
- [x] 18. G5 批量生成 + 多 take：batch_id 批量建任务、take 列表与选定
- [ ] 11. LLM 真实调用实测（待用户提供 LLM_API_KEY）
- [ ] 12. 生图/生视频 provider 真实调用（v0.3 范围，本轮不做）
