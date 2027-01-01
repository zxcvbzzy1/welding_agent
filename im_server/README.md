# im_server

聊天业务的 Go 服务，前端唯一访问的后端。负责登录、会话、消息、任务、附件、收藏和事件推送；智能体、知识库、记忆、技能、工作目录和部署通过 gRPC 交给 `agent_flow`。

## 启动

先启动 MongoDB、Redis 和 `agent_flow`，配置文件的准备见[根目录说明](../README.md#启动)。

```bash
cd im_server
go run ./cmd/im-server -config ../config/im_server.yaml
curl http://127.0.0.1:8010/health
```

`/health` 会检查 MongoDB、Redis 和 `agent_flow`，任何一个不可用就返回 503。可以在同一台机器运行多个进程，后台任务用 Redis 租约分配；分开部署时要共用附件目录。

## 代码组织

```text
cmd → api、worker → flow → domain → infra/interfaces ← infra 的各个实现
```

| 目录 | 职责 | 可以导入 |
| --- | --- | --- |
| `cmd/im-server` | 创建全部对象，通过构造函数传入；启动和退出 | 全部 |
| `internal/api` | HTTP、SSE、鉴权、错误转换 | `flow`、`domain`、gin |
| `internal/worker` | 跟踪运行中的任务，定时重试 | `infra/interfaces` |
| `internal/flow` | 跨业务的流程，决定步骤的顺序和失败后的退回 | `domain`、`kernel` |
| `internal/domain/<业务>` | 模型、业务规则和业务服务 | `domain`、`infra/interfaces`、`kernel` |
| `internal/domain` | 流程上下文 `Ctx` | 只有公共类型 |
| `internal/plugins` | 可扩展的能力 | `domain`、`infra/interfaces`、`kernel` |
| `internal/kernel` | 插件的登记和查找 | `domain` 的 `Ctx` |
| `internal/infra/interfaces` | 统一的基础设施接口和存取的数据格式 | 只有公共类型 |
| `internal/infra/<实现>` | `mongo`、`redis`、`agentflow`、`storage`、`security` | `infra/interfaces`、第三方客户端 |

`internal/shared` 是公共类型（错误、事件、时间、编号），各层都可以用。`internal/infra/fake` 是内存实现，只给测试使用。以上规则由 `golangci-lint` 的 `depguard` 检查。

### 业务

| 目录 | 内容 |
| --- | --- |
| `identity` | 注册、登录和令牌 |
| `chat` | 会话、消息、对回复的评价、收藏 |
| `task` | 启动、取消和跟踪任务，智能体卡片，导出训练数据 |
| `asset` | 附件、上传的产物和打包下载 |
| `agent` | 智能体、知识库、技能、部署、工作目录、记忆和模型性能，数据都在 `agent_flow` |
| `notification` | 事件的保存、推送和补发 |

业务之间不互相导入。只涉及一个业务的请求，`api` 直接调用这个业务；涉及多个业务的请求走 `flow`。

### 流程上下文

`domain.Ctx` 是一个结构体，字段固定，按业务分组：`c.Chat`、`c.Task`、`c.Asset`、`c.Agent`。每组只由对应的业务写入，其他业务直接读取，例如 `task` 读 `c.Chat.Message.Text()`。写入方由 `internal/domain/owner_test.go` 检查，所以 `Ctx` 类型的变量统一命名为 `c`。

增加跨业务的数据时，在 `ctx_data.go` 对应的分组里加字段。

### 消息队列

一个会话同时只执行一个任务。改变会话任务的操作（发送、重新生成、撤回、任务结束）用 `Leases` 依次执行，见 `internal/flow/queue.go`。

- 任务进行中发送的消息保存为 `queued`，`run_id` 是能读到它的任务，再交给 `agent_flow`。交不出去时留在队列里，任务启动、重新连接和每分钟的检查会再试。
- 收到 `user.message.delivered` 后变成 `delivered`，时间改为读到的时间。任务结束时，还有消息没读到或事件流中途断开过的，再用完整的事件核对一次。
- 收到 `agent.message.sent` 时，把智能体发给用户的话保存成一条消息，`metadata.source` 是 `agent_message`，`reply_to` 是它答复的那条。它和最终回复（`agent_reply`）分开保存，重新生成时一起删除，见 `internal/domain/chat/progress.go`。
- 任务完成时还没有读到的，第一条启动下一轮，其余排进它的队列；任务失败或取消时变成 `undelivered`，不进入历史，子会话的结果除外。
- 正在取消时发送的消息不属于任何任务（`run_id` 为空），任务结束后成为下一轮。
- 重新生成会保留 `delivered` 的消息，和原来的问题一起发给新任务。

### 回答里的产物

`internal/domain/chat/compose.go` 的 `Compose` 把智能体写的文字和产物排成消息内容，最终回复和智能体在运行中发来的消息都用它，运行中只能引用到目前为止的产物。规则：

- 引用 `{{artifact:编号}}` 单独一行时，产物放在这个位置。写在句子或表格里时，原处显示标题，产物放在这一段后面。
- 代码块里的引用保持原样，找不到的编号直接去掉。同一个产物只放一次，再次引用时显示标题。
- 最终回复里没有引用的产物排在最后，并标记 `metadata.unplaced`。在运行中的消息里已经出现过的不再列出。

### 插件

| 插件 | 能力 | 关闭以后 |
| --- | --- | --- |
| `content` | 代码和 diff 内容 | 不能发送这两种内容 |
| `artifact` | 产物的展示和打包，包括点云和机械臂仿真 | 回复里没有产物，打包时都存成文字文件 |
| `mode` | plan 执行方式 | 只剩 react |
| `question` | 智能体的提问和回答 | 不能回答提问 |
| `creation` | 确认智能体提出的创建方案 | 不能通过对话创建智能体 |
| `favorite` | 把启用的收藏发给智能体 | 收藏仍可管理，但不会发给智能体 |

在 `config/im_server.yaml` 的 `plugins.disabled` 里填写名称可以关闭插件，默认全部启用。

新增能力时，在 `internal/plugins` 写一个实现，在 `Register` 里登记到对应的扩展点，再加到 `Builtin`。

## 数据

- MongoDB 的 `im_*` 集合只由本服务写入。令牌只保存 SHA-256 摘要，密码使用 Argon2id。
- 附件和上传的产物保存在 `storage.root`，按编号存放。启动任务前，再把 `agent_flow` 缺少的附件传过去。
- 知识库的资料边接收边转给 `agent_flow`，本服务不保存。会话只保存可以查哪些知识库（`knowledge`），以前的会话没有这一项，按全部处理。
- 事件先写 MongoDB，再推送到 Redis Stream；没有推送成功的由后台补发。见 [EVENTS.md](../EVENTS.md)。
- 删除会话时先标记，再逐项清理消息、附件、运行、记忆和工作目录，失败由后台重试。用户自己填写的本机目录只解除关联，不删除文件。

任务和回复使用由任务编号推导的固定编号，重复执行不会产生重复的消息。

## 子会话

主智能体可以派发子会话。来源会话和它派发的子会话是一组，组里的智能体可以互相发消息、查看进展，不能操作其他会话。流程在 `internal/flow/dispatch.go`，发送方和送回的规则在 `internal/domain/chat/peer.go`：

- 跟踪任务时发现派发请求，就创建会话、保存卡片并启动任务，再把结果写回 `agent_flow`。编号由请求推导，重试不会重复创建。
- 用户在“创建智能体”的卡片上确认后，同时创建的会话也是子会话，第一条消息由主智能体交代，处理方式相同。只有当前会话自己是子会话时，创建的才是普通会话。
- 会话打开完全访问时，创建智能体的方案不等用户确认，由 `createUnattended` 直接创建。方案有问题时卡片留给用户处理。子会话里要同时开新会话时仍然先确认，避免会话在没有人确认时一直增加。
- 子会话和来源会话共用工作目录，创建时复制来源会话的权限，不继承聊天历史和收藏。
- 主智能体发给子会话的消息来源是 `lead_agent`，子会话发给来源会话或其他子会话的是 `peer_agent`。对方空闲时启动任务，有任务在进行时进入[消息队列](#消息队列)。
- 处理这条消息的任务完成或失败后，结果作为 `conversation_result` 消息送回发送方。发送时设置了 `notify_only` 的不送回；用户自己发起的任务，以及被取消的任务，只更新卡片。
- 送回的结果不会再引起答复。子会话提问后得到答复、继续完成的，结果送给提问之前交代任务的会话，所以主智能体总能收到最终结果。
- 每个会话最多同时执行 5 个子会话。
- 用户没有在组里的任何一个会话发消息时，每个会话最多连续收到 20 条智能体发来的消息，避免互相唤醒停不下来。超过以后不能再发，结果只保存，在对方下一次执行时看到。用户停止了某个会话的任务时，子会话不能给它发消息，结果也只保存。
- 删除来源会话后，子会话变成普通会话。共用的目录在最后一个使用它的会话删除时才清理。

## 错误

| HTTP | 含义 |
| --- | --- |
| 400 | 参数错误 |
| 410 | 文件已经删除 |
| 401 | 没有令牌或令牌失效 |
| 404 | 不存在，或不属于当前用户 |
| 409 | 状态冲突，例如任务正在运行、文件已被修改 |
| 413 | 上传内容超过限制 |
| 503、504 | `agent_flow` 或数据库不可用、超时 |

## 检查

```bash
gofmt -l . && golangci-lint run ./... && go test -race ./...
```

`cmd/im-server`、`internal/infra/mongo` 和 `internal/infra/redis` 的集成测试需要临时的 MongoDB 和 Redis，用 `IM_TEST_MONGO_URL`、`IM_TEST_REDIS_URL` 指定，没有设置时跳过。测试会新建 `im_server_test_*` 和 `im_store_test_*` 库，结束后删除。不要指向正在使用的库。
