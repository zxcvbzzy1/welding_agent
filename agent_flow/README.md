# agent_flow

AgentHub 的智能体服务。负责智能体的定义、执行、工具、计划、知识库、长期记忆、技能、工作目录和部署，只提供 gRPC 接口，唯一的调用方是 `im_server`。

## 启动

需要 Python 3.11 以上、MongoDB 和 Redis。配置文件的准备见[根目录说明](../README.md#启动)。

```bash
cd agent_flow
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m bootstrap.main --config ../config/agent_flow.yaml
```

- `--config` 默认是仓库的 `config/agent_flow.yaml`。写错字段名或缺少必填项时拒绝启动，并说明是哪一项。
- 只能运行一个进程：运行中的任务和部署信息在进程内存里。
- 停止时会取消正在执行的任务，并停止部署的网页和服务。
- 健康检查使用 gRPC 标准健康检查。

## 代码组织

依赖只能指向内层，由 `import-linter` 检查：

| 层 | 目录 | 职责 | 可以导入 |
| --- | --- | --- | --- |
| 领域 | `domain/` | 智能体、计划、上下文、知识库、记忆、技能、工具、提问的规则 | 标准库、pydantic |
| 应用 | `application/` | 业务流程。需要的外部能力在 `ports/` 声明为接口 | `domain` |
| 基础设施 | `infra/` | 实现接口：模型、工具、MongoDB、Redis、文件、监控 | `domain`、`application/ports`、第三方库 |
| 入口 | `rpc/` | gRPC 接口、令牌检查、错误转换 | `application`、`gen` |
| 装配 | `bootstrap/` | 读取配置，创建全部对象并连接 | 所有层 |

`domain/` 里 `agent`、`context`、`knowledge`、`memory`、`skill`、`tool` 互不导入。它们共用的信息放在 `domain/ctx.py` 的 `Ctx`，每个智能体在一次运行里一份，变量统一命名为 `c`。每组数据只由一处写入，其他地方只读：

| 数据 | 内容 | 写入方 |
| --- | --- | --- |
| `c.run` | 运行编号、工作目录、用户、可以查的知识库。所有智能体共用，创建后不变 | `application/runs/` |
| `c.material` | 固定上下文、长期记忆正文、可以请的智能体、同一组的其他会话。临时智能体没有 | `application/execution/` |
| `c.task` | 这一轮的问题、结果、工具调用次数和失败次数 | `domain/agent/agent.py` |
| `c.plan` | 计划、执行者状态和当前步骤，只有编排者有 | `domain/agent/plan/` |

各组数据在 `domain/ctx_data.py` 定义，都不能修改，更新时整组替换，例如 `self.ctx.task = replace(self.ctx.task, final=text)`。增加字段时先确定由谁写入；只有一个包使用的信息不放进 `Ctx`。写入方由 `scripts/check_agent_flow_rules.py` 检查。

导入模块不会创建对象或建立连接，所有对象都在 `bootstrap/container.py` 创建，通过构造函数传入。

| 应用层目录 | 内容 |
| --- | --- |
| `catalog/` | 智能体、技能的管理，以及创建方案的检查 |
| `contexts/` | 上下文的配置和组装 |
| `runs/` | 运行的启动、取消、状态和提问 |
| `execution/` | 组装智能体、执行、委派、计划、压缩和用量统计 |
| `events/` | 运行事件和人工审批 |
| `deployments/` | 部署的归属、启动、重启和回收 |
| `tooling/` | 工具表、调用流程，`builtin/` 是全部内置工具 |
| `knowledge/` | 知识库的管理、资料的处理和检索，见[知识库](#知识库) |
| `memory/` | 长期记忆，见[长期记忆](domain/memory/long/README.md) |
| `metrics/` | 模型性能的指标定义和统计 |
| `training/` | 保存模型调用的完整过程，导出训练数据 |
| `workspaces/` | 工作目录、文件修改和输入文件 |
| `welding/` | 点云和仿真预览的保存与归属 |

## 一次运行

`StartRun` 传入主智能体、可以参与的智能体、历史消息、文件编号和模式。相同 `run_id` 重复调用不会启动两次。

**普通模式。** 主智能体直接执行。需要时用 `delegate_agent` 工具请其他智能体，一轮里请多个就并行执行，结果返回给主智能体汇总。

- 可以请名单里的智能体（`agent_id`），也可以创建临时智能体（`agent_type` 为 `react` 或 `vlm`）。
- 被请来的智能体不能再请别人，只能看到交给它的任务和图片，不继承聊天历史。
- 必须参与的智能体没有请到时，主智能体不能直接结束。
- 数量由 `runner.max_parallel_agents` 和 `runner.max_delegations` 限制。

**计划模式。** 规划智能体先列出步骤，没有依赖的步骤同时执行，每批完成后决定继续、调整还是结束，最后汇总。同一个智能体一次只做一个步骤。调整后的计划要先通过校验，连续 3 次不合格时询问用户。

**运行中的消息。** `SendRunMessage` 把用户的新消息放进这次运行的收件箱（Redis，`infra/runtime/inbox.py`），`WithdrawRunMessage` 撤回还没有读到的。

- 只有主智能体读取。普通模式在每次调用模型之前，计划模式在生成计划、判断下一步和汇总之前，由 `application/execution/guidance.py` 取出全部新消息，并产生 `user.message.delivered` 事件。
- 消息插在当时的位置，之后保持不变，压缩上下文时也保留原文。
- 编号相同的消息只接收一次。运行结束或正在取消时返回 `CLOSED`，由 `im_server` 决定怎么处理。
- 读到的消息记入长期记忆和训练数据。
- 主智能体用 `send_message` 答复用户，产生 `agent.message.sent` 事件，由 `im_server` 保存到会话里。工具立即返回，不等待用户；需要等待时用 `ask_user`。只输出文字、不调用工具会结束任务。

**取消和故障。** 运行状态以 MongoDB 为准，执行权限和取消信号在 Redis。取消时主智能体和它请来的智能体一起停止。进程异常退出后，超时的运行会标为失败，不会自动重跑。

## 运行事件的保存

Redis 只负责传输、暂存和执行控制，MongoDB 保存完整历史，两边都没有另外的缓存。

**写事件**，只要一次往返：

```
工具、审批等要保存的事件 → 一个脚本完成：
    检查执行权限和取消 → 检查是否已删除、是否重复提交
    → live（实时流）+ pending（还没有落库的正文）+ waiting（登记这个运行有内容要落库）
流式文字 → 50 毫秒合并一条 → 只写 live
后台落库：每 60 秒，或攒够 500 条
    → 按 waiting 取出各个运行的 pending → 成批写入 MongoDB → 删除已写入的 pending
```

写入 MongoDB 成功后才删除 pending，失败的留到下一次，一个运行失败不影响其他运行。启动时先落一次，正常关闭时落完再退出。间隔由配置 `redis.archive_interval` 决定。

还没有落库的事件（最多约 1 分钟）只在 Redis 里，所以 Redis 应开启 AOF，否则重启会丢失这部分。

**读事件**：

```
一次读取 pending 和当前位置 → 读 MongoDB → 按编号合并
运行还在进行 → 再补上没有输出完的流式文字
→ ready → 从当前位置继续读 live
```

先读 pending 再读 MongoDB，顺序反了会漏掉中间刚落库的事件。

**运行状态**：有哪几种状态、可以怎样变化、是否还在进行，都在 `domain/run.py` 定义，MongoDB 的查询条件和 Redis 脚本从这里取值。修改和查询都直接访问 MongoDB。运行还在进行时，再从 Redis 读取取消标记和执行进程的健康情况。

| 键 | 内容 | 过期 |
| --- | --- | --- |
| `:live` | 实时流 | 24 小时没有新事件 |
| `:meta` | 流的代次和最新位置 | 48 小时，有人在看时顺延 |
| `:pending` | 还没有落库的正文 | 落库后删除 |
| `:dedup` | 已提交的事件编号 | 24 小时没有新事件 |
| `:deleted` | 删除标记，挡住迟到的写入 | 数据库删完后 48 小时 |
| `waiting` | 有内容要落库或删除的运行编号，所有运行共用 | 处理完后移出 |

## 工具调用方式

默认使用模型的原生工具调用，由 OpenAI Agents SDK 执行推理循环。原来让模型输出 JSON 的方式保留在 `infra/json_protocol/`。切换时修改 `bootstrap/agent_runner.py` 的一行并重启：

```python
TOOL_CALL_MODE = ToolCallMode.JSON
```

两种方式实现同一个 `AgentRunner` 接口，共用工具、审批、超时重试、历史压缩和计划调度，两个目录不能互相导入。`tests/` 里的共用用例会对两种方式各跑一遍。

## 子会话

主智能体用 `create_conversation` 把任务交给一个新会话，马上返回，不等待结果。多个子会话同时执行，完成后结果作为消息送回来源会话。

来源会话和它派发的子会话是一组，可以用 `send_conversation_message` 互相发消息，用 `read_conversation` 查看进展。对方处理完以后结果自动送回，设置 `notify_only` 的除外。

- 只有普通模式的主智能体有这些工具，被请来的智能体和计划模式都没有。能不能派发由请求里的 `options.allow_dispatch` 决定，子会话不能再派发，只有后两个工具。
- `agent_flow` 不能创建会话。工具登记一条 `kind` 为 `conversation` 的请求，由 `im_server` 处理后写回结果，默认不需要用户确认。想每次确认时，在会话的工具名单里把它设为每次审批。
- 同一组里的其他会话通过 `peer_conversations` 传入，写进主智能体的提示词。

## 工具

| 工具 | 用途 | 实现 |
| --- | --- | --- |
| `bash` | 执行命令，最长 30 秒。用 git 管理代码的版本 | `application/tooling/builtin/bash.py` |
| `file` | 读写、修改、查找文件 | `application/tooling/builtin/file.py` |
| `diff_editor` | 先展示修改，用户应用后才写入 | `application/tooling/builtin/diff_editor.py` |
| `deploy` | 运行静态网页或后端服务 | `application/tooling/builtin/deploy.py` |
| `inline_artifact` | 创建图片、文档、网页等产物卡片，见[产物](#产物) | `application/tooling/builtin/artifacts.py` |
| `ask_user`、`delegate_agent`、`load_images`、`recall_skill`、`manage_memory` | 提问、委派、加载图片、召回技能、修改记忆 | `application/tooling/builtin/agent_tools.py` |
| `search_knowledge`、`read_knowledge` | 查找资料、阅读前后的内容。只有这次运行有可以查的知识库时才提供 | `application/tooling/builtin/knowledge.py` |
| `cad_welding_path`、`point_cloud_weld_seams`、`robot_*`、`camera_*` | 焊缝、仿真、机械臂和相机，见[焊接工具](#焊接工具) | `application/tooling/builtin/welding/` |
| `create_agent` | 提出新建智能体的方案，用户确认后由 `im_server` 创建。只提供给内置助手 | `application/tooling/builtin/creation.py` |
| `create_conversation`、`send_conversation_message`、`read_conversation` | 派发子会话、和同一组的会话互相发消息、查看进展，见[子会话](#子会话) | `application/tooling/builtin/conversations.py` |

工具失败时，错误作为结果返回给智能体，不会自动重跑，也不会中断运行。

### 产物

`inline_artifact`、`diff_editor`、`deploy`，以及相机采集和轨迹仿真会创建产物。每个产物有一个短编号，引用写成 `{{artifact:编号}}`，随工具结果返回。

- 主智能体把引用写进最终回答或 `send_message` 的消息，`im_server` 保存时换成产物卡片，见 [im_server 说明](../im_server/README.md#回答里的产物)。没有引用的产物折叠在回答末尾。
- 被请来的智能体和计划步骤创建的产物，会以清单附在它们的结果后面，主智能体和计划的总结才能引用。
- 新增会创建产物的工具时，用 `publish_artifact` 发布，并把它返回的引用写进工具结果。

### 增加工具

在 `application/tooling/builtin/` 写一个返回 `ToolBinding` 的函数，再加到 `bootstrap/tools.py` 的登记表。登记顺序就是提供给模型的顺序。

```python
from application.tooling.binding import ToolBinding, ToolContext
from domain.tool import Tool, ToolError

ECHO = Tool(
    name="echo", description="返回收到的文字", field="system",
    input_schema={"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]})


async def _echo(context: ToolContext, arguments: dict) -> str:
    if not arguments.get("text"):
        raise ToolError("必须提供 text")
    return arguments["text"]


def echo_tool() -> ToolBinding:
    return ToolBinding(ECHO, _echo)
```

工具不能保存全局状态，需要的智能体、运行编号和工作目录都从 `ToolContext` 读取。

- 工具都定义在应用层。需要操作本机或外部服务时，在 `application/ports/` 定义接口，由 `infra/` 实现，例如 `bash` 使用的 `Shell` 和 `file` 使用的 `WorkFiles`。
- 需要按条件提供的工具，设置 `assignable=False`，再在 `application/execution/assembler.py` 写明条件。它们不能分配给新智能体。
- 本来就要用户填写或确认内容的工具，设置 `approval_configurable=False`，不能放进会话的审批名单。
- 每次都必须由用户确认的工具，再加上 `metadata={"require_human_confirm": True}`。审核函数返回询问时，任何会话设置都不能跳过。

### 工具审批

需要审批的工具提供审核函数，返回允许、拒绝或询问用户。目前有 `bash`、`file`、`deploy` 和机械臂运动。

`rm`、`sudo`、`chmod`、`kill`，以及 `git push`、`git reset --hard` 等高危命令按智能体的设置处理，只有创建人能修改，保存在 `metadata.tool_settings.bash`：

| 设置 | 可选值 | 含义 |
| --- | --- | --- |
| `danger_policy` | `confirm`（默认）、`reject` | 需要确认，或者直接拒绝。会话打开完全访问时都直接执行 |
| `auto_confirm` | `ask`（默认）、`approve`、`reject` | 需要确认时询问用户，或者自动通过、自动拒绝 |

**会话设置。** 保存在集合 `conversation_permissions`，每个会话一条记录，对会话里的全部智能体有效。`domain/access.py` 结合审核函数的结果和会话设置，得出这次调用要不要审批，对所有工具生效，新增的工具不用单独适配：

| 会话设置 | 审核结果是询问 | 审核结果是拒绝 | 没有审核函数或结果是允许 |
| --- | --- | --- | --- |
| 默认 | 询问，允许过的同类操作直接执行 | 拒绝 | 直接执行 |
| 完全访问 `full_access` | 直接执行 | 直接执行 | 直接执行 |
| 工具白名单 `tools.<名称> = allow` | 直接执行 | 直接执行 | 直接执行 |
| 工具黑名单 `tools.<名称> = ask` | 询问 | 拒绝，完全访问时改为询问 | 询问 |

黑名单里的工具只能允许一次，完全访问对它不起作用。`ask_user` 和 `create_agent` 本来就要用户处理，不能放进名单。机械臂运动也不能放进名单，每次都询问，不受上表影响。打开完全访问后，`create_agent` 的方案由 `im_server` 直接创建，不等用户确认；提问仍然要用户回答。

**记住允许过的操作。** 审批时用户可以选择“本会话都允许”，会话里的全部智能体再做同类操作时不再询问：

| 种类 | 记住的范围 |
| --- | --- |
| `command` | 命令名称，例如 `rm`。git 按子命令分别记住，例如 `git push`。不限参数和工作目录 |
| `script` | 完整的命令。解析不了命令名称时使用，之后只有完全相同的命令才沿用 |
| `directory`、`file` | 文件所在的目录，包括子目录。直接放在用户主目录或根目录里的文件只记住文件本身 |
| `deploy` | 部署方式：网页，或者后台服务 |

- 范围由审核函数写在 `ReviewDecision.permissions` 里，前端只能选择是否记住，不能修改范围。
- 允许过的操作只省去询问，不能推翻拒绝。智能体设置为直接拒绝时，只有完全访问和工具白名单能放行。
- 一次操作涉及多项时，每一项都允许过才不再询问。
- 每次操作都重新读取会话设置，修改后立即生效。打开完全访问时，正在等待的审批一起通过。
- 创建智能体要用户确认方案，不能记住，只有完全访问时直接创建。打开完全访问之前已经显示的方案仍然由用户确认。
- 子会话创建时复制来源会话的全部设置，之后各自独立。

### 用 git 管理代码

智能体通过 `bash` 执行 git，规则写在工具说明里，具体步骤在技能 `skills/git_version_control.md`：

- 系统新建的工作目录：没有仓库时先 `git init`，每完成一部分就提交到本地。
- 用户指定的已有目录：用户要求时才提交。
- 推送、改写提交和丢弃改动，都要用户要求。推送和会丢代码的命令还按高危命令审批，规则在 `domain/command_risk.py`：`push`、`reset --hard`、`clean`、`checkout` 和 `restore` 覆盖文件、`branch -D`、`stash drop`、强制的 `switch`、`rm`、`worktree remove`，以及 `reflog expire`。
- `git checkout <文件名>` 不写 `--` 时和切换分支无法区分，不会询问。

`bash` 把 `GIT_CEILING_DIRECTORIES` 设为 `workspace.root`。受管目录没有仓库时，git 不会找到外层的仓库。需要密码或编辑器的 git 命令会立即失败。

更换 `workspace.root` 时，停止服务，把原来的目录整个移到新位置，再启动。受管目录的路径按当前配置计算，不用修改数据库。

## 焊接工具

工具的说明、参数和审核在 `application/tooling/builtin/welding/`，设备和算法在 `infra/welding/`，两者之间的接口在 `application/ports/welding.py`，由 `bootstrap/welding.py` 装配。

| 工具 | 作用 | 要不要确认 |
| --- | --- | --- |
| `cad_welding_path` | 从 CAD 网格提取内角焊缝，生成轨迹图和 CSV，见[说明](infra/welding/cad/README.md) | 不用 |
| `point_cloud_weld_seams` | 从点云提取焊缝，见[说明](infra/welding/point_cloud/README.md) | 不用 |
| `robot_simulate_trajectory` | 计算关节运动，创建循环播放的仿真卡片 | 不用 |
| `robot_get_current_pose` | 读取 TCP 位姿 | 不用 |
| `robot_move_to`、`robot_move_by` | 直线运动 | 每次 |
| `robot_move_seam` | 沿一条焊缝运动，默认只预览 | `dry_run` 为 `false` 时每次 |
| `camera_capture_2d`、`camera_capture_depth`、`camera_capture_point_cloud` | 调用相机微服务采集 | 不用 |

- 生成的文件放在工作目录的 `welding/` 里，每次一个新目录。输入可以写工作目录内的相对路径。
- 展示过的点云和仿真在 `storage.root` 的 `welding/` 里另存一份，删除工作目录不影响已有的卡片。只有发起运行的用户能读取，其他人按不存在处理。
- 点云只能来自工作目录和 `welding.point_cloud_roots`，最大 100 MiB。
- 取消任务时，会通知计算服务取消计算。机械臂已经收到的那一段运动不能撤回，后面的点不再发送。

## 知识库

用户上传资料，智能体回答时用工具查找并注明出处。支持 PDF、DOCX、Markdown、TXT、HTML 和 CSV。扫描版 PDF 没有文字，需要先做文字识别。

**处理资料。** 上传后立即返回，后台同时处理最多两份，状态保存在 MongoDB，进程重启后继续：

```
保存原文件 → 解析（单独的子进程，最长 3 分钟）→ 按标题和段落切分
→ 保存段落 → 计算向量（配置了向量服务时）→ 可以使用
```

- 同一个知识库里内容相同的文件只保存一份。
- 向量计算失败时，资料仍然可以用关键词查到，用户可以重试。
- 每份资料不超过 50 MiB、200 万字，每个用户最多 10000 段。

**检索。** 关键词使用 BM25，向量使用余弦相似度，两边的名次合并后取前 8 段。没有配置向量服务或服务出错时，只用关键词。

索引在内存里，按用户建立，第一次查找时从 MongoDB 读取，之后只更新变化的资料。用真实的 Markdown 文档测量，带 1024 维向量时 5000 段约占 50 MB，一次查找不到 10 毫秒（不含向量服务的时间）。

**向量服务。** 在配置的 `knowledge.embedding` 里填写，兼容 OpenAI 的 `/embeddings` 接口即可，例如百炼，或本机的 Ollama。使用外部服务时，资料的内容和查找的问题会发给它。更换 `base_url` 或 `model` 后，启动时重新计算全部向量。

**范围。** `StartRun` 的 `options.knowledge` 决定这次运行可以查哪些：全部、指定的几个，或者不查。指定的知识库都已删除时什么都查不到，不会变成全部。请来的智能体使用相同的范围。智能体只能看到这个范围里的知识库名称和说明，查找和阅读都会再检查一次。

## 模型

`llm.providers` 配置模型服务，目前验证过 DeepSeek 的接口格式。智能体的 `metadata.model_kind` 为 `vlm` 时使用 `vision_model`，可以查看图片。

- 连接超时 10 秒，首次输出 180 秒，输出中断 90 秒，总计 900 秒。
- 正文开始之前最多重试 3 次，正文开始之后不重发。只重试当前这次调用，不重跑工具。
- 图片先上传到模型服务，再用文件编号引用，不进入提示词、记忆和事件，运行结束时删除。支持 JPEG、PNG、GIF、WebP，单张最大 64 MiB。

上下文的构建、压缩和用量统计见 [CONTEXT_RUNTIME.md](CONTEXT_RUNTIME.md)。

## 模型性能

任务里的每次模型调用结束后，在后台写入 MongoDB，供前端的「性能」页面使用。不经过 Redis 和事件流，写入失败只记日志，不影响任务。

| 集合 | 内容 | 用途 |
| --- | --- | --- |
| `model_calls` | 每次调用一条 | 重新累计 |
| `model_call_hours` | 按用户、模型和小时累计的计数 | 页面查询，耗时和调用次数无关 |
| `model_call_versions` | 累计使用的指标版本 | 判断是否需要重新累计 |

- 首 token 时间在模型网关里测量：从发出请求到第一个有效片段，包括思考内容和工具调用。重试时只算最后一次请求。
- P95 用计数桶估算，相邻两个桶的上限相差约 4%，结果的误差不超过 2%。桶在 `application/metrics/histogram.py`。
- 缓存命中率按 token 总数计算，读取模型服务返回的 `usage`。没有返回命中数量时记为空，不当作 0。
- 时区与 UTC 相差不是整小时时，分组边界上的调用按整点归入相邻的一组。
- 记录包含模型、用途、状态、耗时和 token 数，不包含提示词和回复，90 天后自动删除。删除会话不会删除记录。
- 记忆提取的调用不统计。

增加指标时，在 `application/metrics/definitions.py` 的 `METRICS` 里加一项，接口和前端都不用改。增加指标或修改 `version` 后，下次启动会用 `model_calls` 重新累计，以前的数据也会显示。需要新的测量内容时，再修改 `application/ports/metrics.py` 的 `CallMetrics`。

## 导出训练数据

把任务的完整过程导出成 OpenAI 微调的格式，包括系统提示词、工具定义、工具调用和结果。

**保存过程。** 每次模型调用成功后，在后台把实际发送的内容和回复写入 `training_turns` 集合，每次调用一条。

- 同一段执行只保存新增的消息，内容压缩后保存。一次任务的大小大约是它的事件的三分之一。
- 写入失败只记日志，不影响任务。缺少任何一次调用的执行不导出。
- 发给模型的图片另外保存在 `storage.root` 的 `training` 目录，每个任务各存一份。模型服务里的图片在任务结束后就删除了，工作目录里的图片也可能修改。
- 和任务一起删除。配置 `training.record` 设为 `false` 后不再保存，以后也不能导出这段时间的任务。
- 只支持原生工具调用方式，JSON 方式不保存。规划智能体最后的汇总和历史压缩不使用工具，也不保存。

**导出内容。** ZIP 里有：

```
train.jsonl                  训练数据
files/<摘要>/<文件名>         数据引用的图片和文件，相同的内容只放一份
manifest.json                每一行来自哪个任务和智能体、用到哪些文件，以及没有导出的内容和原因
```

| 格式 | 一行 | 字段 |
| --- | --- | --- |
| `openai_sft` | 一个智能体的一段执行。历史压缩后分成几行 | `messages`、`tools` |
| `openai_rft` | 一个智能体的一段执行 | `messages` 到任务开头为止；`tools`；给评分程序用的 `reference_answer`、`reference_tool_calls`、`trajectory`（完整过程）、`outcome`（状态、好评差评、调用和失败次数） |

- `openai_sft` 里 `weight` 为 0 的回复不参与训练：参数不是 JSON 的工具调用、没有完成任务被系统提醒的回复，以及压缩前的行里已经出现过的回复。工具执行失败后改正的过程保留。
- 默认只导出执行成功的任务。`include_failed` 包括失败的，`include_reasoning` 在回复里加上 `reasoning_content`，它不是 OpenAI 的字段，给开源的训练工具使用。
- 模型看到的图片写成 `{"type": "image_url", "image_url": {"url": "files/…/图.png"}}`。用户上传的附件在提示词、工具参数和结果里的位置，也换成 `files/` 开头的相对路径。
- 没有保存图片内容的执行不导出，例如这个功能上线之前的任务。附件已经删除时，文字照常导出，保留它在工作目录里的位置。
- 智能体自己创建的文件不单独导出，内容在它的工具调用里。
- 工具超过 128 个的执行不导出。
- 配置里的密钥，以及能识别的令牌和密码会遮盖，规则和 Langfuse 相同，在 `infra/observability/secrets.py`。
- 图片和文件原样导出，不遮盖。
- 一次最多 500 个任务，图片和文件一共不超过 1 GB。

**上传到 OpenAI。** OpenAI 只接受公网地址或 base64 的图片，不接受相对路径，每行最多 10 张，每张不超过 10 MB，不支持 GIF。上传前在解压后的目录里转换：

```python
import base64, json, mimetypes
from pathlib import Path

with open("upload.jsonl", "w", encoding="utf-8") as output:
    for line in Path("train.jsonl").read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        for message in row["messages"] + row.get("trajectory", []):
            for part in message["content"] if isinstance(message.get("content"), list) else []:
                if part["type"] == "image_url":
                    path = Path(part["image_url"]["url"])
                    data = base64.b64encode(path.read_bytes()).decode()
                    part["image_url"]["url"] = f"data:{mimetypes.guess_type(path.name)[0]};base64,{data}"
        output.write(json.dumps(row, ensure_ascii=False) + "\n")
```

**调用方式。** 现在通过 `TrainingService` 导出，页面使用它。`application/training/service.py` 的 `TrainingExportService` 不依赖 gRPC 和 HTTP，命令行工具可以直接调用：

```python
query = TrainingQuery(format="openai_sft", since=time.time() - 7 * 86400)  # 不填 owner_id 时包括所有用户
with open("train.zip", "wb") as output:
    summary = await container.training.export(query, output)
```

增加格式时，在 `application/training/formats.py` 写一个类并加到 `FORMATS`。

## 文件和部署

- 工作目录由本服务创建在 `workspace.root`（默认是 AgentHub 旁边的 `AgentHub-workspaces`），或者使用用户填写的本机目录。后者必须在 `workspace.allowed_roots` 里。
- 对外只使用工作目录编号和相对路径，不返回本机路径。符号链接不能指到目录外面。
- 其他人的工作目录、文件和部署按不存在处理。
- 部署使用 8200–8399 端口，监听所有网卡，没有登录校验。30 分钟没有访问心跳，或运行满 6 小时会自动停止；服务重启后需要重新部署。

## Langfuse

填写 `langfuse.base_url` 和两个密钥后启用。一次运行对应一条记录，包含每个智能体、模型调用和工具调用。

- `content: full` 上报完整内容，`metadata` 只报模型、耗时、token、工具名和错误。`env: prod` 只能用 `metadata`。
- 配置里的密钥在上报前遮盖。
- 在后台发送，Langfuse 不可用时只丢失监控数据，不影响任务。

## 契约

`.proto` 文件在 `../proto/agentflow/v1/`，修改后重新生成两边的代码：

```bash
PYTHON=$PWD/.venv/bin/python bash ../scripts/generate-proto.sh
```

业务错误转换成 gRPC 状态：参数错误为 `INVALID_ARGUMENT`，不存在或不属于当前用户为 `NOT_FOUND`，状态冲突为 `FAILED_PRECONDITION`，MongoDB、Redis 或模型不可用为 `UNAVAILABLE`。

## 测试

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q
PYTHON=$PWD/.venv/bin/python bash ../scripts/check-agent-flow.sh
```

测试使用假模型。涉及完整运行的用例需要 `TEST_MONGO_URL` 和 `TEST_REDIS_URL`，没有设置时跳过。它们会新建数据库和键，只能指向临时实例。
