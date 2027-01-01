# 接口契约用例

通过 HTTP 验证 `im_server` 和 `agent_flow` 组成的完整后端。用例不导入业务代码，也不调用真实模型。

| 文件 | 内容 |
| --- | --- |
| `client.py` | 访问后端的唯一入口。接口路径变化时只改这里 |
| `fake_llm.py` | 假模型服务，按消息里的指令返回工具调用和回答 |
| `fake_weld.py` | 假的焊接计算服务，返回固定的仿真结果 |
| `test_auth.py` | 注册、登录、退出、Bearer 校验 |
| `test_isolation.py` | 不能访问别人的数据 |
| `test_chat.py` | 发消息、执行、历史、收藏、重新生成、分页 |
| `test_events.py` | SSE 快照、实时事件、断线续传 |
| `test_team.py` | 请其他智能体、@ 智能体、计划模式、单个智能体的流程 |
| `test_questions.py` | 提问、回答、重复提交、取消后回答 |
| `test_creation.py` | 创建智能体的方案：确认、修改、拒绝、重试，以及内置助手哪些操作要先询问 |
| `test_dispatch.py` | 派发子会话：并行执行、送回结果、继续发消息、同一组会话互相发消息、查看进展、停止和删除 |
| `test_permissions.py` | 审批时选择“本会话都允许”：沿用、归属、撤销，不能记住的操作，完全访问和工具名单 |
| `test_guidance.py` | 任务进行中发消息：排队、读到、智能体答复、撤回、等审批、计划模式、成为下一轮、停止后重新发送 |
| `test_cancel.py` | 取消、重复取消、取消后继续使用 |
| `test_files.py` | 上传、附加、下载、删除、归属 |
| `test_products.py` | 产物和它在回答里的位置、文件修改、部署、会话设置、目录导入、收藏 |
| `test_training.py` | 好评差评、两种格式的训练数据导出，包括图片和文件 |
| `test_knowledge.py` | 知识库的上传、检索、下载、删除、归属，以及会话的范围 |
| `test_welding.py` | 点云和仿真的卡片与归属、CAD 焊缝、机械臂运动每次都要确认 |
| `test_library.py` | 智能体、技能、工具设置和审批、记忆 |

## 运行

用例会注册用户、写入会话和文件，**只能使用临时的 MongoDB 和 Redis，不要连接正在使用的库**。需要的 Python 包：`pytest`、`httpx`。

先准备两份测试配置，与正式配置分开保存。下面几项必须指向临时实例或测试服务：

| 配置 | 填写 |
| --- | --- |
| 两个文件的 `mongo`、`redis` | 临时实例 |
| `agent_flow.yaml` 的 `llm.providers.deepseek.base_url` | `http://127.0.0.1:18080/v1` |
| `agent_flow.yaml` 的 `workspace.root`、`storage.root`，`im_server.yaml` 的 `storage.root` | 临时目录 |
| `agent_flow.yaml` 的 `knowledge.embedding`（可选） | `base_url: http://127.0.0.1:18080/v1`，`model: fake`。不填时只检查关键词检索 |
| `agent_flow.yaml` 的 `welding.service.url` | `http://127.0.0.1:18081` |
| `agent_flow.yaml` 的 `welding.robot.ip` | `127.0.0.1`。用例只拒绝运动，但不要填写真实机械臂的地址 |
| `im_server.yaml` 的 `http.listen` | `127.0.0.1:18010` |

```bash
# 1. 假模型和假的焊接计算服务，各开一个终端
python tests/contract/fake_llm.py --port 18080
python tests/contract/fake_weld.py --port 18081

# 2. agent_flow，另开一个终端
cd agent_flow && .venv/bin/python -m bootstrap.main --config <测试配置>/agent_flow.yaml

# 3. im_server，另开一个终端
cd im_server && go run ./cmd/im-server -config <测试配置>/im_server.yaml

# 4. 用例，再开一个终端
CONTRACT_BASE_URL=http://127.0.0.1:18010 python -m pytest tests/contract -q
```

没有设置 `CONTRACT_BASE_URL` 时，用例全部跳过。
