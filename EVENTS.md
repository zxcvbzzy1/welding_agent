# 事件协议

前端通过两条 SSE 流得到更新：

| 流 | 接口 | 内容 |
| --- | --- | --- |
| 会话 | `GET /api/im/conversations/:id/events` | 消息、任务状态、智能体进度、计划、审批、产物 |
| 运行 | `GET /api/im/runs/:id/events?agent_id=` | 一次运行的全部细节，包括模型输出和工具调用。带 `agent_id` 时只返回这个智能体自己的事件和运行结束事件 |

两个接口都要带 `Authorization: Bearer <令牌>`。运行接口在 `Accept` 不是 `text/event-stream` 时返回 JSON 列表。

名称定义在这些地方，新增事件时要一起修改：

- 会话的业务事件：`im_server/internal/shared/event`
- 运行事件：`agent_flow/application`，在产生事件的位置直接写名称
- 哪些运行事件进入会话流：`im_server/internal/domain/task/card.go` 的 `visible`
- 前端接收哪些事件：`IM_front/src/utils/runtimeEvents.js`。没有登记的事件，浏览器收不到

## 传输

每条流按同样的顺序发送：`stream.reset`、历史事件、`stream.ready`、实时事件。

| 控制事件 | 含义 |
| --- | --- |
| `stream.reset` | 清空已有内容，后面会重新发送历史 |
| `stream.ready` | 历史已经发完，之后是实时事件。游标有效的续传也会收到 |
| `stream.checkpoint` | 有事件被过滤，只更新游标，不需要显示 |

- `id:` 是续传游标，格式为 `<代次>/<位置>`。断线后放在 `Last-Event-ID` 请求头里继续；游标失效时重新发送 `stream.reset` 和完整历史。
- 同一条事件可能收到多次，用 `event_id` 去重。
- 每 15 秒发送一次注释形式的心跳，同时重新检查令牌，令牌失效时断开连接。
- 运行流在运行结束后关闭；会话流一直保持连接。

保存方式：

- 会话事件先写入 MongoDB 的 `im_events`，再推送到 Redis Stream。没有推送成功的由后台任务补发。`task.updated` 只推送，不保存。
- 运行事件先写入 Redis，再由后台每分钟成批写入 `agent_flow` 的 `events` 集合，没有写入之前也能读到，流程见 [agent_flow 说明](agent_flow/README.md#运行事件的保存)。`llm.delta` 不保存，丢失一段不影响结果。
- 重新打开已经结束的运行时，只有保存过的事件。运行还在进行时，只补发还没有输出完的 `llm.delta`，输出完的内容以 `llm.completed` 为准。
- 浏览器不保存事件。打开页面时重新接收历史，页面内断线时用内存里的游标续传。

## 事件格式

会话事件：

| 字段 | 含义 |
| --- | --- |
| `event_id` | 事件编号，重复发送时不变 |
| `name` | 事件名称 |
| `conversation_id`、`message_id`、`run_id` | 关联的会话、用户消息和任务，没有时为空 |
| `agent_id`、`agent_name`、`execution_id` | 产生事件的智能体，以及它的哪一段执行 |
| `payload` | 事件内容，见下文 |
| `created_at` | 产生时间，Unix 秒 |

运行事件没有 `conversation_id`、`message_id` 和 `agent_name`，其余相同。智能体产生的事件，`payload` 里还有 `agent_name`、`agent_type`、`parent_agent_id` 和 `temporary`。

## 业务事件

只出现在会话流，由 `im_server` 产生。

| 名称 | 时机 | `payload` |
| --- | --- | --- |
| `conversation.created`、`conversation.updated` | 会话新建，或标题、成员、工作目录等变化 | `conversation` |
| `message.created` | 用户消息、智能体回复、智能体在运行中发来的消息、提问或子会话卡片已经保存。任务进行中发送的消息，在读到、没有送达或成为下一轮时再发一次；子会话卡片在状态变化时再发一次。内容都是最新的 | `message` |
| `message.updated` | 用户评价了智能体的回复 | `message_id`、`metadata`，评价在 `metadata.rating` |
| `message.deleted` | 用户撤回了还没有送达的消息 | `message_id` |
| `message.regenerated` | 开始重新生成，旧的回复已经删除 | `message_id`、`previous_run_id` |
| `message.action` | 对消息做了操作，例如复制、引用、展开 | `message_id`、`action` |
| `favorite.created`、`favorite.updated`、`favorite.deleted` | 收藏变化 | `favorite_id`、`favorite` |
| `file.deleted` | 附件已删除 | `file_id` |
| `run.created` | 消息已经创建任务 | `message_id`、`run` |
| `task.updated` | 任务状态或智能体卡片变化 | `task`，内容与 `GET /tasks/:id` 相同，但不含最终结果 |

## 运行事件

“会话流”一列表示是否也进入会话流。进入会话流时去掉 `arguments`，并补上 `message_id`。

### 运行和执行

| 名称 | 会话流 | 时机和 `payload` |
| --- | --- | --- |
| `workflow.started` | 是 | 运行开始 |
| `workflow.finished` | 是 | 运行完成。会话流里的这条事件在回复保存之后才发出 |
| `workflow.failed` | 是 | 运行失败或取消。`error`、`error_code`；取消时 `cancelled` 为 `true` |
| `agent.execution.started` | 是 | 一个智能体开始一段执行。`phase` 为 `execute`、`generate_plan`、`replan` 或 `summarize`，计划步骤带 `step_id` |
| `agent.execution.finished`、`agent.execution.failed`、`agent.execution.cancelled` | 是 | 这段执行结束 |
| `user.message.delivered` | 否 | 主智能体读到用户在运行中发来的一条消息。`message_id`、`text`、`source` |
| `agent.message.sent` | 否 | 主智能体在运行中给用户发了一条消息。`text`。会话流里对应 `message.created` |

### 模型和输出

| 名称 | 会话流 | 时机和 `payload` |
| --- | --- | --- |
| `llm.started`、`llm.completed` | 否 | 一次模型调用的开始和结束。`call_id`、`call_role`、`model`；结束时带 `content` |
| `llm.delta` | 否 | 正文片段，约 50 毫秒合并成一条。`call_id`、`attempt`、`delta`、`sequence` |
| `llm.call.updated` | 是 | 等待输出、重试或失败。`status`、`attempt`、`max_attempts`、`retry_delay`、`reason`，不含正文 |
| `agent.think` | 否 | 模型的思考内容。`think` |
| `agent.tool.reasoning` | 否 | 调用工具的理由。`tool_name`、`reasoning`、`arguments` |
| `agent.final` | 否 | 智能体的最终输出。`final` |

### 工具和审批

| 名称 | 会话流 | 时机和 `payload` |
| --- | --- | --- |
| `tool.called` | 否 | 开始调用工具。`tool_name`、`tool_field`、`call_id`、`arguments` |
| `tool.permitted` | 否 | 按会话设置直接执行，没有询问或拒绝。`call_id`、`reason`、`permissions` |
| `tool.succeeded`、`tool.failed` | 否 | 工具结束，或被用户拒绝。`respond`、`success` |
| `human.confirmation.requested` | 是 | 等待用户审批或回答。`confirmation_id`、`tool_name`、`status`；提问的 `kind` 为 `question` |
| `human.confirmation.resolved` | 是 | 已处理，或随任务取消而关闭。`approved`、`reason` |
| `conversation.requested`、`conversation.resolved` | 否 | 主智能体要求派发子会话、给同一组的会话发消息或查看进展，由 `im_server` 处理，不需要用户操作。`confirmation_id`、`tool_name` |

审批需要的 `arguments` 通过 `GET /api/im/runs/:id/confirmations` 读取。`tool.retrying` 前端可以接收，目前没有工具产生它。

### 计划

| 名称 | 会话流 | 时机和 `payload` |
| --- | --- | --- |
| `plan.generated`、`plan.replanned` | 是 | 计划已采用，或已调整。`plan` |
| `plan.replan.rejected` | 是 | 调整后的计划不能执行，保留原计划。`attempt`、`error` |
| `plan.step.started`、`plan.step.observed` | 是 | 步骤开始和结束。`agent_id`、`step`、`plan` |
| `plan.step.failed` | 是 | 步骤失败，每个步骤只报告一次。`agent_id`、`step_id`、`step_title`、`status_reason` |
| `plan.wave.completed` | 是 | 可以同时执行的一批步骤已完成。`completed_step_ids`、`plan` |
| `wave.completed` | 否 | 计划状态的快照，不表示真的执行了一批步骤 |
| `planner.plan.generated`、`planner.replan.reasoning`、`planner.final` | 否 | 规划智能体的原始输出：计划、调整理由和总结 |

### 上下文

| 名称 | 会话流 | 时机和 `payload` |
| --- | --- | --- |
| `context.usage.updated` | 是 | 最近一次模型调用的输入用量估算 |
| `context.compaction.started`、`context.compaction.finished`、`context.compaction.failed` | 是 | 压缩较早的工具反馈 |

最新的用量也可以通过 `GET /api/im/runs/:id/context-usage` 读取。事件里没有上下文原文，原文通过 `GET /api/im/runs/:id/context?agent_id=` 读取。

### 产物

都进入会话流。`payload` 有 `artifact_type`、`artifact` 和 `ref`。

`ref` 是产物的编号。智能体在回答里写 `{{artifact:编号}}`，`im_server` 保存回答时在这个位置放上产物，所以回复的 `content_parts` 里文字和产物按顺序交替排列。没有引用的产物排在最后，`metadata.unplaced` 为 `true`，前端把它们折叠成一行。

| 名称 | `artifact` 的主要内容 |
| --- | --- |
| `artifacts.message` | `title`、`content` |
| `artifacts.image` | `title`、`url`、`alt` |
| `artifacts.diff` | `before`、`after`、`file_path`，`metadata.edit_id` 用于应用修改 |
| `artifacts.document` | `content`、`format`、`editable`，`metadata.file_path` 是对应的文件 |
| `artifacts.web` | `url` 或 `html` |
| `artifacts.deploy` | `deployment_id`、`url`、`port`、`status`、`error` |
| `artifacts.point_cloud` | `title`、`url`、`source_label`。保存了副本的点云有 `point_cloud_id`，`url` 是 `/api/im/point-clouds/:id` |
| `artifacts.robot_simulation` | `title`、`simulation_id`、`url`（`/api/im/robot-simulations/:id`）、`summary`。关节数据不在事件里 |
