"""主智能体在运行中给用户发消息的工具。消息由 im_server 从运行事件里收到后，保存到当前会话。"""
from __future__ import annotations

from typing import Any

from application.tooling.binding import ToolBinding, ToolContext
from domain.tool import USER_MESSAGE_TOOL, Tool, ToolError

USER_MESSAGE_EVENT = "agent.message.sent"

SEND_USER_MESSAGE = Tool(
    name=USER_MESSAGE_TOOL, assignable=False, approval_configurable=False, field="human",
    description="在任务进行中给当前会话的用户发一条消息，立刻显示在对话里。发完继续工作，不等待用户；"
                "需要用户回答才能继续时用 ask_user。可以和其他工具在同一轮里调用。",
    input_schema={"type": "object", "properties": {
        "text": {"type": "string", "minLength": 1, "description": "消息内容，支持 Markdown"}}, "required": ["text"]})


def send_user_message_tool() -> ToolBinding:
    async def handle(context: ToolContext, arguments: dict[str, Any]) -> str:
        text = arguments.get("text")
        if not isinstance(text, str) or not text.strip():
            raise ToolError("text 不能为空")
        await context.publish(USER_MESSAGE_EVENT, {"text": text.strip()})
        return "已经发给用户。请继续完成任务，最终回复里不用重复这条消息。"
    return ToolBinding(SEND_USER_MESSAGE, handle)
