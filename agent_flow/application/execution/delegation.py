"""主智能体请其他智能体参与。"""
from __future__ import annotations

from typing import Any

from application.events import RunEvents
from application.execution.assembler import TEMPORARY_KINDS, AgentAssembler
from application.execution.executor import AgentExecutionService
from application.ports.agents import Observer
from domain.agent.agent import Agent
from domain.agent.artifacts import artifact_list
from domain.agent.images import ImageReference
from domain.tool import ToolError


class DelegationService:
    def __init__(self, assembler: AgentAssembler, executor: AgentExecutionService, events: RunEvents,
                 observer: Observer):
        self._assembler, self._executor = assembler, executor
        self._events, self._observer = events, observer

    async def delegate(self, parent: Agent, *, task: str, agent_id: str = "", agent_type: str = "",
                       images: list[dict[str, Any]] | None = None) -> str:
        scope = parent.delegation
        if scope is None:
            raise ToolError("被请来的智能体不能再请别人")
        if not isinstance(task, str) or not task.strip():
            raise ToolError("必须提供非空 task")
        try:
            references = [ImageReference.parse(item) for item in images or []]
            child = self._create(parent, agent_id, agent_type)
            if references and not child.visual:
                raise ValueError("图片输入需要请能查看图片的智能体，例如 agent_type 为 vlm")
            slots = scope.reserve()
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
        scope.joined(child.id)
        async with slots:
            async with self._events.execution(child):
                with self._observer.agent(child, "execute"):
                    final = await self._executor.execute(child, task, images=references, keep_history=False)
        # 主智能体看不到对方的工具结果，要附上产物清单才能在回答里引用。
        artifacts = artifact_list(child.artifacts)
        return f"{final}\n\n{artifacts}" if artifacts else final

    def _create(self, parent: Agent, agent_id: str, agent_type: str) -> Agent:
        if bool(agent_id) == bool(agent_type):
            raise ValueError("agent_id 和 agent_type 必须且只能提供一个")
        if agent_id:
            return self._assembler.build(parent.delegation.resolve(agent_id), parent.run, parent=parent)
        if agent_type not in TEMPORARY_KINDS:
            raise ValueError("agent_type 必须是 react 或 vlm")
        return self._assembler.build_temporary(agent_type, parent)
