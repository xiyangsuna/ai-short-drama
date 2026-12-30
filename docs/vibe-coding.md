# Vibe Coding 组件清单
| 组件 | 位置 | 用途 |
|---|---|---|
| 项目规则 | AGENTS.md / CLAUDE.md / .cursor/rules/ | AI 工具统一约束 |
| OpenSpec | openspec/ + .agents/skills/openspec* | 规格先行 validate --strict |
| 项目 skills | .agents/skills/drama-dev、drama-eval | 开发/评测流程 |
| 外部 skills | .agents/skills/ P0 精选9个（见 skills-lock.json） | 调试/TDD/FastAPI/PG/测试 |
| MCP | .mcp.json filesystem/memory | 工具接入，密钥走环境变量 |
| Hooks | .githooks/pre-commit、.claude/settings.json | 提交前 make check |
| Lint/测试/CI | pyproject ruff、tests pytest、.github/workflows/ci.yml | 质量门 |
| 部署 | Dockerfile、docker-compose.yml | frontend+api+pg+milvus+etcd+minio |
| 环境 | .env.example、.editorconfig、Makefile | 一键 setup/run/check |
启用 hooks：git config core.hooksPath .githooks
冲突优先级：AGENTS.md 最高。
