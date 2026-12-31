"""创建 gRPC 服务端并注册全部服务。"""
from __future__ import annotations

from dataclasses import dataclass

import grpc
from grpc_health.v1 import health_pb2, health_pb2_grpc
from grpc_health.v1.health import aio as health_aio

from application.catalog.agents import AgentCatalogService
from application.catalog.skills import SkillService
from application.contexts.service import ContextService
from application.deployments.service import DeploymentService
from application.events import HumanConfirmationService
from application.execution.guidance import GuidanceService
from application.knowledge.retrieval import KnowledgeRetriever
from application.knowledge.service import KnowledgeService
from application.memory.management import MemoryManagementService
from application.metrics.service import ModelPerformanceService
from application.permissions import PermissionService
from application.runs.answers import QuestionAnswerService
from application.runs.service import RunService
from application.training.service import TrainingExportService
from application.welding.previews import WeldingPreviews
from application.workspaces.edits import FileEditService
from application.workspaces.inputs import InputFileService
from application.workspaces.service import WorkspaceService
from gen.agentflow.v1 import (
    catalog_pb2_grpc,
    knowledge_pb2_grpc,
    memory_pb2_grpc,
    metrics_pb2_grpc,
    permission_pb2_grpc,
    run_pb2_grpc,
    skill_pb2_grpc,
    training_pb2_grpc,
    welding_pb2_grpc,
    workspace_pb2_grpc,
)
from rpc.catalog import CatalogServicer
from rpc.interceptor import ServiceInterceptor
from rpc.knowledge import KnowledgeServicer
from rpc.memory import MemoryServicer
from rpc.metrics import MetricsServicer
from rpc.permissions import PermissionServicer
from rpc.runs import RunServicer
from rpc.skills import SkillServicer
from rpc.training import TrainingServicer
from rpc.welding import WeldingServicer
from rpc.workspaces import WorkspaceServicer

STOP_GRACE = 5
MAX_MESSAGE_BYTES = 32 * 1024 * 1024
_OPTIONS = (
    ("grpc.max_receive_message_length", MAX_MESSAGE_BYTES), ("grpc.max_send_message_length", MAX_MESSAGE_BYTES),
    # 观察运行的连接可能长时间没有数据，允许客户端用 keepalive 检测断线。
    ("grpc.keepalive_permit_without_calls", 1), ("grpc.http2.min_ping_interval_without_data_ms", 10_000),
    ("grpc.http2.max_ping_strikes", 0), ("grpc.so_reuseport", 0))


@dataclass(frozen=True)
class Services:
    """rpc 层调用的全部应用服务。"""

    runs: RunService
    confirmations: HumanConfirmationService
    permissions: PermissionService
    answers: QuestionAnswerService
    guidance: GuidanceService
    agents: AgentCatalogService
    contexts: ContextService
    skills: SkillService
    knowledge: KnowledgeService
    retriever: KnowledgeRetriever
    memory: MemoryManagementService
    performance: ModelPerformanceService
    training: TrainingExportService
    workspaces: WorkspaceService
    edits: FileEditService
    inputs: InputFileService
    deployments: DeploymentService
    previews: WeldingPreviews


@dataclass(frozen=True)
class Tls:
    certificate: bytes
    key: bytes


class RpcServer:
    def __init__(self, services: Services, *, token: str, listen: str, tls: Tls | None = None,
                 unavailable: tuple[type[Exception], ...] = ()):
        self._server = grpc.aio.server(interceptors=[ServiceInterceptor(token, unavailable)], options=_OPTIONS)
        self._health = health_aio.HealthServicer()
        self._register(services)
        if tls is None:
            self.port = self._server.add_insecure_port(listen)
        else:
            credentials = grpc.ssl_server_credentials([(tls.key, tls.certificate)])
            self.port = self._server.add_secure_port(listen, credentials)

    def _register(self, item: Services) -> None:
        server = self._server
        run_pb2_grpc.add_RunServiceServicer_to_server(RunServicer(item.runs, item.confirmations, item.answers, item.guidance), server)
        catalog_pb2_grpc.add_CatalogServiceServicer_to_server(
            CatalogServicer(item.agents, item.contexts, item.runs), server)
        knowledge_pb2_grpc.add_KnowledgeServiceServicer_to_server(KnowledgeServicer(item.knowledge, item.retriever), server)
        memory_pb2_grpc.add_MemoryServiceServicer_to_server(MemoryServicer(item.memory), server)
        metrics_pb2_grpc.add_MetricsServiceServicer_to_server(MetricsServicer(item.performance), server)
        permission_pb2_grpc.add_PermissionServiceServicer_to_server(PermissionServicer(item.permissions), server)
        skill_pb2_grpc.add_SkillServiceServicer_to_server(SkillServicer(item.skills), server)
        training_pb2_grpc.add_TrainingServiceServicer_to_server(TrainingServicer(item.training), server)
        welding_pb2_grpc.add_WeldingServiceServicer_to_server(WeldingServicer(item.previews), server)
        workspace_pb2_grpc.add_WorkspaceServiceServicer_to_server(
            WorkspaceServicer(item.workspaces, item.edits, item.inputs, item.deployments), server)
        health_pb2_grpc.add_HealthServicer_to_server(self._health, server)

    async def start(self) -> None:
        await self._server.start()
        await self._health.set("", health_pb2.HealthCheckResponse.SERVING)

    async def stop(self) -> None:
        """先报告不可用，再等待进行中的调用结束。"""
        await self._health.enter_graceful_shutdown()
        await self._server.stop(STOP_GRACE)
