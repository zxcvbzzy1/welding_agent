"""全部工具的登记表。新增工具时在这里加一行，顺序就是提供给模型的顺序。"""
from __future__ import annotations

from application.deployments.service import DeploymentService
from application.events import HumanConfirmationService
from application.execution.delegation import DelegationService
from application.execution.executor import AgentExecutionService
from application.knowledge.retrieval import KnowledgeRetriever
from application.memory.commands import MemoryCommandService
from application.ports.tools import Shell, WorkFiles
from application.tooling.builtin.agent_tools import (
    ask_user_tool,
    delegate_agent_tool,
    load_images_tool,
    manage_memory_tool,
    recall_skill_tool,
)
from application.tooling.builtin.artifacts import inline_artifact_tool
from application.tooling.builtin.bash import bash_tool
from application.tooling.builtin.conversations import (
    create_conversation_tool,
    read_conversation_tool,
    send_conversation_message_tool,
)
from application.tooling.builtin.creation import create_agent_tool
from application.tooling.builtin.deploy import deploy_tool
from application.tooling.builtin.diff_editor import diff_editor_tool
from application.tooling.builtin.file import file_tool
from application.tooling.builtin.knowledge import read_knowledge_tool, search_knowledge_tool
from application.tooling.builtin.messages import send_user_message_tool
from application.tooling.builtin.welding import welding_tools
from application.tooling.registry import ToolRegistry
from application.workspaces.edits import FileEditService
from bootstrap.welding import Welding
from domain.skill.retriever import BaseSkillRetriever


def register_tools(registry: ToolRegistry, *, shell: Shell, files: WorkFiles, skills: BaseSkillRetriever,
                   edits: FileEditService, deployments: DeploymentService, executor: AgentExecutionService,
                   confirmations: HumanConfirmationService, memory: MemoryCommandService, delegation: DelegationService,
                   knowledge: KnowledgeRetriever, welding: Welding) -> None:
    for binding in (
            bash_tool(shell),
            file_tool(files),
            recall_skill_tool(skills),
            diff_editor_tool(edits),
            deploy_tool(deployments),
            inline_artifact_tool(welding.previews),
            load_images_tool(executor),
            ask_user_tool(confirmations),
            send_user_message_tool(),
            manage_memory_tool(memory),
            delegate_agent_tool(delegation),
            search_knowledge_tool(knowledge),
            read_knowledge_tool(knowledge),
            *welding_tools(welding.camera, welding.robot, welding.planner, welding.previews)):
        registry.add(binding)
    # 可以分配给新智能体的工具从前面已经登记的里面选。
    registry.add(create_agent_tool(confirmations, registry.tools()))
    for binding in (
            create_conversation_tool(confirmations),
            send_conversation_message_tool(confirmations),
            read_conversation_tool(confirmations)):
        registry.add(binding)
