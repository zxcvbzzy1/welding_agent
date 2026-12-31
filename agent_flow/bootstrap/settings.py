"""读取 agent_flow.yaml。写错字段名会直接报错，缺少必填项时拒绝启动。"""
from __future__ import annotations

from ipaddress import ip_address
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

MIN_TOKEN_LENGTH = 32


class SettingsError(ValueError):
    pass


class Section(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class GrpcSettings(Section):
    listen: str = "127.0.0.1:50051"
    token: str = ""
    # PEM 文件路径。不在本机监听时必须填写。
    tls_cert: str = ""
    tls_key: str = ""

    def local(self) -> bool:
        host = self.listen.rpartition(":")[0].strip("[]")
        try:
            return ip_address(host).is_loopback
        except ValueError:
            return host == "localhost"


class MongoSettings(Section):
    url: str = "mongodb://127.0.0.1:27017"
    database: str = "agentflow_dev"


class RedisSettings(Section):
    url: str = ""
    key_prefix: str = ""
    # 每隔多少秒把运行事件成批写入 MongoDB，攒够 500 条时提前写。
    archive_interval: float = Field(default=60, gt=0)


class ProviderSettings(Section):
    base_url: str = ""
    model: str = ""
    # 能看图片的智能体使用的模型，留空时与 model 相同。
    vision_model: str = ""
    api_key: str = ""
    max_tokens: int = Field(default=131072, gt=0)
    context_window: int = Field(default=0, ge=0)


class LlmSettings(Section):
    default: str = "deepseek"
    providers: dict[str, ProviderSettings] = {}

    def selected(self) -> ProviderSettings:
        return self.providers[self.default]


class RunnerSettings(Section):
    max_turns: int = Field(default=100, gt=0)
    max_parallel_agents: int = Field(default=3, gt=0)
    max_delegations: int = Field(default=10, ge=0)
    max_replan_rounds: int = Field(default=3, ge=0)


class WorkspaceSettings(Section):
    root: Path = Path("../../AgentHub-workspaces")
    # 允许用户选择的本机已有目录，必须位于这些目录之内。
    allowed_roots: list[Path] = []


class StorageSettings(Section):
    root: Path = Path("../data/agent_flow")


class MemorySettings(Section):
    typesafe_api_key: str = ""
    jev_model: str = "jev-latest"
    # 提取记忆的模型，留空时使用 llm.default 的配置。
    model: str = ""
    base_url: str = ""
    api_key: str = ""
    extraction_input_budget: int = Field(default=12000, gt=0)
    document_input_budget: int = Field(default=12000, gt=0)
    document_token_budget: int = Field(default=4000, gt=0)


class TrainingSettings(Section):
    # 保存每次模型调用的完整过程，关闭后新的任务不能导出训练数据。
    record: bool = True


class EmbeddingSettings(Section):
    """向量服务，使用 OpenAI 兼容的 /embeddings 接口。base_url 留空时只用关键词检索。"""

    base_url: str = ""
    model: str = ""
    api_key: str = ""


class KnowledgeSettings(Section):
    embedding: EmbeddingSettings = EmbeddingSettings()


class CameraSettings(Section):
    """相机微服务，代码在 camera_serve。"""

    base_url: str = "http://10.42.0.1:7899"
    # 有多台相机时指定序列号，留空时使用发现的第一台。
    serial_number: str = ""


class RobotSettings(Section):
    ip: str = "192.168.58.2"


class WeldServiceSettings(Section):
    """提取焊缝和仿真轨迹的计算服务。"""

    url: str = "http://100.82.31.1:18800"
    # 等待一次计算的最长秒数。
    timeout: float = Field(default=3600, gt=0)


class WeldingSettings(Section):
    camera: CameraSettings = CameraSettings()
    robot: RobotSettings = RobotSettings()
    service: WeldServiceSettings = WeldServiceSettings()
    # 除工作目录外，允许展示这些目录里的点云。
    point_cloud_roots: list[Path] = []


class LangfuseSettings(Section):
    base_url: str = ""
    public_key: str = ""
    secret_key: str = ""
    content: Literal["full", "metadata"] = "metadata"


class Settings(Section):
    env: Literal["dev", "prod"]
    grpc: GrpcSettings = GrpcSettings()
    mongo: MongoSettings = MongoSettings()
    redis: RedisSettings = RedisSettings()
    llm: LlmSettings = LlmSettings()
    runner: RunnerSettings = RunnerSettings()
    workspace: WorkspaceSettings = WorkspaceSettings()
    storage: StorageSettings = StorageSettings()
    memory: MemorySettings = MemorySettings()
    knowledge: KnowledgeSettings = KnowledgeSettings()
    training: TrainingSettings = TrainingSettings()
    welding: WeldingSettings = WeldingSettings()
    langfuse: LangfuseSettings = LangfuseSettings()

    @model_validator(mode="after")
    def check(self) -> Settings:
        problems = []
        if len(self.grpc.token) < MIN_TOKEN_LENGTH:
            problems.append(f"grpc.token 至少需要 {MIN_TOKEN_LENGTH} 个字符，并与 im_server 相同")
        if bool(self.grpc.tls_cert) != bool(self.grpc.tls_key):
            problems.append("grpc.tls_cert 和 grpc.tls_key 必须同时填写")
        if not self.grpc.local() and not self.grpc.tls_cert:
            problems.append("grpc.listen 不是本机地址时，必须填写 grpc.tls_cert 和 grpc.tls_key")
        if not self.redis.url or not self.redis.key_prefix:
            problems.append("必须填写 redis.url 和 redis.key_prefix")
        if self.llm.default not in self.llm.providers:
            problems.append(f"llm.providers 里没有 {self.llm.default}")
        elif not self.llm.selected().base_url or not self.llm.selected().model:
            problems.append(f"必须填写 llm.providers.{self.llm.default} 的 base_url 和 model")
        if bool(self.knowledge.embedding.base_url) != bool(self.knowledge.embedding.model):
            problems.append("knowledge.embedding 的 base_url 和 model 必须同时填写")
        if self.langfuse.base_url and not (self.langfuse.public_key and self.langfuse.secret_key):
            problems.append("填写 langfuse.base_url 后，必须同时填写 public_key 和 secret_key")
        if self.env == "prod" and self.langfuse.base_url and self.langfuse.content == "full":
            problems.append("生产环境的 langfuse.content 只能是 metadata")
        if problems:
            raise ValueError("；".join(problems))
        return self

    def located(self, base: Path) -> Settings:
        """相对路径以配置文件所在目录为准，与启动时的当前目录无关。"""
        def path(value: Path | str) -> Path:
            return (base / Path(value).expanduser()).resolve()

        def text(value: str) -> str:
            return str(path(value)) if value else ""

        return self.model_copy(update={
            "grpc": self.grpc.model_copy(update={"tls_cert": text(self.grpc.tls_cert), "tls_key": text(self.grpc.tls_key)}),
            "workspace": self.workspace.model_copy(update={
                "root": path(self.workspace.root), "allowed_roots": [path(root) for root in self.workspace.allowed_roots]}),
            "storage": self.storage.model_copy(update={"root": path(self.storage.root)}),
            "welding": self.welding.model_copy(update={
                "point_cloud_roots": [path(root) for root in self.welding.point_cloud_roots]}),
        })

    def secrets(self) -> list[str]:
        """上报监控数据前需要遮盖的值。"""
        return [value for value in (self.grpc.token, self.redis.url, self.mongo.url, self.memory.api_key,
                                    self.memory.typesafe_api_key, self.knowledge.embedding.api_key,
                                    self.langfuse.secret_key,
                                    *(item.api_key for item in self.llm.providers.values())) if value]


def load_settings(path: Path) -> Settings:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise SettingsError(f"无法读取配置文件 {path}：{exc.strerror}") from exc
    except yaml.YAMLError as exc:
        raise SettingsError(f"配置文件 {path} 不是正确的 YAML") from exc
    try:
        return Settings.model_validate(data or {}).located(path.resolve().parent)
    except ValidationError as exc:
        # 只列出位置和原因，不输出填写的值，避免密钥进入日志。
        details = "；".join(f"{'.'.join(map(str, item['loc'])) or '配置'}: {item['msg']}" for item in exc.errors())
        raise SettingsError(f"配置文件 {path} 有误：{details}") from None
