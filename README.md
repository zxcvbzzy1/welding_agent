# AgentHub 焊接版

在 [AgentHub](https://github.com/zxcvbzzy1/agent_hub) 的基础上增加了焊接用的工具和页面，其余部分相同，见[焊接功能](#焊接功能)。

AgentHub 是一个以聊天为入口的多智能体协作平台。用户在会话里发送任务，新会话默认由内置的 AgentHub 助手接收，它可以按需要新建智能体和会话，创建前先由用户确认。主智能体（接收消息的智能体）自己判断是直接完成，还是请其他智能体一起做。支持网页、文档、代码修改和部署等产物，执行过程可以随时查看、审批和取消。

项目由三部分组成：

| 目录 | 语言 | 职责 |
| --- | --- | --- |
| `IM_front/` | Vue 3 | 聊天工作台，智能体、知识库、技能、工具和记忆的管理页面，模型性能页面 |
| `im_server/` | Go | 登录、会话、消息、任务、附件、收藏和事件推送，是前端唯一访问的后端 |
| `agent_flow/` | Python | 智能体的执行：推理、工具、计划、知识库、长期记忆、工作目录和部署，只提供 gRPC 接口 |

`im_backend/` 是重构前的 Python 后端，保留到新版本验收通过，只作对照，在这个版本里不能运行。需要看旧行为时使用标签 `pre-go-refactor`。

[视频演示地址](https://my.feishu.cn/file/A9mCbC95BoCs5HxkDyTc9U4Hn6c)

## 启动

需要：

- Go 1.27 或更新版本
- Python 3.11 或更新版本
- Node.js `^20.19.0 || >=22.12.0`
- MongoDB
- Redis 6.2 或更新版本，开启 AOF（`appendonly yes`），淘汰策略为 `noeviction`。还没有写入 MongoDB 的运行事件（最多约 1 分钟）和未完成的记忆批次只在 Redis 里，不能当作可以清空的缓存

以下命令都在仓库根目录执行。

**1. 填写配置**

```bash
cp config/agent_flow.example.yaml config/agent_flow.yaml
cp config/im_server.example.yaml config/im_server.yaml
openssl rand -hex 32    # 生成服务令牌，填进两个文件，必须相同
```

`config/agent_flow.yaml` 必须填写 `grpc.token`、`redis.url` 和模型的 `api_key`，`config/im_server.yaml` 必须填写 `agent_flow.token` 和 `redis.url`。知识库默认只用关键词检索，填写 `knowledge.embedding` 后同时使用向量，见 [agent_flow/README.md](agent_flow/README.md#知识库)。配置里的相对路径以配置文件所在的目录为准。不再使用 `.env`。

**2. 启动 agent_flow**

```bash
python3 -m venv agent_flow/.venv
agent_flow/.venv/bin/pip install -r agent_flow/requirements.txt
cd agent_flow && .venv/bin/python -m bootstrap.main
```

**3. 启动 im_server**，另开一个终端

```bash
cd im_server && go run ./cmd/im-server -config ../config/im_server.yaml
```

**4. 启动前端**，再开一个终端

```bash
cd IM_front && npm install && npm run dev
```

打开 `http://localhost:8000`。检查两个后端是否正常：

```bash
curl http://127.0.0.1:8010/health
```

返回里的 `mongo`、`redis`、`agent_flow` 都应该正常。

`agent_flow` 只能运行一个进程，`im_server` 可以运行多个。

## 架构

```text
浏览器 ──HTTP / SSE──> im_server（Go）──gRPC──> agent_flow（Python）
                          │                        │
                    im_* 集合、附件          智能体、运行、知识库、记忆、工作目录
```

- 每份数据只有一个写入方。两个服务使用不同的 MongoDB 数据库和 Redis 键前缀，不访问对方的数据库和磁盘，需要时走 RPC。
- `im_server` 单向调用 `agent_flow`，Python 不回调 Go。
- 契约在 `proto/agentflow/v1/`，两种语言的代码都从这里生成。
- 除注册、登录和 `/health` 外，所有接口都要带 `Authorization: Bearer <令牌>`，SSE 和下载也一样。gRPC 也要带服务令牌。

### im_server

```text
im_server/
├── cmd/im-server/         # 读配置、创建并连接全部对象、启动、优雅退出
└── internal/
    ├── api/               # HTTP 和 SSE 接口
    ├── worker/            # 后台任务
    ├── flow/              # 跨业务的流程
    ├── domain/            # 业务：identity、chat、task、asset、agent、notification，以及流程上下文 ctx
    ├── plugins/           # 可扩展的能力
    ├── kernel/            # 插件的登记和查找
    ├── infra/
    │   ├── interfaces/    # 统一的基础设施接口，domain 只调用这里
    │   └── …              # 接口的实现：agentflow、mongo、redis、storage、security
    ├── shared/            # 错误、事件、时间等公共类型
    └── config/            # YAML 配置
```

详见 [im_server/README.md](im_server/README.md)。

### agent_flow

```text
agent_flow/
├── domain/                # 智能体、计划、上下文、知识库、记忆、技能的规则
├── application/           # 应用服务；外部能力的接口在 ports/
├── infra/                 # 接口的实现：模型、工具、存储、Redis、监控
├── rpc/                   # gRPC 接口
├── bootstrap/             # 配置和装配
└── gen/                   # 从 proto/ 生成的代码
```

详见 [agent_flow/README.md](agent_flow/README.md)。

### 其他目录

| 目录 | 内容 |
| --- | --- |
| `proto/` | gRPC 契约 |
| `config/` | 示例配置，真实配置不提交 |
| `scripts/` | 生成代码、检查分层和文件大小 |
| `tests/contract/` | 通过 HTTP 验证整套后端的契约用例 |
| `camera_serve/` | 相机微服务，单独部署在连接相机的机器上，见 [camera_serve/README.md](camera_serve/README.md) |
| `urdf/` | FAIRINO FR5 的模型，前端构建时使用 |
| `deploy/` | nginx 示例和 Langfuse 的 Helm 配置 |
| `docs/` | [代码组织规范](docs/代码组织规范.md) |

## 焊接功能

| 功能 | 入口 | 依赖 |
| --- | --- | --- |
| 从 CAD 网格规划焊缝轨迹 | 工具 `cad_welding_path` | 无，在本机计算 |
| 从点云提取焊缝 | 工具 `point_cloud_weld_seams` | 焊接计算服务 |
| 仿真机械臂轨迹 | 工具 `robot_simulate_trajectory`，结果是会话里的仿真卡片 | 焊接计算服务 |
| 拍摄图片、深度图和点云 | 工具 `camera_capture_*`，以及“相机”页面 | 相机微服务 `camera_serve/` |
| 读取机械臂位姿、控制运动 | 工具 `robot_get_current_pose`、`robot_move_to`、`robot_move_by`、`robot_move_seam` | FAIRINO SDK，放在仓库根目录的 `fr_robot/` |
| 展示点云 | 工具 `inline_artifact` | 无 |
| 查看机械臂模型 | “机械臂”页面，只展示，不连接设备 | 无 |

地址都在 `config/agent_flow.yaml` 的 `welding` 一节填写，不再使用环境变量。设备没有连接时服务仍然可以启动，只有调用相应的工具时才报错。

**机械臂真实运动每次都要用户确认。** 完全访问、工具白名单和“本会话都允许”对 `robot_move_to`、`robot_move_by` 和 `robot_move_seam` 都不起作用。读取位姿、仿真和 `robot_move_seam` 的预览（`dry_run`，默认）不控制机械臂，不用确认。

工具的说明见 [agent_flow/README.md](agent_flow/README.md#焊接工具)。

## 一条消息怎么执行

1. 前端调用 `POST /api/im/conversations/:id/tasks`。`im_server` 保存消息，创建一个任务。
2. 后台任务把附件和历史交给 `agent_flow`，启动一次运行。
3. 主智能体执行。需要时用 `delegate_agent` 工具请其他智能体参与，可以并行。
4. `im_server` 跟踪运行的事件，更新任务状态和智能体卡片，结束时把最终结果保存成一条回复。

| 用户怎么发 | 谁来执行 |
| --- | --- |
| 不 @ 任何智能体 | 会话的主智能体，自己决定是否请别人 |
| @ 一个智能体 | 这条消息由它担任主智能体 |
| @ 多个智能体 | 主智能体不变，但必须请到这些智能体 |
| 选择计划模式 | 规划智能体先列出步骤，再分给其他智能体执行 |

请到其他智能体时，界面才显示智能体卡片。点击卡片可以查看它自己的流程。取消任务时，参与的智能体一起停止。

### 任务进行中发消息

一个会话同时只执行一个任务。任务进行中发送的消息先排队，显示在输入框上方，读到之前可以撤回：

| 情况 | 结果 |
| --- | --- |
| 智能体还在工作 | 主智能体完成当前这一步后，在下一次调用模型之前读取，多条按发送的顺序 |
| 正在等审批或回答 | 处理完以后再读取。新消息不会当作审批或回答 |
| 计划模式 | 规划智能体在一批步骤完成后读取，由它决定要不要调整计划 |
| 回答已经写完 | 先保存回复，再自动开始下一轮 |
| 任务失败或被停止 | 标为“未送达”，不会自动发送，可以重新发送或删除 |

被请来的智能体读不到这些消息，由主智能体转告。

主智能体读到后可以马上在对话里答复，然后继续工作，不用等任务完成。答复引用你的那条消息，任务停止或失败后仍然保留。

### 派发子会话

主智能体可以把任务派发到新的会话，不需要确认。子会话在后台并行执行，在边栏里显示在来源会话下面，用户和主智能体都可以继续在里面发消息。完成后结果送回来源会话：有任务在进行时排队读取，空闲时自动开始下一轮。来源会话和它的子会话还可以互相提问、通知和查看进展，答复自动送回提问的会话。细节见 [im_server](im_server/README.md#子会话)。

`agent_flow` 暂时不可用时，新任务会等待并重试启动，1 分钟后仍不可用就标为失败。`im_server` 重启后会从上次的位置继续跟踪；`agent_flow` 异常退出时，正在执行的任务会在 3 分钟左右标为失败，不会自动重跑。

## 接口

前缀是 `/api/im`。

| 分组 | 接口 |
| --- | --- |
| 登录 | `POST /auth/register`、`/auth/login`、`/auth/logout`，`GET /auth/me` |
| 会话 | `/conversations` 增删改查，`/conversations/:id/events`（SSE）、`/messages`、`/tasks`、`/workspace`、`/permissions`（完全访问、工具名单，查看和撤销允许过的操作） |
| 任务 | `GET /tasks/active`、`GET /tasks/:id`、`POST /tasks/:id/cancel` |
| 运行 | `/runs/:id/events?agent_id=`（JSON 或 SSE）、`/context-usage`、`/confirmations`（`/:confirmation_id/create` 确认创建方案）、`/edits`、`/files` |
| 智能体 | `/agents` 增删改查，`/agents/:id/tool-config`、`/agents/:id/context-layout`，`/contexts`、`/tools` |
| 知识库 | `/knowledge-bases` 增删改查，`/:id/search`，`/:id/documents`（上传、删除、`/retry`、`/chunks`、`/download`） |
| 文件和产物 | `/files`、`/artifacts`、`/deployments`，`GET /point-clouds/:id`、`GET /robot-simulations/:id` |
| 消息 | `POST /conversations/:id/tasks` 发送消息，有任务在进行时返回 `queued: true`；`POST /messages/:id/withdraw` 撤回还没有送达的消息 |
| 评价和训练数据 | `PUT /messages/:id/rating`，`POST /training-exports/preview`、`POST /training-exports`（下载 ZIP），见 [导出训练数据](agent_flow/README.md#导出训练数据) |
| 其他 | `/favorites`、`/skills`、`/memory/*`、`/activity`，`/model-performance?range=`（`24h`、`7d`、`30d`） |

事件名称和内容见 [EVENTS.md](EVENTS.md)。限制：单个附件 100 MiB，一条消息最多 10 个附件；目录导入单个文件 20 MiB，合计 200 MiB，最多 5000 个文件；知识库资料每份 50 MiB，每个用户最多 10000 段。

## 测试

```bash
# Go
cd im_server && golangci-lint run ./... && go test -race ./...

# Python
agent_flow/.venv/bin/pip install -r agent_flow/requirements-dev.txt
PYTHON=$PWD/agent_flow/.venv/bin/python bash scripts/check-agent-flow.sh
cd agent_flow && .venv/bin/python -m pytest -q

# 前端
cd IM_front && npm run lint && npm test && npm run build
```

测试使用假模型，不需要密钥。整套后端的验证方式见 [tests/contract/README.md](tests/contract/README.md)。测试只能连接临时的 MongoDB 和 Redis，不要连接正在使用的库。

## 部署

- 前端构建后由 nginx 提供，`/api/` 转发到 `im_server`，示例见 [deploy/nginx.im.conf.example](deploy/nginx.im.conf.example)。
- 两个服务不在同一台机器时，必须给 gRPC 配置证书：`grpc.tls_cert`、`grpc.tls_key` 和 `agent_flow.tls_ca`。
- 智能体部署出来的网页运行在 `agent_flow` 所在机器的 8200–8399 端口，没有登录校验，知道地址的人都能打开。
- `env: prod` 时，Langfuse 只上报元数据。
- 两个服务的 `redis.key_prefix` 可以自己取名，不随 `env` 变化。多套部署共用一个 Redis 库时，每套、每个服务的前缀都不能相同，例如生产环境用 `agenthub-prod:im` 和 `agenthub-prod:flow`。
- 监控使用自己部署的 Langfuse，配置在 `deploy/langfuse/`。`langfuse.base_url` 留空时不上报。

## 安全

- bash 的高危命令默认需要用户确认。智能体的创建人可以改成直接拒绝。用户也可以选择在整个会话里允许，之后同名的命令不再询问，不限工作目录。打开“完全访问”后，除了设为“每次审批”的工具和机械臂真实运动，全部直接执行，主智能体创建智能体和会话也不再确认，见 [agent_flow/README.md](agent_flow/README.md#工具审批)。
- 工具命令以 `agent_flow` 进程的系统用户运行，没有沙箱。不要用高权限账号启动它。
- 只有 `workspace.allowed_roots` 里的本机目录可以被用户选作工作目录，默认一个都不允许。

<!-- @agent\_flow/domain/memory/  在这个文件夹里增加长期记忆模块，作为该文件夹里的一个单独的文件夹，这个长期记忆主要是与文件系统交互，在@agent\_flow/文件夹下创建store文件夹用于存储长期记忆文件。长期记忆分为3层架构L1,L2,L3。其中L3为底层原始数据，以md形式存内容;L2为存储在mongodb数据库里的集合结构，结构包含块ID，文件来源ID，文件路径，开始行数，结束行数，总token数，块内容等元属性， -->

<!-- [memory](/Users/zxcvbzzy1/Desktop/项目/AgentHub/agent_flow/domain/memory/)  在这个文件夹里增加长期记忆模块，作为该文件夹里的一个单独的文件夹，这个长期记忆主要是与文件系统交互，在 @agent_flow/ 文件夹下创建store文件夹用于存储长期记忆原始文件（按用户-房间-会话级别）。长期记忆分为3层架构L1,L2,L3。其中L3为底层原始数据，以md形式存内容;L2为存储在mongodb数据库里的集合结构，结构包含块ID，文件来源ID，文件路径，开始行数，结束行数，总token数，块内容，使用次数，标签等元属性，L1则为注入进智能体上下文的格式，类似 [providers.py](/Users/zxcvbzzy1/Desktop/项目/AgentHub/agent_flow/domain/context/providers.py) ,其中L2的记忆json结构设计，要支持更新，删除，过期，聚合等操作。长期记忆的来源为每次run的结果，用户问题与回答，以及run轨迹关联的think内容。如果有更好的设计向我确认，如果有需要清楚的设计边界像我确认，目前写业务主干代码，不用考虑极端测试场景。 -->
