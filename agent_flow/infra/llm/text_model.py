"""按智能体选择模型，以及不带工具的补全。"""
from __future__ import annotations

from contextlib import aclosing
from typing import Any

from application.ports.agents import ModelCalls, Observer
from domain.agent.agent import Agent
from infra.llm.gateway import ModelGateway

INTERNAL_ROLES = frozenset({"context_compaction"})


class ModelDirectory:
    """能看图片的智能体使用视觉模型，其余使用默认模型。"""

    def __init__(self, text: ModelGateway, vision: ModelGateway):
        self.text, self.vision = text, vision

    def gateway(self, agent: Agent) -> ModelGateway:
        return self.vision if agent.visual else self.text


class StreamingTextModel:
    def __init__(self, models: ModelDirectory, calls: ModelCalls, observer: Observer):
        self._models, self._calls, self._observer = models, calls, observer

    def limits(self, agent: Agent) -> ModelGateway:
        return self._models.gateway(agent)

    async def complete(self, agent: Agent, messages: list[dict[str, Any]], *, role: str,
                       max_tokens: int | None = None) -> str:
        gateway = self._models.gateway(agent)
        with self._observer.generation(agent, role, gateway.model, messages) as span:
            async with self._calls.call(agent, role, gateway, messages, measured=role not in INTERNAL_ROLES) as call:
                parts: list[str] = []
                stream = gateway.stream_chat(messages, max_tokens=max_tokens or call.max_tokens, progress=call.report,
                                             metrics=call.metrics, call_id=call.id)
                async with aclosing(stream) as deltas:
                    async for delta in deltas:
                        parts.append(delta)
                        call.delta(delta)
                text = "".join(parts)
                await call.complete(text)
            span.finish(text)
        return text
