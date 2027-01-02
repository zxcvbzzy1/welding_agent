"""创建全部对象并按依赖关系连接。只有这里知道每个接口用的是哪个实现。"""
from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from application.catalog.agents import AgentCatalogService
from application.catalog.skills import SkillService
from application.contexts.factory import ContextEngineFactory
from application.contexts.service import ContextService
from application.deployments.service import DeploymentService
from application.events import HumanConfirmationService, RunEvents
from application.execution.assembler import AgentAssembler
from application.execution.compaction import ContextCompactor
from application.execution.context_snapshot import ContextSnapshots
from application.execution.delegation import DelegationService
from application.execution.executor import AgentExecutionService
from application.execution.guidance import GuidanceService
from application.execution.model_calls import ModelCallReporter
from application.execution.questions import SystemQuestions
from application.execution.reasoning import ReasoningReporter
from application.memory.commands import MemoryCommandService
from application.memory.coordinator import RunMemoryCoordinator
from application.memory.management import MemoryManagementService
from application.metrics.service import ModelPerformanceService
from application.permissions import PermissionService
from application.ports.agents import Observer
from application.ports.knowledge import Embedder
from application.runs.answers import QuestionAnswerService
from application.runs.executor import RunExecutor, RunLimits
from application.runs.service import RunService
from application.runs.state import RunStates
from application.tooling.invoker import ToolInvoker
from application.tooling.registry import ToolRegistry
from application.training.recorder import TrainingRecorder
from application.training.service import TrainingExportService
from application.workspaces.edits import FileEditService
from application.workspaces.inputs import InputFileService
from application.workspaces.service import WorkspaceService
from bootstrap.agent_runner import TOOL_CALL_MODE, ToolCallMode, build_agent_runner
from bootstrap.knowledge import build_embedder, build_knowledge
from bootstrap.long_memory import build_long_memory
from bootstrap.models import build_models
from bootstrap.observability import build_observer
from bootstrap.settings import Settings
from bootstrap.tools import register_tools
from bootstrap.welding import build_welding
from domain.skill.registry import SkillRegistry
from domain.skill.retriever import BM25SkillRetriever
from infra.deploy.files import LocalDeploymentFiles
from infra.deploy.process import LocalServiceProcess
from infra.files.work_files import LocalWorkFiles
from infra.llm.images import ImageRuntime
from infra.llm.text_model import ModelDirectory, StreamingTextModel
from infra.memory.pages import MongoMemoryPages
from infra.memory.settings import MongoMemorySettings
from infra.observability.secrets import SecretMask
from infra.persistence.model_calls import MongoModelCalls
from infra.persistence.mongodb import DocumentStore
from infra.persistence.repositories import (
    MongoAgents,
    MongoContextLayouts,
    MongoContexts,
    MongoContextSnapshots,
    MongoInputFiles,
    MongoPermissions,
    MongoRuns,
    MongoWorkspaces,
)
from infra.persistence.training_turns import MongoTrainingTurns
from infra.runtime.redis_runtime import RedisRuntime
from infra.shell.process import LocalShell
from infra.skills.files import SkillFileStore
from infra.storage.inputs import LocalFileStore
from infra.storage.training import LocalTrainingImages
from infra.storage.workspaces import LocalWorkspaceStorage
from rpc.server import Services

log = logging.getLogger(__name__)
BUILTIN_SKILLS = Path(__file__).resolve().parents[1] / "skills"


class Container:
    def __init__(self, settings: Settings, *, models: ModelDirectory | None = None, observer: Observer | None = None,
                 embedder: Embedder | None = None, mode: ToolCallMode = TOOL_CALL_MODE):
        """models、observer 和 embedder 只在测试时传入。"""
        self.settings = settings
        self.store = DocumentStore(settings.mongo.url, settings.mongo.database)
        self.runtime = RedisRuntime(self.store, url=settings.redis.url, prefix=settings.redis.key_prefix,
                                    archive_interval=settings.redis.archive_interval)
        self.models = models or build_models(settings.llm)
        self.observer = observer or build_observer(settings, automatic=mode is ToolCallMode.NATIVE)
        self._mode, self._data = mode, settings.storage.root.resolve()
        self.runs = MongoRuns(self.store)
        self.events = RunEvents(self.runtime, self.runs)
        self.registry = ToolRegistry()
        self.confirmations = HumanConfirmationService(self.runtime, self.events, self.runs)
        self.permissions = PermissionService(
            MongoPermissions(self.store), self.confirmations, self.registry.approval_configurable,
            self.registry.always_confirm)
        self.invoker = ToolInvoker(self.registry, self.events, self.confirmations, self.permissions, self.observer)
        self._build_catalog()
        self._build_workspaces()
        self._build_memory()
        self.knowledge = build_knowledge(embedder or build_embedder(settings.knowledge.embedding), self.store,
                                         self._data / "knowledge")
        self._build_execution()

    def _build_catalog(self) -> None:
        agents = MongoAgents(self.store)
        self.contexts = ContextService(MongoContexts(self.store), agents, MongoContextLayouts(self.store),
                                       ContextEngineFactory(self.registry))
        self.agents = AgentCatalogService(agents, self.contexts, self.registry)
        skills = SkillRegistry()
        self.skills = SkillService(SkillFileStore(BUILTIN_SKILLS, self._data / "skills"), skills)
        self.retriever = BM25SkillRetriever(skills)

    def _build_workspaces(self) -> None:
        config = self.settings.workspace
        storage = LocalWorkspaceStorage(config.root, config.allowed_roots)
        self.workspaces = WorkspaceService(MongoWorkspaces(self.store), storage)
        self.edits = FileEditService(self.workspaces, storage)
        self.inputs = InputFileService(MongoInputFiles(self.store), LocalFileStore(self._data / "inputs"))
        self.deployments = DeploymentService(LocalDeploymentFiles(self._data / "deployments"), LocalServiceProcess)
        self.welding = build_welding(self.settings.welding, self._data / "welding")

    def _build_memory(self) -> None:
        preferences = MongoMemorySettings(self.store)
        self.long_memory = build_long_memory(self.settings, self.store, preferences, self._data / "long_memory")
        self.memory = self.long_memory.service
        self.memory_management = MemoryManagementService(self.memory, self.long_memory.processing,
                                                         MongoMemoryPages(self.store), preferences)

    def _build_execution(self) -> None:
        limits, observer = self.settings.runner, self.observer
        questions = SystemQuestions(self.invoker)
        snapshots = ContextSnapshots(MongoContextSnapshots(self.store))
        self.model_calls = MongoModelCalls(self.store)
        self.performance = ModelPerformanceService(self.model_calls)
        calls = ModelCallReporter(self.events, questions, snapshots, self.performance)
        turns = MongoTrainingTurns(self.store)
        training_images = LocalTrainingImages(self._data / "training")
        self.recorder = TrainingRecorder(turns, training_images, enabled=self.settings.training.record)
        # 遮盖规则和上报监控数据时相同。
        self.training = TrainingExportService(self.runs, turns, self.events.list, SecretMask(self.settings.secrets()),
                                              self.inputs, training_images, self.recorder.flush)
        text = StreamingTextModel(self.models, calls, observer)
        images = ImageRuntime(self.models.vision, resolve_upload=self.inputs.exposed_path,
                              keep=self.recorder.keep_image)
        self.guidance = GuidanceService(self.runtime, self.events, self.runs, self.inputs, images)
        runner = build_agent_runner(self._mode, models=self.models, calls=calls,
                                    events=ReasoningReporter(self.events), tools=self.invoker, observer=observer,
                                    recorder=self.recorder, guidance=self.guidance, max_turns=limits.max_turns,
                                    tracing=bool(self.settings.langfuse.base_url))
        executor = AgentExecutionService(runner, images, self.retriever)
        assembler = AgentAssembler(self.contexts, ContextCompactor(text, self.events))
        register_tools(
            self.registry, shell=LocalShell(self.settings.workspace.root), files=LocalWorkFiles(), skills=self.retriever,
            edits=self.edits, deployments=self.deployments, executor=executor, confirmations=self.confirmations,
            memory=MemoryCommandService(self.memory, self.runs),
            delegation=DelegationService(assembler, executor, self.events, observer), knowledge=self.knowledge.retriever,
            welding=self.welding)
        coordinator = RunMemoryCoordinator(self.memory, self.runs, self.events)
        states = RunStates(self.runs, self.runtime, coordinator, snapshots, self.recorder)
        self.run_service = RunService(
            runs=self.runs, states=states, events=self.events, log=self.runtime, control=self.runtime,
            confirmations=self.confirmations, agents=self.agents, workspaces=self.workspaces, snapshots=snapshots,
            executor=RunExecutor(
                states=states, events=self.events, control=self.runtime, agents=self.agents, assembler=assembler,
                executor=executor, runner=runner, model=text, calls=calls, images=images, inputs=self.inputs, memory=coordinator,
                questions=questions, observer=observer, knowledge=self.knowledge.service,
                build_step_context=self.contexts.build_engine,
                limits=RunLimits(limits.max_parallel_agents, limits.max_delegations, limits.max_replan_rounds)))

    # ── 启动和停止 ───────────────────────────────────────────────

    def services(self) -> Services:
        return Services(
            runs=self.run_service, guidance=self.guidance, confirmations=self.confirmations,
            permissions=self.permissions, agents=self.agents, contexts=self.contexts,
            answers=QuestionAnswerService(self.runs, self.inputs, self.confirmations),
            skills=self.skills, knowledge=self.knowledge.service, retriever=self.knowledge.retriever,
            memory=self.memory_management, performance=self.performance, training=self.training, workspaces=self.workspaces,
            edits=self.edits, inputs=self.inputs, deployments=self.deployments, previews=self.welding.previews)

    async def start(self) -> None:
        await asyncio.to_thread(self.agents.ensure_defaults)
        await asyncio.to_thread(self.skills.load)
        await self.performance.prepare()
        await self.runtime.start()
        await self.deployments.start()
        await self.long_memory.processing.start()
        await self.long_memory.documents.start()
        await asyncio.to_thread(self.knowledge.service.resume_deletions)
        await self.knowledge.processor.start()

    async def close(self) -> None:
        """先停止运行中的任务，再关闭它们依赖的连接。某一步出错不影响后面的步骤。"""
        for name, step in (("runs", self.runtime.close), ("deployments", self.deployments.close),
                           ("knowledge", self.knowledge.processor.close),
                           ("memory documents", self.long_memory.documents.close),
                           ("memory processing", self.long_memory.processing.close), ("text model", self.models.text.close),
                           ("vision model", self.models.vision.close), ("model calls", self.model_calls.close)):
            try:
                await step()
            except Exception:
                log.exception("Could not close %s", name)
        self.knowledge.retriever.close()
        await asyncio.to_thread(self.observer.close)
        await asyncio.to_thread(self.store.close)
