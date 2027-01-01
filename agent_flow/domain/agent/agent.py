"""运行中的智能体：身份、状态和短期记忆。推理循环由 AgentRunner 实现。"""
from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from typing import Any, Protocol

from domain.agent.artifacts import CreatedArtifact
from domain.agent.definition import AgentDefinition
from domain.agent.delegation import DelegationScope
from domain.agent.images import ImageReference
from domain.agent.prompts import executor_prompt, planner_role
from domain.ctx import ContextProvider, Ctx
from domain.ctx_data import RunScope, TaskData


class AgentMemory(Protocol):
    """智能体用到的短期记忆。"""

    def store(self, field: str, key: str, raw: str) -> int: ...

    def count(self, field: str, key: str) -> int: ...

    def clear_field(self, field: str) -> None: ...


class AgentContext(Protocol):
    """智能体用到的上下文引擎。"""

    providers: list[ContextProvider]

    def get_memory(self) -> AgentMemory: ...


class Agent:
    """一次运行专用的实例，不在运行之间共享。"""

    def __init__(self, definition: AgentDefinition, context: AgentContext, run: RunScope, *,
                 parent_agent_id: str = "", temporary: bool = False):
        self.definition = definition
        self.context_engine = context
        self.ctx = Ctx(run)
        self.parent_agent_id = parent_agent_id
        self.temporary = temporary
        # 附加在角色提示词后面的规则。
        self.guides: list[str] = []
        self.delegation: DelegationScope | None = None
        self.skill_recall_enabled = definition.agent_type == "executor"
        # 任务内已经加载的图片：引用 -> 模型服务的文件编号。
        self.image_files: dict[ImageReference, str] = {}
        # 这一轮任务里自己创建的产物，不包括被请来的智能体创建的。
        self.artifacts: list[CreatedArtifact] = []
        # 返回文字表示还不能结束，文字会作为提示交给模型。
        self.completion_check: Callable[[], str | None] | None = None
        # 运行中收到并且已经读到的消息，同一次运行后面的推理也要看到。None 表示不接收，只有主智能体接收。
        self.guidance: list[str] | None = None

    @property
    def run(self) -> RunScope:
        return self.ctx.run

    @property
    def run_id(self) -> str:
        return self.run.run_id

    @property
    def work_path(self) -> str:
        return self.run.work_path

    @property
    def id(self) -> str:
        return self.definition.agent_id

    @property
    def name(self) -> str:
        return self.definition.name

    @property
    def description(self) -> str:
        return self.definition.description

    @property
    def agent_type(self) -> str:
        return self.definition.agent_type

    @property
    def visual(self) -> bool:
        return self.definition.model_kind == "vlm"

    @property
    def memory(self) -> AgentMemory:
        return self.context_engine.get_memory()

    def identity(self) -> dict[str, Any]:
        """每个运行事件都带上的身份信息。"""
        item = {"agent_id": self.id, "agent_name": self.name, "agent_type": self.agent_type}
        if self.parent_agent_id:
            item["parent_agent_id"] = self.parent_agent_id
        if self.temporary:
            item["temporary"] = True
        return item

    def system_prompt(self) -> str:
        if self.agent_type == "planner":
            text = planner_role(self.definition.role_prompt, self.work_path)
        else:
            text = executor_prompt(self.definition.role_prompt, self.work_path, visual=self.visual)
        return "\n\n".join([text, *self.guides])

    # ── 一轮任务的开始与结束 ─────────────────────────────────────

    def begin(self, prompt: str, *, keep_history: bool) -> None:
        self.memory.clear_field("tool_respond")
        self.memory.clear_field("skill")
        if not keep_history:
            self.memory.clear_field("agent_history")
        self.image_files.clear()
        self.artifacts.clear()
        self.ctx.task = TaskData(prompt=prompt)

    def finish(self, final: str, reason: str = "") -> None:
        self.ctx.task = replace(self.ctx.task, is_finished=True, final=final or reason, finish_reason=reason)

    def remember_dialogue(self, prompt: str, final: str) -> None:
        if prompt or final:
            self.memory.store("agent_history", "dialogue", f"### 一轮对话\n用户：{prompt}\nAgent：{final}\n")

    # ── 记忆 ─────────────────────────────────────────────────────

    def record_tool(self, tool_name: str, arguments: dict, respond: str, *, success: bool,
                    think: str = "", reasoning: str = "") -> None:
        """把思考、调用和结果拼成一条记录，后续推理能看到自己调用过什么。"""
        try:
            args_text = json.dumps(arguments, ensure_ascii=False)
        except (TypeError, ValueError):
            args_text = str(arguments)
        self.memory.store("tool_respond", tool_name,
            f"[Thought] {think.strip()}\n[Action] {tool_name}  | 理由: {reasoning}\n"
            f"[Args] {args_text}\n[Observation] {respond}")
        task = self.ctx.task
        self.ctx.task = replace(task, tool_history=(*task.tool_history, tool_name), last_tool_ok=success,
                                retry=0 if success else task.retry + 1)

    def record_error(self, key: str, text: str) -> None:
        self.memory.store("error", key, text)

    def merge_recalled_skills(self, hits) -> int:
        """召回的技能按编号去重后写入记忆，返回新增条数。"""
        added = 0
        for hit in hits or []:
            if self.memory.count("skill", hit.skill.id):
                continue
            self.memory.store("skill", hit.skill.id, hit.skill.context_block())
            added += 1
        return added

    # ── 上下文和工具 ─────────────────────────────────────────────

    def tool_names(self) -> list[str]:
        """上下文允许使用的工具，顺序与工具表一致。"""
        return list(dict.fromkeys(name for provider in self.context_engine.providers
                                  if provider.enabled and provider.name == "available_tools"
                                  for name in provider.names()))

    def restrict_tools(self, allowed: set[str]) -> None:
        for provider in self.context_engine.providers:
            if provider.name == "available_tools":
                provider.restrict(allowed)

    def grant_tools(self, *names: str) -> None:
        for provider in self.context_engine.providers:
            if provider.name == "available_tools":
                provider.enabled = True
                provider.grant(*names)
                return
        raise ValueError("上下文里没有可用工具一节")
