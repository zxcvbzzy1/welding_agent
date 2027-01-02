"""执行一次运行：组装智能体，按模式推理，保存结果。"""
from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from application.events import RunEvents
from application.execution.assembler import AgentAssembler
from application.execution.executor import AgentExecutionService
from application.execution.images import with_image_references
from application.execution.planning import AgentPlanCrew, PlanProgress
from application.execution.questions import SystemQuestions
from application.memory.coordinator import RunMemoryCoordinator
from application.ports.agents import AgentRunner, AgentTextModel, ImageRuntime, ModelCalls, Observer
from application.ports.runtime import ExecutionControl
from application.runs.state import RunStates
from domain.agent.agent import Agent
from domain.agent.definition import DEFAULT_PLANNER_ID, AgentDefinition
from domain.agent.delegation import DelegationScope
from domain.agent.images import ImageReference
from domain.agent.plan.orchestrator import PLAN_FINISHED, PlanOrchestrator
from domain.ctx_data import KnowledgeSource, RunScope
from domain.execution import INTERNAL_REASONS, ExecutionRevoked, current_run_id, ensure_execution_active
from domain.run import CANCELLED, FAILED, FINISHED

log = logging.getLogger(__name__)
STEP_CONTEXT_ID = "default_step"


class AgentDefinitions(Protocol):
    def definition(self, agent_id: str) -> AgentDefinition: ...


class RunInputs(Protocol):
    def prepare(self, record: dict[str, Any]) -> tuple[str, list[ImageReference]]:
        """把输入文件放进工作目录，返回附带文件说明的提示词和图片引用。"""
        ...


class RunKnowledge(Protocol):
    def sources(self, owner_id: str, scope: dict[str, Any] | None) -> tuple[KnowledgeSource, ...]: ...


@dataclass(frozen=True)
class RunLimits:
    max_parallel_agents: int = 3
    max_delegations: int = 10
    max_replan_rounds: int = 3


class RunExecutor:
    def __init__(self, *, states: RunStates, events: RunEvents, control: ExecutionControl,
                 agents: AgentDefinitions, assembler: AgentAssembler, executor: AgentExecutionService,
                 runner: AgentRunner, model: AgentTextModel, calls: ModelCalls, images: ImageRuntime, inputs: RunInputs,
                 memory: RunMemoryCoordinator, questions: SystemQuestions, observer: Observer, knowledge: RunKnowledge,
                 limits: RunLimits, build_step_context: Callable[[str], Any]):
        self._states, self._events, self._control = states, events, control
        self._agents, self._assembler, self._executor = agents, assembler, executor
        self._runner, self._model, self._calls, self._images = runner, model, calls, images
        self._inputs, self._memory, self._questions = inputs, memory, questions
        self._observer, self._limits, self._knowledge = observer, limits, knowledge
        self._build_step_context = build_step_context

    async def run(self, record: dict[str, Any]) -> None:
        run_id = record["run_id"]
        token = current_run_id.set(run_id)
        owned = True
        try:
            with self._control.execution_context(run_id):
                await self._execute(record)
        except ExecutionRevoked:
            owned = False
        except asyncio.CancelledError:
            owned = self._control.stop_reason(run_id) not in INTERNAL_REASONS
            if owned:
                await self.mark_cancelled(run_id, "用户中断")
            raise
        except Exception as exc:
            log.exception("Run failed: %s", run_id)
            await self._close(run_id, {"status": FAILED, "error": str(exc)}, "workflow.failed", {"error": str(exc)})
        finally:
            current_run_id.reset(token)
            if owned:
                await self._states.finish(run_id)

    async def _execute(self, record: dict[str, Any]) -> None:
        await ensure_execution_active()
        with self._observer.run(record) as span:
            memory = await self._memory.prepare(record)
            # 旧的运行记录里没有 knowledge_scope。
            knowledge = await asyncio.to_thread(self._knowledge.sources, record["owner_id"], record.get("knowledge_scope"))
            scope = RunScope(record["run_id"], record["workspace_path"], tuple(record["pinned_context"]), memory,
                             self._memory.enabled(record), record["owner_id"], record["workspace_id"], knowledge,
                             (record["memory_scope"] or {}).get("conversation_id", ""))
            prompt, images = await asyncio.to_thread(self._inputs.prepare, record)
            async with self._images.scope():
                mode = self._run_plan if record["mode"] == "plan" else self._run_lead
                result = await mode(record, scope, prompt, images)
            span.finish(result["final"])
        await self._close(record["run_id"], {"status": FINISHED, **result}, "workflow.finished", {
            "mode": record["mode"], "final": result["final"], "finish_reason": result["finish_reason"]})

    async def _run_lead(self, record: dict[str, Any], scope: RunScope, prompt: str,
                        images: list[ImageReference]) -> dict[str, Any]:
        lead = self._assembler.build(self._agents.definition(record["lead_agent_id"]), scope, history=record["history"],
                                     lead=True)
        self._assembler.allow_user_messages(lead)
        available = [self._agents.definition(agent_id) for agent_id in record["available_agent_ids"]]
        # 没有可选对象时仍可以请临时智能体。
        lead.delegation = DelegationScope(available, required=record["required_agent_ids"],
                                          max_parallel=self._limits.max_parallel_agents,
                                          max_total=self._limits.max_delegations)
        self._assembler.allow_delegation(lead)
        dispatch, peers = bool(record.get("allow_dispatch")), record.get("peer_conversations") or ()
        if dispatch or peers:
            self._assembler.allow_conversations(lead, peers, dispatch=dispatch)
        await self._events.publish_agent(lead, "workflow.started", {"mode": "react", "prompt": record["prompt"]})
        async with self._events.execution(lead):
            with self._observer.agent(lead, "execute"):
                await self._executor.execute(lead, prompt, images=images)
        return {"final": lead.ctx.task.final, "finish_reason": lead.ctx.task.finish_reason or "执行完成"}

    async def _run_plan(self, record: dict[str, Any], scope: RunScope, prompt: str,
                        images: list[ImageReference]) -> dict[str, Any]:
        planner, executors = self._plan_agents(record, scope)
        prompt = with_image_references(prompt, images)
        progress = PlanProgress(record["run_id"], self._states, self._events)
        crew = AgentPlanCrew(self._runner, self._executor, self._model, self._calls, self._events, self._observer, progress)
        orchestrator = PlanOrchestrator(
            planner, executors, self._build_step_context(STEP_CONTEXT_ID), crew=crew, events=progress,
            on_invalid_replan=self._questions.clarify_replan, max_replan_rounds=self._limits.max_replan_rounds)
        final = await orchestrator.start(prompt)
        return {"final": final, "finish_reason": PLAN_FINISHED, "plan": planner.ctx.plan.plan}

    def _plan_agents(self, record: dict[str, Any], scope: RunScope) -> tuple[Agent, dict[str, Agent]]:
        """主智能体不是编排者时，由默认编排者规划，主智能体作为执行者。"""
        lead = self._agents.definition(record["lead_agent_id"])
        members = [self._agents.definition(agent_id) for agent_id in record["available_agent_ids"]]
        if lead.agent_type != "planner":
            members.insert(0, lead)
            lead = self._agents.definition(DEFAULT_PLANNER_ID)
        executors = {item.agent_id: self._assembler.build(item, scope)
                     for item in members if item.agent_type == "executor"}
        if not executors:
            raise ValueError("计划模式至少需要一个执行者")
        planner = self._assembler.build(lead, scope, history=record["history"])
        self._assembler.allow_user_messages(planner)
        return planner, executors

    async def _close(self, run_id: str, changes: dict[str, Any], event: str, payload: dict[str, Any]) -> None:
        await self._states.update(run_id, {**changes, "finished_at": time.time()})
        await self._events.publish(run_id, "task.updated", {"status": changes["status"]})
        await self._events.publish(run_id, event, payload)

    async def mark_cancelled(self, run_id: str, reason: str) -> None:
        try:
            await self._close(run_id, {"status": CANCELLED, "cancel_reason": reason},
                              "workflow.failed", {"error": reason, "cancelled": True})
        except ExecutionRevoked:
            pass  # 另一个收尾流程已经写入了结束状态。


