# Muse 桥接协议（Muse Bridge）

## 这是什么

Muse 的视频生成（Muse Video）是 Muse 智能体在对话里调用的工具，**不是对外的公开 API**：
没有可供独立后端直接调用的接口、端点或密钥。所以本项目不假装接了一个 API，而是用
一套桥接协议把两边分工写死：

- **后端（本项目）**：出任务、走审批、记账本、收结果回填；
- **Muse 智能体（对话侧）**：领取已审批任务、实际调用 Muse Video 生成、把结果回传后端。

任何声称能用某个端点/密钥直接调用 Muse 视频生成的说法都不成立，不要按那种方式接入。

## 任务状态机

```
provider=muse 创建 → awaiting_agent（待审批）
  → POST /api/jobs/{id}/approve {approved:true} → approved（可被导出领取）
  → POST /api/jobs/{id}/result → completed（分镜挂 video_ref）
  → POST /api/jobs/{id}/fail {reason} → failed（写明原因，不静默失败）
  → POST /api/jobs/{id}/retry → 回到 approved，可再次导出
```

`provider=none` 的行为不变：任务直接 `prompt_only`，只出提示词任务单。

## 智能体执行协议（四步）

1. **导出清单**：`GET /api/jobs/export?provider=muse&status=approved`
   返回待生成任务：`job_id`、`shot_id`、分镜提示词、台词、时长、`720x1280`、
   角色卡引用（已锁定角色的姓名/参考图/seed）。未审批的任务不会出现在清单里。
2. **逐镜生成**：智能体按清单逐条调用 Muse Video 生成视频，提示词以清单中的
   分镜提示词为准，角色一致性靠角色卡引用锚定；生成参数按清单的时长与竖屏口径。
3. **回填结果**：每生成成功一条，立即回填
   `POST /api/jobs/{job_id}/result`，body：
   `{"result_file": "<生成文件路径或URL>", "duration_sec": <实际时长>, "note": "<备注>"}`。
   回填后任务置 `completed`，对应分镜的 `video_ref` 挂上该文件。
4. **失败回填原因**：生成失败不要跳过、不要静默——回填
   `POST /api/jobs/{job_id}/fail`，body：`{"reason": "<失败原因>"}`。
   任务置 `failed` 并保留原因；问题处理后 `POST /api/jobs/{job_id}/retry`
   回到 `approved`，可再次被导出领取。

## 成本账本口径

Muse 生成没有对外单价，本项目不编造价格：muse 任务的账本条目
`estimated_credits` 用本地预估费率（同其他 provider 的预估口径），
`actual_credits` 置 `null`，`billing` 标注 `muse_internal_unpriced`。

## 能力边界（如实记录）

- Muse Video 每次生成最多 6 个 clip；长分镜清单要分批领取、逐批回填。
- 生成是「新生成」而非帧精确动画：结果与分镜提示词/参考图是语义级对齐，
  不保证逐帧复刻首帧/尾帧；首尾帧衔接仍是提示层面的约束。
- 桥接依赖智能体在线执行：后端本身不能主动触发 Muse 生成，
  `approved` 任务在被领取前会一直等待，这是协议的预期行为，不是故障。
