"""deploy 工具：把工作目录里的网页或后端服务跑起来。"""
from __future__ import annotations

from typing import Any

from application.deployments.service import DeploymentService
from application.tooling.binding import ToolBinding, ToolContext
from application.tooling.builtin.artifacts import publish_artifact
from domain.agent.agent import Agent
from domain.permission import Permission
from domain.tool import ReviewDecision, Tool, ToolError

DEPLOY = Tool(
    name="deploy",
    field="system",
    description=(
        "后台部署：当用户说'部署'时调用。把一组文件作为静态网页托管，"
        "或用一条常驻命令(如 uvicorn/flask/node)启动一个后端，分配 0.0.0.0 端口"
        "并返回可预览地址和部署卡片的引用，用户可以在卡片上打开预览、关闭端口。"
    ),
    input_schema={
        "type": "object",
        "properties": {
            "kind": {
                "type": "string",
                "enum": ["static", "command"],
                "description": "static=托管静态文件; command=运行常驻启动命令",
            },
            "title": {"type": "string", "description": "部署卡片标题"},
            "source_dir": {
                "type": "string",
                "description": (
                    "要托管/运行的**已存在目录**，相对你的工作目录或绝对路径。"
                    "当源码已用文件工具写到工作目录时填这里(如 '.' 或 'dist')，"
                    "static 会托管它、command 会在其中运行启动命令。不填则按 files 落地。"
                ),
            },
            "files": {
                "type": "object",
                "description": (
                    "path->content 映射。content 为字符串=新建该文件并落地；"
                    "content 为 null=仅引用工作目录里已存在的文件(据此自动推断 source_dir，不会重写)。"
                    "static 内联内容时必填；command 落地少量启动文件时可选。"
                ),
            },
            "entry": {
                "type": "string",
                "description": "static 入口文件，默认 index.html",
            },
            "command": {
                "type": "string",
                "description": (
                    "command 模式启动命令，用 $PORT 占位监听端口，"
                    "例: uvicorn app:app --host 0.0.0.0 --port $PORT"
                ),
            },
            "env": {"type": "object", "description": "附加环境变量"},
        },
        "required": ["kind", "title"],
    },
)


def review_deploy(agent: Agent, arguments: dict[str, Any]) -> ReviewDecision:
    if (agent.definition.tool_settings.get("deploy") or {}).get("review", "allow") == "ask":
        kind = "command" if arguments.get("kind") == "command" else "static"
        return ReviewDecision("ask", "部署后的地址没有登录校验，知道地址的人都能打开", (Permission("deploy", kind),))
    return ReviewDecision("allow")


def deploy_tool(deployments: DeploymentService) -> ToolBinding:
    async def handle(context: ToolContext, arguments: dict[str, Any]) -> str:
        run = context.agent.run
        try:
            item = await deployments.create(owner_id=run.owner_id, workspace_id=run.workspace_id, run_id=run.run_id,
                                            agent_id=context.agent.id, root=run.work_path, options=arguments)
        except (ValueError, OSError, RuntimeError) as exc:
            raise ToolError(f"部署失败: {exc}") from exc
        # 启动失败也创建卡片，用户可以看到日志并重试。
        reference = await publish_artifact(context, "deploy", {**item, "type": "deploy", "metadata": {}, "editable": False,
                                                               "downloadable": True})
        if item["status"] != "running":
            raise ToolError(f"部署失败: {item['error'] or '未知错误'}。部署卡片的引用：{reference}")
        return (f"部署成功: {item['url']} (deployment_id={item['deployment_id']}, kind={item['kind']})。"
                f"部署卡片的引用：{reference}")
    return ToolBinding(DEPLOY, handle, review_deploy)
