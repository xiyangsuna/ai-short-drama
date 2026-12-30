# AGENTS.md — AI短剧工坊 开发规则（最高规则）
任何 AI 编码工具（Muse / Codex / Cursor / Qoder 等）工作前必须先读本文件。
## 1. OpenSpec 铁律
- 功能先写 OpenSpec change：openspec/changes/<id>/ 含 proposal/design/tasks + specs/<capability>/spec.md
- `npx -y @fission-ai/openspec@latest validate <id> --strict` 通过后才写代码，按 tasks.md 勾选。
- 规格与代码同轮更新，滞后=未完成。
## 2. 产品红线
- 零 mock 冒充真实：无模型 Key 时走模板/规则降级并标注 engine=rule|llm、provider=none，绝不假装已生成视频。
- 生成内容必须标注 AI 生成；发布/付费生成逐条审批，动钱必确认。
- 角色一致性优先：角色卡（外貌/服装/音色/种子）锁定后跨集复用，变更留痕。
- 密钥只从环境变量读（.env.example），不进代码/文档/提交。
## 3. 借用铁律
GitHub/官方成熟实现直接集成，先查许可证/活跃度/契合度；自研只写薄适配层，决策写 design.md。
## 4. 工程规范
- 原栈：React+Vite+TS 前端、Python3.12+FastAPI 后端、PostgreSQL、Milvus（素材/角色向量检索）；ffmpeg 剪辑拼接重编码 1280x720+faststart。
- ruff lint+format（make check）；pytest 改动模块+冒烟；最小化改动；频繁小步提交；README 只写实测数字。
- 前端白底、流水线进度可见（剧本→分镜→生图→生视频→配音→字幕→成片）。
## 5. 验证
make check / make run / make eval
npx -y @fission-ai/openspec@latest validate ai-short-drama-mvp --strict
