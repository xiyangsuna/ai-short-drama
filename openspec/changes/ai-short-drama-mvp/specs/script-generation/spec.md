# script-generation
## ADDED Requirements
### Requirement: script-generation
系统 SHALL 生成结构化剧本（钩子/冲突/反转/结尾钩子），无 LLM Key 时 MUST 降级模板并标注 engine=rule。
#### Scenario: 基本流程
- **WHEN** 调用对应 API
- **THEN** 给定题材与集数，返回每集场次与台词，engine 字段可见。
