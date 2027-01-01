"""工具的说明、可用范围、审核结果和执行结果。执行方式由应用层和基础设施决定。"""
from __future__ import annotations

import dataclasses
import json
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from domain.ctx import ContextProvider, Ctx
from domain.permission import Permission

ToolField = Literal["system", "search", "memory", "human", "write_agent", "conversation", "robot", "camera"]

# 由系统决定是否提供的工具。组装智能体时按名称授予，所以名称放在这里。
ASK_USER_TOOL = "ask_user"
USER_MESSAGE_TOOL = "send_message"
DELEGATE_TOOL = "delegate_agent"
LOAD_IMAGES_TOOL = "load_images"
MEMORY_TOOL = "manage_memory"
CREATION_TOOL = "create_agent"
SEARCH_KNOWLEDGE_TOOL, READ_KNOWLEDGE_TOOL = KNOWLEDGE_TOOLS = ("search_knowledge", "read_knowledge")
CREATE_CONVERSATION_TOOL, SEND_MESSAGE_TOOL, READ_CONVERSATION_TOOL = CONVERSATION_TOOLS = (
    "create_conversation", "send_conversation_message", "read_conversation")


@dataclass(frozen=True)
class Tool:
    """提供给模型的工具说明。"""

    name: str
    description: str
    field: ToolField | None = None
    input_schema: dict[str, Any] = dataclasses.field(default_factory=dict)
    metadata: dict[str, Any] = dataclasses.field(default_factory=dict)
    # False 表示由系统决定是否提供，不能分配给新智能体。
    assignable: bool = True
    # False 表示不能放进会话的审批名单：这些工具本来就要用户填写或确认内容，或者只是给用户发消息。
    # 完全访问时 im_server 会直接创建智能体，不等用户确认。
    approval_configurable: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "description": self.description, "input_schema": self.input_schema,
                "metadata": self.metadata, "field": self.field}

    @property
    def event_prefix(self) -> str:
        """运行事件里的内部名称，例如 infra.system.recall.skill。"""
        scope = self.field.replace("_", ".") if self.field else "unknown"
        return f"infra.{scope}.{self.name.replace('_', '.')}"


@dataclass(frozen=True)
class ToolResult:
    success: bool
    respond: Any


class ToolError(Exception):
    """工具可以预期的失败，文字会原样返回给模型。"""


@dataclass(frozen=True)
class ReviewDecision:
    """执行前审核的结果。verdict 为 ask 时由用户决定，permissions 是用户可以在会话里记住的范围。"""

    verdict: Literal["allow", "reject", "ask"]
    reason: str = ""
    permissions: tuple[Permission, ...] = ()


class ToolCatalog(Protocol):
    """工具表的只读视图。"""

    def tools(self) -> list[Tool]: ...


class AvailableToolsProvider(ContextProvider):
    """允许使用的工具：按 field 分组粗选，或按名称细选，二者取并集。"""
    name = "available_tools"

    def __init__(self, catalog: ToolCatalog, available_fields: list[str] | None = None,
                 available_tools: list[str] | None = None) -> None:
        self._catalog = catalog
        self.fields = list(available_fields or [])
        self.tool_names = list(available_tools or [])

    def selected(self) -> list[Tool]:
        return [tool for tool in self._catalog.tools() if tool.field in self.fields or tool.name in self.tool_names]

    def names(self) -> list[str]:
        return [tool.name for tool in self.selected()]

    def restrict(self, allowed: set[str]) -> None:
        self.tool_names = [name for name in self.names() if name in allowed]
        self.fields = []

    def grant(self, *names: str) -> None:
        self.tool_names = list(dict.fromkeys([*self.tool_names, *names]))

    def get(self, c: Ctx) -> list[str]:
        tools = self.selected()
        if not tools:
            return []
        lines = ["当前可用工具："]
        lines += [f"{tool.name}\n{tool.description}\n{json.dumps(tool.input_schema, ensure_ascii=False)}\n"
                  for tool in tools]
        return ["\n".join(lines)]
