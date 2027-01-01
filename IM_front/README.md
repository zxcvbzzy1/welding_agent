# IM_front

AgentHub 的网页前端，使用 Vue 3、Vite、Pinia 和 Ant Design Vue。只访问 `im_server` 的 `/api/im/*` 接口。

## 运行

```sh
npm install
npm run dev
```

默认打开 `http://localhost:8000`。`/api` 由 Vite 代理到 `http://127.0.0.1:8010`，后端地址不同时用 `IM_API_PROXY_TARGET` 指定：

```sh
IM_API_PROXY_TARGET=http://127.0.0.1:18010 npm run dev
```

开发服务器监听所有网卡，局域网里的其他机器打开 `http://<服务机器的 IP>:8000`。保持 `VITE_IM_API_BASE_URL` 为空，浏览器通过同源的 `/api` 访问后端。

## 检查和构建

```sh
npm run lint      # 错误和文件、函数大小检查
npm test          # 单元测试
npm run build     # 生产构建，输出到 dist/
```

长历史会话的浏览器检查见 [checks/chat_performance.md](checks/chat_performance.md)。

## 代码组织

| 目录 | 内容 |
| --- | --- |
| `api/` | 每类接口一个文件。登录令牌和错误提示在 `http.js` 统一处理 |
| `stores/` | 登录、智能体、会话列表、当前会话、知识库列表和边栏的状态 |
| `composables/` | 组件共用的逻辑，例如输入草稿、会话设置、任务轨迹 |
| `components/layout/` | 两级边栏：一级导航、账号菜单，以及各页面放二级内容的 `SubSidebar` |
| `components/chat/` | 会话页的各个部分：二级边栏、新会话页、消息、创建方案、任务面板、输入区和弹窗 |
| `components/trace/` | 轨迹弹窗：可以只看一个智能体或看全部，时间线可以选中时间段，下面是这段时间里的事件 |
| `components/training/` | 导出训练数据的弹窗，从轨迹弹窗和对话菜单打开 |
| `components/knowledge/` | 知识库页面的各个部分，以及输入框菜单里的范围选择 |
| `components/agents/` | 智能体的表单和工具选择 |
| `components/artifact/` | 产物卡片的各种内容 |
| `components/camera/` | 相机页的各个区块，样式在 `assets/camera.css` |
| `utils/` | 不依赖界面的函数，单元测试放在同一目录 |
| `views/` | 每个路由一个页面，只负责把组件和状态接起来 |
| `assets/` | 按页面区域拆分的样式，`main.css` 决定加载顺序 |

每个文件不超过 800 行，每个函数不超过 80 行。

## 边栏

- 一级边栏在 `components/layout/MainSidebar.vue`，左下角是账号。新增一级页面时，在这里加入口，在 `router/index.js` 加路由。
- 页面需要二级边栏时，在模板里放 `<SubSidebar title="…" note="…">`，默认插槽是列表，`actions` 插槽是标题右侧的按钮，同时在路由上写 `meta: { sub: true }`。
- 页面标题左侧放 `<SubSidebarToggle />`，二级边栏收起后可以从这里展开。
- 宽度不超过 760px 时，两级边栏一起放进抽屉。在二级边栏里选好内容后，调用 `useLayoutStore().setDrawer(false)` 收起。

## 相机和机械臂

- 相机页直接访问相机微服务，不经过 `im_server`，也不发送登录令牌。地址在页面里填写，保存在当前浏览器。服务的代码在 `camera_serve/`，它需要允许前端地址跨域访问。
- 机械臂页和仿真卡片共用 `RobotSimulator.vue`，模型来自仓库根目录的 `urdf/`，构建时一起打包。两者都只展示，不连接机械臂。
- 点云卡片和相机页共用 `PointCloudViewer.vue`。两种三维预览只在用到时加载。

## 通过对话创建智能体

新会话默认交给内置的 AgentHub 助手。它提出的方案是一条 `metadata.source` 为 `creation` 的消息，由 `CreationCard.vue` 显示。用户可以先修改，确认后调用 `POST /api/im/runs/:id/confirmations/:confirmation_id/create`，由 `im_server` 创建。同时创建的会话按子会话处理。

## 子会话

主智能体可以派发子会话，不需要用户确认。子会话是普通的会话，用户可以打开它继续发消息。

- 来源会话里 `metadata.source` 为 `dispatch` 的消息是子会话卡片，由 `DispatchCard.vue` 显示，状态由后端更新。
- 来源会话和它的子会话可以互相发消息。`lead_agent` 是主智能体发给子会话的，`peer_agent` 是子会话发出的，发送方在 `metadata.sender`；`conversation_result` 是送回的结果，由 `ConversationResult.vue` 折叠显示。
- 子会话的 `dispatched` 记录来源会话。边栏把子会话放在来源会话下面，来源会话删除后按普通会话显示。
- 状态的文字和分组规则在 `utils/dispatch.js`。

## 审批和会话权限

- 需要允许的操作由 `ApprovalCard.vue` 显示在输入框上方，有多项时逐个处理。按钮上的范围来自后端返回的 `permissions`，没有范围的操作只能允许一次。机械臂真实运动属于这一类，打开完全访问也会询问。
- “完全访问”在输入框的“+”菜单里切换，打开后“+”旁边一直显示标签。每个工具要不要审批由 `ToolRules.vue` 设置。两者都保存在 `chat.access`，新会话先保存在草稿里，创建后、发送第一条消息之前提交。
- `ConversationPermissions.vue` 列出本会话已经允许的操作，可以撤销，从会话顶部的“权限”打开。

## 任务进行中的消息

- `status` 为 `queued` 的消息不进入对话，由 `QueuedMessages.vue` 显示在输入框上方。撤回后内容放回空的输入框。
- `delivered` 的消息按读到的时间排在对话里；`undelivered` 的可以重新发送或删除，重新发送不走“重新生成”。
- 智能体在运行中发来的消息（`metadata.source` 为 `agent_message`）和普通消息一样显示，并引用它答复的那条。评价和重新生成只放在最终回复上。

## 回答里的产物

回复的 `content_parts` 按顺序显示，智能体引用的产物出现在文字中间。`metadata.unplaced` 为 `true` 的产物没有被引用，`MessageParts.vue` 把它们折叠成“其他产物”一行，复制和摘要也不包括它们。

## 知识库

- 页面在 `views/KnowledgeView.vue`，地址是 `/knowledge/:baseId`。有资料在处理时定时查询，全部处理完就停止。
- 回答里的引用是普通链接 `/knowledge/:baseId?doc=资料&chunk=段落`，由 `agent_flow` 的工具生成，打开后定位到那一段。修改地址格式时，两边要一起改。
- 支持的格式和大小上限写在 `utils/knowledge.js`，和 `agent_flow` 保持一致。

## 实时更新

- 会话的事件流是 `GET /api/im/conversations/:id/events`，更新消息和任务状态。
- 打开轨迹弹窗时，再连接 `GET /api/im/runs/:id/events` 读取这次任务里所有智能体的事件，任务结束后自动断开。
- 两条流都用 `eventsource` 库连接，令牌放在 `Authorization` 请求头里，不放在地址里。`utils/eventStream.js` 负责断线续传。
- 浏览器只能收到 `utils/runtimeEvents.js` 登记过的事件名称。新增事件时同时修改根目录的 `EVENTS.md`。
