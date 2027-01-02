"""把模型调用的过程写成运行事件。状态上报不参与推理，失败也不影响模型调用。"""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import Awaitable, Callable, Iterable, Sequence
from contextlib import asynccontextmanager, suppress
from dataclasses import asdict
from typing import Any

from application.events import RunEvents
from application.execution.context_snapshot import ContextSnapshots
from application.execution.context_usage import TokenCalibration, context_components, usage_of
from application.execution.questions import SystemQuestions
from application.metrics.service import ModelPerformanceService
from application.ports.agents import ModelLimits
from application.ports.metrics import CallMetrics
from domain.agent.agent import Agent
from domain.execution import ensure_execution_active
from domain.tool import Tool

log = logging.getLogger(__name__)
MERGE_SECONDS = 0.05
DELIVERY_SECONDS = 2
CAPACITY_QUESTION = [{
    "question": "压缩上下文失败，当前输入超过模型上下文容量，是否重试压缩？原始反馈仍然保留。",
    "type": "single", "options": ["重试压缩", "取消本次任务"]}]


class TextStream:
    """在后台发送流式文字，读取模型输出时不用等 Redis。第一段立即发，之后每 50 毫秒合并成一条。"""

    def __init__(self, publish: Callable[[int, str], Awaitable[None]]):
        self._publish = publish
        # 按第几次尝试分段，重试前后的文字不能合并。
        self._segments: list[tuple[int, list[str]]] = []
        self._arrived, self._closing = asyncio.Event(), asyncio.Event()
        self.task = asyncio.create_task(self._send())

    def add(self, attempt: int, text: str) -> None:
        if not self._segments or self._segments[-1][0] != attempt:
            self._segments.append((attempt, []))
        self._segments[-1][1].append(text)
        self._arrived.set()

    def close(self) -> None:
        """不再等待合并，剩下的文字发完后任务结束。"""
        self._closing.set()
        self._arrived.set()

    async def _send(self) -> None:
        while True:
            await self._arrived.wait()
            self._arrived.clear()
            closing = self._closing.is_set()
            # 发送期间新到的文字留到下一批。
            segments, self._segments = self._segments, []
            for attempt, parts in segments:
                try:
                    await self._publish(attempt, "".join(parts))
                except Exception:
                    log.warning("Model text delivery failed", exc_info=True)
            if closing:
                return
            with suppress(TimeoutError):
                await asyncio.wait_for(self._closing.wait(), MERGE_SECONDS)


class ReportedCall:
    """一次模型调用。report 是同步的，网关可以直接当作进度回调使用。"""

    def __init__(self, events: RunEvents, agent: Agent, role: str, model: str, max_tokens: int):
        self.id, self.metrics, self.max_tokens = str(uuid.uuid4()), CallMetrics(), max_tokens
        self._events, self._agent, self._role, self._model = events, agent, role, model
        self._started_at, self._started = time.time(), time.monotonic()
        self._statuses: asyncio.Queue = asyncio.Queue()
        self._status_sequence = self._sequence = self._chunks = 0
        self._attempt = self._max_attempts = 1
        self._failed = False
        self._publisher = asyncio.create_task(self._publish_statuses())
        self._text = TextStream(self._publish_text)

    def report(self, item: dict[str, Any]) -> None:
        self._attempt = item.get("attempt", self._attempt)
        self._max_attempts = item.get("max_attempts", self._max_attempts)
        self._failed = self._failed or item.get("status") == "failed"
        self._status_sequence += 1
        self._statuses.put_nowait({
            **item, "call_id": self.id, "call_started_at": self._started_at, "call_role": self._role,
            "model": self._model, "attempt": self._attempt, "max_attempts": self._max_attempts,
            "status_sequence": self._status_sequence, "terminal": item.get("terminal", item.get("status") == "failed")})

    def delta(self, text: str) -> None:
        if not text:
            return
        if not self._chunks:
            self.report({"status": None, "has_output": True})
        self._chunks += 1
        self._text.add(self._attempt, text)

    async def _publish_text(self, attempt: int, text: str) -> None:
        self._sequence += 1
        await self._events.publish_transient(self._agent.run_id, "llm.delta", {
            **self._agent.identity(), "call_role": self._role, "call_id": self.id, "attempt": attempt,
            "delta": text, "sequence": self._sequence})

    async def complete(self, content: str) -> None:
        self._text.close()
        await self._deliver(self._text.task)
        await self._events.publish_agent(self._agent, "llm.completed", {
            "call_role": self._role, "call_id": self.id, "content": content, "attempt": self._attempt,
            "token_chunks": self._chunks})

    def sample(self, status: str) -> dict[str, Any]:
        """用于性能统计的记录，不包含提示词和回复。"""
        agent = self._agent
        return {"call_id": self.id, "run_id": agent.run_id, "agent_id": agent.id, "owner_id": agent.run.owner_id,
                "model": self._model, "role": self._role, "status": status, "attempts": self._attempt,
                "duration_ms": (time.monotonic() - self._started) * 1000, "created_at": self._started_at,
                **asdict(self.metrics)}

    def failed(self, exc: Exception) -> None:
        if not self._failed:
            self.report({"status": "failed", "reason": f"模型调用异常（{type(exc).__name__}）"})

    async def start(self) -> None:
        await self._events.publish_agent(self._agent, "llm.started", {
            "call_role": self._role, "model": self._model, "call_id": self.id})

    async def _publish_statuses(self) -> None:
        while (item := await self._statuses.get()) is not None:
            try:
                await self._events.publish_agent(self._agent, "llm.call.updated", item)
            except Exception:
                log.warning("Model status publication failed call=%s", self.id, exc_info=True)

    async def close(self) -> None:
        self._statuses.put_nowait(None)
        self._text.close()
        await self._deliver(self._publisher, self._text.task)

    async def _deliver(self, *tasks: asyncio.Task) -> None:
        """等后台任务发完，最多等 2 秒。超时或被取消时停掉它们，不留下没人管的任务。"""
        try:
            _, late = await asyncio.wait(tasks, timeout=DELIVERY_SECONDS)
        except asyncio.CancelledError:
            await self._stop(tasks)
            raise
        if late:
            await self._stop(late)
            log.warning("Model event delivery unavailable call=%s", self.id)

    @staticmethod
    async def _stop(tasks: Iterable[asyncio.Task]) -> None:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


class ModelCallReporter:
    def __init__(self, events: RunEvents, questions: SystemQuestions, snapshots: ContextSnapshots,
                 performance: ModelPerformanceService | None = None):
        self._events, self._questions, self._snapshots, self._performance = events, questions, snapshots, performance
        self._calibration = TokenCalibration()

    @asynccontextmanager
    async def call(self, agent: Agent, role: str, limits: ModelLimits, messages: list[dict[str, Any]],
                   tools: Sequence[Tool] = (), *, measured: bool = True):
        """measured 为 False 时不更新用量，也不调整输出上限，用于摘要这类内部调用。"""
        await ensure_execution_active()
        call, status = ReportedCall(self._events, agent, role, limits.model, limits.max_tokens), "failed"
        try:
            if measured:
                estimated = context_components(agent, messages, tools)
                components = self._calibration.apply(agent, estimated)
                usage = usage_of(agent, role, limits, components, tools)
                # 模型服务要求输入和输出合计不超过上下文容量，固定预留会让接近上限的请求被拒绝。
                call.max_tokens = max(1, min(limits.max_tokens, limits.context_window - usage["input_tokens"]))
                self._snapshots.save(agent, usage, components, tools)
                await self._events.publish_context(agent, "context.usage.updated", {**usage, "call_id": call.id})
            await call.start()
            yield call
        except asyncio.CancelledError:
            status = "cancelled"
            call.report({"status": None, "terminal": True, "cancelled": True})
            raise
        except Exception as exc:
            call.failed(exc)
            raise
        else:
            status = "finished"
            call.report({"status": None, "terminal": True})
            if measured:
                self._calibration.learn(agent, estimated, call.metrics.prompt_tokens)
        finally:
            if self._performance:
                self._performance.record(call.sample(status))
            await call.close()

    def input_tokens(self, agent: Agent, messages: list[dict[str, Any]], tools: Sequence[Tool] = ()) -> int:
        return sum(item.tokens for item in self._calibration.apply(agent, context_components(agent, messages, tools)))

    async def confirm_retry(self, agent: Agent) -> None:
        answer = await self._questions.ask(agent, CAPACITY_QUESTION)
        if answer["answers"][0].get("selected_option_ids") != ["o1"]:
            raise asyncio.CancelledError("context_capacity_cancelled")
