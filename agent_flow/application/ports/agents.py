"""运行智能体所需的外部能力。"""
from __future__ import annotations

from collections.abc import Sequence
from contextlib import AbstractAsyncContextManager, AbstractContextManager
from typing import Any, Protocol

from application.ports.metrics import CallMetrics
from domain.agent.agent import Agent
from domain.agent.images import ImageReference
from domain.tool import Tool, ToolResult

# 运行中收到的消息都以这段文字开头。
GUIDANCE_TITLE = "## 运行中收到的新消息"
# 推理循环里每次模型调用的角色，写在运行事件和用量统计里。
EXECUTOR_ROLE = "executor_think"
PLAN_ROLE = "plan_generate"
REPLAN_ROLE = "plan_replan"


class ToolCalls(Protocol):
    """工具适配器：权限、审批、执行、事件和记录都在里面，两种工具调用方式共用。"""

    def available(self, agent: Agent) -> list[Tool]: ...

    async def invoke(self, agent: Agent, name: str, arguments: dict[str, Any], *,
                     think: str = "", reasoning: str = "", call_id: str = "") -> ToolResult: ...


class ModelCall(Protocol):
    """一次模型调用的上报。"""

    id: str
    metrics: CallMetrics  # 由模型网关填写
    max_tokens: int  # 这次调用最多输出多少，输入和输出合计不超过上下文容量

    def report(self, item: dict[str, Any]) -> None: ...

    def delta(self, text: str) -> None: ...

    async def complete(self, content: str) -> None: ...


class ModelLimits(Protocol):
    model: str
    max_tokens: int
    context_window: int


class ModelCalls(Protocol):
    """把模型调用的过程写成运行事件，并估算输入的 token 数。"""

    def call(self, agent: Agent, role: str, limits: ModelLimits, messages: list[dict[str, Any]],
             tools: Sequence[Tool] = (), *, measured: bool = True) -> AbstractAsyncContextManager[ModelCall]: ...

    def input_tokens(self, agent: Agent, messages: list[dict[str, Any]], tools: Sequence[Tool] = ()) -> int: ...

    async def confirm_retry(self, agent: Agent) -> None:
        """压缩失败并且输入放不下时询问用户；用户不重试则取消任务。"""
        ...


class ReasoningEvents(Protocol):
    """推理过程的运行事件，由推理循环在对应的时刻调用。没有内容的思考不会发出事件。"""

    async def think(self, agent: Agent, text: str) -> None: ...

    async def tool_reasoning(self, agent: Agent, tool_name: str, arguments: Any, reasoning: str) -> None: ...

    async def finish(self, agent: Agent, final: str, reason: str) -> None:
        """结束智能体这一轮的任务并发出结果。"""
        ...

    async def plan_generated(self, planner: Agent, data: dict[str, Any]) -> None: ...

    async def replan_decided(self, planner: Agent, data: dict[str, Any]) -> None: ...


class Guidance(Protocol):
    async def collect(self, agent: Agent) -> list[str]:
        """取出运行中新收到的消息，每次调用模型前使用。返回的文字已经写明是谁发来的，并记在 agent.guidance 里。"""
        ...


class AgentTextModel(Protocol):
    """替某个智能体做一次不带工具的补全，过程写成运行事件。"""

    def limits(self, agent: Agent) -> ModelLimits: ...

    async def complete(self, agent: Agent, messages: list[dict[str, Any]], *, role: str,
                       max_tokens: int | None = None) -> str: ...


class AgentRunner(Protocol):
    """推理循环。原生工具调用和 JSON 方式各有一个实现。"""

    async def run(self, agent: Agent) -> None:
        """agent.begin 已经调用过；结束时由实现调用 agent.finish。"""
        ...

    async def generate_plan(self, planner: Agent, executor_ids: list[str]) -> list[dict]: ...

    async def replan(self, planner: Agent) -> dict[str, Any]: ...


class ImageRuntime(Protocol):
    """在一次任务内读取、校验并缓存图片。"""

    def scope(self) -> AbstractAsyncContextManager[Any]: ...

    async def load(self, images: list[ImageReference], work_path: str) -> list[str]: ...


class Span(Protocol):
    def finish(self, output: Any = None, *, success: bool = True, usage: dict[str, int] | None = None) -> None: ...


class Observer(Protocol):
    """运行监控。没有配置时什么也不做，出错也不影响运行。"""

    def run(self, record: dict[str, Any]) -> AbstractContextManager[Span]: ...

    def agent(self, agent: Agent, phase: str) -> AbstractContextManager[Span]: ...

    def tool(self, agent: Agent, name: str, arguments: dict[str, Any]) -> AbstractContextManager[Span]: ...

    def generation(self, agent: Agent, role: str, model: str,
                   messages: list[dict[str, Any]]) -> AbstractContextManager[Span]: ...

    def close(self) -> None: ...
