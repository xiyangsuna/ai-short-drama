# generation-jobs
## ADDED Requirements
### Requirement: generation-jobs
系统 SHALL 以任务单管理生图/生视频/TTS，provider=none 时 MUST 只产出提示词任务单并标注未生成，付费生成 MUST 逐条审批。
#### Scenario: 基本流程
- **WHEN** 调用对应 API
- **THEN** 创建任务返回 status=pending_approval 或 queued，provider 字段可见。
