"""按定义组装一次运行专用的智能体。"""
from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import replace
from typing import Any, Protocol

from application.execution.compaction import ContextCompactor
from domain.agent.agent import Agent
from domain.agent.definition import DEFAULT_EXECUTOR_ID, AgentDefinition
from domain.agent.plan.providers import DelegatesProvider, PeerConversationsProvider
from domain.agent.prompts import (
    ARTIFACT_GUIDE,
    DELEGATION_GUIDE,
    DISPATCH_GUIDE,
    PEER_GUIDE,
    TEMPORARY_ROLE,
    USER_MESSAGE_GUIDE,
)
from domain.context.context import ContextEngine
from domain.ctx import ContextProvider
from domain.ctx_data import Delegate, MaterialData, PeerConversation, RunScope
from domain.knowledge.providers import KnowledgeProvider
from domain.tool import (
    CONVERSATION_TOOLS,
    CREATE_CONVERSATION_TOOL,
    CREATION_TOOL,
    DELEGATE_TOOL,
    KNOWLEDGE_TOOLS,
    LOAD_IMAGES_TOOL,
    MEMORY_TOOL,
    USER_MESSAGE_TOOL,
)

MAX_REQUIRED_REMINDERS = 2
TEMPORARY_KINDS = {"react": "llm", "vlm": "vlm"}


class ContextBuilder(Protocol):
    def build_engine(self, context_id: str) -> ContextEngine: ...

    def build_for(self, definition: AgentDefinition, owner_id: str) -> ContextEngine: ...


def _insert_after_tools(agent: Agent, provider: ContextProvider) -> None:
    providers = agent.context_engine.providers
    position = next((index + 1 for index, item in enumerate(providers) if item.name == "available_tools"), 0)
    providers.insert(position, provider)


class AgentAssembler:
    def __init__(self, contexts: ContextBuilder, compactor: ContextCompactor):
        self._contexts, self._compactor = contexts, compactor

    def build(self, definition: AgentDefinition, run: RunScope, *, history: Sequence[dict[str, Any]] = (),
              parent: Agent | None = None, lead: bool = False) -> Agent:
        """用户创建的智能体。被别人请来时传入 parent，它不能再请别人。lead 表示由它直接带队完成任务。"""
        agent = Agent(definition, self._contexts.build_for(definition, run.owner_id), run,
                      parent_agent_id=parent.id if parent else "")
        agent.ctx.material = MaterialData(pinned=run.pinned_context, memory=run.memory.content)
        if run.memory_enabled:
            agent.grant_tools(MEMORY_TOOL)
        for message in history:
            role = "用户" if message.get("role") == "user" else message.get("name") or "Agent"
            agent.memory.store("agent_history", "dialogue", f"### 历史消息\n{role}：{message.get('content', '')}")
        self._finish(agent, creation=lead and definition.agent_id != DEFAULT_EXECUTOR_ID)
        return agent

    def build_temporary(self, kind: str, parent: Agent) -> Agent:
        """临时智能体不继承聊天历史、固定上下文和长期记忆，始终使用默认顺序，工具不超过请它的智能体。"""
        definition = AgentDefinition(
            agent_id=f"delegate_{uuid.uuid4().hex}", name=f"{parent.name} / {kind}", agent_type="executor",
            context_id=DEFAULT_EXECUTOR_ID, role_prompt=TEMPORARY_ROLE,
            metadata={"model_kind": TEMPORARY_KINDS[kind], "tool_settings": parent.definition.tool_settings})
        agent = Agent(definition, self._contexts.build_engine(definition.context_id), parent.run,
                      parent_agent_id=parent.id, temporary=True)
        agent.restrict_tools(set(parent.tool_names()))
        self._finish(agent)
        return agent

    def _finish(self, agent: Agent, *, creation: bool = False) -> None:
        """创建工具只留给带队的智能体。默认执行者的工具范围包含所有分类，所以要单独排除。"""
        excluded = {DELEGATE_TOOL, LOAD_IMAGES_TOOL, USER_MESSAGE_TOOL, *KNOWLEDGE_TOOLS, *CONVERSATION_TOOLS}
        if not creation:
            excluded.add(CREATION_TOOL)
        agent.restrict_tools(set(agent.tool_names()) - excluded)
        if agent.run.knowledge and agent.agent_type == "executor":
            self._allow_knowledge(agent)
        if agent.visual:
            agent.grant_tools(LOAD_IMAGES_TOOL)
        self._compactor.bind(agent)

    @staticmethod
    def _allow_knowledge(agent: Agent) -> None:
        """只给执行者开放。会话没有选择知识库，或者里面还没有资料时，看不到这些工具。"""
        agent.grant_tools(*KNOWLEDGE_TOOLS)
        _insert_after_tools(agent, KnowledgeProvider())

    @staticmethod
    def allow_user_messages(agent: Agent) -> None:
        """只给主智能体开放：运行中能读到用户新发的消息，也能给用户发消息。"""
        agent.guidance = []
        agent.grant_tools(USER_MESSAGE_TOOL)
        agent.guides.append(USER_MESSAGE_GUIDE)

    @staticmethod
    def allow_conversations(agent: Agent, peers: Sequence[dict[str, Any]], *, dispatch: bool) -> None:
        """只给主智能体开放。peers 是同一组里的其他会话；子会话可以和它们互相发消息，但不能再派发。"""
        agent.grant_tools(*(name for name in CONVERSATION_TOOLS if dispatch or name != CREATE_CONVERSATION_TOOL))
        agent.ctx.material = replace(agent.ctx.material, peers=tuple(
            PeerConversation(item["conversation_id"], item["title"], bool(item.get("running")), bool(item.get("lead")))
            for item in peers))
        _insert_after_tools(agent, PeerConversationsProvider())
        agent.guides.append(DISPATCH_GUIDE if dispatch else PEER_GUIDE)

    @staticmethod
    def allow_delegation(agent: Agent) -> None:
        """只给主智能体开放。可选对象写进上下文，规则写进角色提示词。"""
        agent.grant_tools(DELEGATE_TOOL)
        scope = agent.delegation
        agent.ctx.material = replace(agent.ctx.material, delegates=tuple(
            Delegate(item.agent_id, item.name, item.description, item.agent_id in scope.required)
            for item in scope.available.values()))
        _insert_after_tools(agent, DelegatesProvider())
        # 回答由主智能体写，所以只有它需要知道怎样引用产物。
        agent.guides += [DELEGATION_GUIDE, ARTIFACT_GUIDE]

        reminders = 0

        def check() -> str | None:
            nonlocal reminders
            missing = scope.missing()
            # 提醒两次后仍不调用，就接受模型的结果，避免一直循环。
            if not missing or reminders >= MAX_REQUIRED_REMINDERS:
                return None
            reminders += 1
            names = "、".join(f"{item.name}（agent_id: {item.agent_id}）" for item in missing)
            return f"用户点名的智能体还没有参与：{names}。请先用 delegate_agent 请它们完成相应部分，再给出最终结果。"
        agent.completion_check = check
