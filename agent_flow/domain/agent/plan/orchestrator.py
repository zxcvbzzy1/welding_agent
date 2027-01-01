"""计划的依赖调度、分批执行、观察和重新规划。"""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Any, Protocol

from domain.agent.agent import Agent
from domain.agent.artifacts import artifact_list
from domain.agent.plan.model import REPLAN_ACTIONS, Plan, PlanStep
from domain.agent.plan.replan import apply_replan
from domain.ctx import Ctx
from domain.ctx_data import PlanData

PLAN_FINISHED = "计划编排执行完成"
InvalidReplanHandler = Callable[[Agent, str], Awaitable[str]]


class PlanCrew(Protocol):
    """计划需要的智能体能力，由应用层提供。"""

    async def generate_plan(self, planner: Agent, executor_ids: list[str]) -> list[dict]: ...

    async def replan(self, planner: Agent) -> dict[str, Any]: ...

    async def summarize(self, planner: Agent) -> str: ...

    async def execute(self, executor: Agent, prompt: str, step_id: str) -> None: ...


class PlanEvents(Protocol):
    async def publish(self, name: str, payload: dict[str, Any]) -> None: ...


class StepContext(Protocol):
    """按计划步骤生成交给执行者的任务说明。"""

    def build(self, c: Ctx) -> str: ...


class PlanOrchestrator:
    def __init__(self, planner: Agent, executors: dict[str, Agent], step_context: StepContext, *,
                 crew: PlanCrew, events: PlanEvents, on_invalid_replan: InvalidReplanHandler,
                 max_replan_rounds: int = 5):
        self.planner, self.executors = planner, executors
        self.step_context = step_context
        self.crew, self.events = crew, events
        self.on_invalid_replan = on_invalid_replan
        self.max_replan_rounds = max_replan_rounds
        self._replan_rounds = 0
        self._reported_failures: set[str] = set()
        self._locks = {agent_id: asyncio.Lock() for agent_id in executors}

    async def start(self, prompt: str) -> str:
        """执行到计划结束，返回最终结果。计划的内容在 planner.ctx.plan 里。"""
        self.planner.ctx.plan = PlanData(executors=self._executor_status())
        self.planner.begin(prompt, keep_history=True)
        await self.events.publish("workflow.started", {"prompt": prompt})
        plan = Plan()
        plan.add_steps(await self.crew.generate_plan(self.planner, list(self.executors)))
        await self._sync("plan.generated", plan)
        await self._execute(plan)
        final = await self.crew.summarize(self.planner)
        self.planner.remember_dialogue(prompt, final)
        return final

    async def _execute(self, plan: Plan) -> None:
        while True:
            self._fail_unknown_executors(plan)
            await self._sync("wave.completed", plan)
            pending = [step for step in plan.steps if step.status == "pending"]
            if not pending:
                return
            ready = [step for step in pending if self._ready(step, plan)]
            if not ready:
                _fail_blocked(pending, plan)
                await self._sync("wave.completed", plan)
                return
            await asyncio.gather(*(self._run_step(step, plan) for step in ready))
            await self._sync("wave.completed", plan)
            await self.events.publish("plan.wave.completed", {
                "planner_id": self.planner.id, "completed_step_ids": [step.step_id for step in ready],
                "plan": plan.to_dict()})
            if await self._replan(plan):
                return

    async def _sync(self, event: str, plan: Plan) -> None:
        self.planner.ctx.plan = PlanData(plan.to_dict(), self._executor_status())
        await self.events.publish(event, {"plan": self.planner.ctx.plan.plan})
        for step in plan.steps:
            if step.status == "failed" and step.step_id not in self._reported_failures:
                self._reported_failures.add(step.step_id)
                await self.events.publish("plan.step.failed", {
                    "executor_id": step.executor_id, "agent_id": step.executor_id, "step_id": step.step_id,
                    "step_title": step.title, "status_reason": step.status_reason,
                    "result_observation": step.result_observation})

    def _fail_unknown_executors(self, plan: Plan) -> None:
        for step in plan.steps:
            if step.status == "pending" and step.executor_id not in self.executors:
                step.status = "failed"
                step.status_reason = step.result_observation = f"未知 executor_id: {step.executor_id}"

    def _executor_status(self) -> dict[str, dict]:
        return {agent_id: {"name": agent.name, "description": agent.description,
                           "is_finished": agent.ctx.task.is_finished, "final": agent.ctx.task.final,
                           "finish_reason": agent.ctx.task.finish_reason}
                for agent_id, agent in self.executors.items()}

    @staticmethod
    def _ready(step: PlanStep, plan: Plan) -> bool:
        done = {item.step_id for item in plan.steps if item.status == "done"}
        return all(dependency in done for dependency in step.depends_on)

    async def _run_step(self, step: PlanStep, plan: Plan) -> None:
        # 同一个智能体一次只做一个步骤。
        async with self._locks[step.executor_id]:
            executor = self.executors[step.executor_id]
            step.status = "in_progress"
            await self._publish_step("plan.step.started", step, plan)
            # 步骤会并行执行，各用一份副本，不修改编排者的 Ctx。
            prompt = self.step_context.build(replace(self.planner.ctx, plan=PlanData(
                plan.to_dict(), self._executor_status(), step.to_dict())))
            try:
                await self.crew.execute(executor, prompt, step.step_id)
                finished = executor.ctx.task.is_finished
                step.status = "done" if finished else "failed"
                step.status_reason = executor.ctx.task.finish_reason or ("执行完成" if finished else "执行失败")
            except Exception as exc:
                step.status, step.status_reason = "failed", f"执行异常: {exc}"
            step.result_observation = _observation(step, executor)
            await self._publish_step("plan.step.observed", step, plan)

    async def _publish_step(self, name: str, step: PlanStep, plan: Plan) -> None:
        await self.events.publish(name, {
            "planner_id": self.planner.id, "agent_id": step.executor_id, "agent_name": self.executors[step.executor_id].name,
            "step": step.to_dict(), "plan": plan.to_dict()})

    async def _replan(self, plan: Plan) -> bool:
        """返回 True 表示提前结束。"""
        if self._replan_rounds >= self.max_replan_rounds:
            return False
        self._replan_rounds += 1
        attempts = 0
        while True:
            decision = await self.crew.replan(self.planner)
            try:
                action = self._apply_decision(plan, decision)
                break
            except ValueError as exc:
                attempts += 1
                self.planner.record_error("replan_validation",
                    f"重规划未生效，原计划保持不变。请修正候选依赖图：{exc}")
                await self.events.publish("plan.replan.rejected", {
                    "planner_id": self.planner.id, "attempt": attempts, "error": str(exc)})
                if attempts >= 3:
                    if await self.on_invalid_replan(self.planner, str(exc)) == "continue":
                        return False
                    attempts = 0
        if action != "continue":
            await self._sync("plan.replanned", plan)
        return action == "finish"

    def _apply_decision(self, plan: Plan, decision: Any) -> str:
        if not isinstance(decision, dict):
            raise ValueError("重规划必须返回 JSON 对象")
        action = decision.get("action", "continue")
        if action not in REPLAN_ACTIONS:
            raise ValueError(f"未知重规划动作: {action}")
        if action == "replan":
            apply_replan(plan, decision.get("steps", []), set(self.executors))
        if action == "finish":
            for step in plan.steps:
                if step.status == "pending":
                    step.status = "skipped"
                    step.status_reason = step.result_observation = decision.get("reason") or "replan 决定提前结束"
        return action


def _observation(step: PlanStep, executor: Agent) -> str:
    task = executor.ctx.task
    artifacts = artifact_list(executor.artifacts)
    return "\n".join([f"executor_id={step.executor_id}", f"status={step.status}",
                      f"finish_reason={task.finish_reason or step.status_reason}",
                      f"last_tool_ok={task.last_tool_ok}", f"final={task.final}", *([artifacts] if artifacts else [])])


def _fail_blocked(pending: list[PlanStep], plan: Plan) -> None:
    status = {step.step_id: step.status for step in plan.steps}
    for step in pending:
        missing = [dep for dep in step.depends_on if dep not in status]
        failed = [dep for dep in step.depends_on if status.get(dep) == "failed"]
        blocked = [dep for dep in step.depends_on if status.get(dep) != "done"]
        step.status = "failed"
        step.status_reason = (f"依赖不存在: {missing}" if missing else f"依赖已失败: {failed}" if failed
                              else f"依赖阻塞或循环依赖: {blocked}")
        step.result_observation = step.status_reason
