# storyboard
## ADDED Requirements
### Requirement: storyboard
系统 SHALL 把剧本拆为分镜（景别/画面提示词/台词/时长），提示词 MUST 注入角色卡描述保一致性。
#### Scenario: 基本流程
- **WHEN** 调用对应 API
- **THEN** 输入剧本返回镜头列表，每镜含 prompt 与 duration_sec。
