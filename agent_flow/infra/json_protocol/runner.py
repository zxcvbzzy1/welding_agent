"""JSON 方式的推理循环：思考、调用工具、观察，直到模型给出最终结果。"""
from __future__ import annotations

import asyncio
from contextlib import aclosing
from typing import Any

from application.ports.agents import (
    EXECUTOR_ROLE,
    PLAN_ROLE,
    REPLAN_ROLE,
    Guidance,
    ModelCalls,
    Observer,
    ReasoningEvents,
    ToolCalls,
)
from domain.agent.agent import Agent
from domain.agent.prompts import PLAN_EXPLORATION, REPLAN_TASK, plan_task
from infra.json_protocol.decision import Decision, parse_decision, record_parse_error
from infra.json_protocol.prompts import EXPLORATION_FORMAT, PLAN_FORMAT, REACT_FORMAT, REPLAN_FORMAT
from infra.llm.text_model import ModelDirectory


class JsonAgentRunner:
    def __init__(self, models: ModelDirectory, calls: ModelCalls, events: ReasoningEvents, tools: ToolCalls,
                 observer: Observer, guidance: Guidance, *, max_turns: int = 100):
        self._models, self._calls, self._tools, self._observer = models, calls, tools, observer
        self._events, self._guidance, self._max_turns = events, guidance, max_turns

    async def run(self, agent: Agent) -> None:
        system = f"{agent.system_prompt()}\n\n{REACT_FORMAT}"
        for _ in range(self._max_turns):
            decision = parse_decision(agent, await self._infer(agent, EXECUTOR_ROLE, system))
            await self._report(agent, decision)
            if decision.tools:
                await self._run_tools(agent, decision)
            elif decision.finished:
                pending = agent.completion_check() if agent.completion_check else None
                if pending is None:
                    await self._events.finish(agent, decision.final or decision.reason, decision.reason)
                    return
                agent.record_error("completion_check", pending)
        raise RuntimeError(f"推理超过 {self._max_turns} 轮仍未完成")

    async def generate_plan(self, planner: Agent, executor_ids: list[str]) -> list[dict]:
        data = await self._explore(planner, PLAN_ROLE, f"{plan_task(executor_ids)}\n\n{PLAN_FORMAT}", "steps")
        await self._events.plan_generated(planner, data)
        return data["steps"]

    async def replan(self, planner: Agent) -> dict[str, Any]:
        data = await self._explore(planner, REPLAN_ROLE, f"{REPLAN_TASK}\n\n{REPLAN_FORMAT}", "action")
        await self._events.replan_decided(planner, data)
        return data

    async def _explore(self, planner: Agent, role: str, task: str, result_key: str) -> dict[str, Any]:
        """先用工具查找信息，再返回包含 result_key 的规划结果。"""
        system = "\n\n".join([planner.system_prompt(), task, PLAN_EXPLORATION, EXPLORATION_FORMAT])
        for _ in range(self._max_turns):
            raw = await self._infer(planner, role, system)
            decision = parse_decision(planner, raw)
            data = decision.data
            if not data:
                # 重新规划时读不懂就保持原计划，不影响已经完成的步骤。
                if role == REPLAN_ROLE:
                    return {"action": "continue", "reason": "replan JSON 解析失败"}
                continue
            if data.get("tool_calls"):
                if "steps" in data or "action" in data or decision.finished:
                    record_parse_error(planner, raw, "工具探索与最终规划结果必须分开输出")
                elif decision.tools:
                    await self._report(planner, decision)
                    await self._run_tools(planner, decision)
            elif result_key in data:
                return data
            else:
                record_parse_error(planner, raw, f"请返回 tool_calls 或包含 {result_key} 的最终规划 JSON")
        raise RuntimeError(f"规划超过 {self._max_turns} 轮仍未完成")

    async def _report(self, agent: Agent, decision: Decision) -> None:
        await self._events.think(agent, decision.think)
        for tool in decision.tools:
            await self._events.tool_reasoning(agent, tool.name, tool.arguments, tool.reasoning)

    async def _run_tools(self, agent: Agent, decision: Decision) -> None:
        """同一轮的工具并行执行；其中一个被取消时，其余的也一起取消。"""
        tasks = [asyncio.create_task(self._tools.invoke(agent, tool.name, tool.arguments, think=decision.think,
                                                        reasoning=tool.reasoning)) for tool in decision.tools]
        try:
            await asyncio.gather(*tasks)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _infer(self, agent: Agent, role: str, system: str) -> str:
        gateway = self._models.gateway(agent)
        messages = await self._messages(agent, system)
        with self._observer.generation(agent, role, gateway.model, messages) as span:
            async with self._calls.call(agent, role, gateway, messages) as call:
                parts: list[str] = []
                stream = gateway.stream_chat(messages, max_tokens=call.max_tokens, progress=call.report,
                                             metrics=call.metrics, call_id=call.id)
                async with aclosing(stream) as deltas:
                    async for delta in deltas:
                        parts.append(delta)
                        call.delta(delta)
                text = "".join(parts)
                await call.complete(text)
            span.finish(text)
        return text

    async def _messages(self, agent: Agent, system: str) -> list[dict[str, Any]]:
        await self._guidance.collect(agent)
        images = _image_blocks(agent)

        def messages(text: str) -> list[dict[str, Any]]:
            content = [{"type": "text", "text": text}, *images] if images else text
            return [{"role": "system", "content": system}, {"role": "user", "content": content},
                    *({"role": "user", "content": item} for item in agent.guidance or [])]
        return await agent.context_engine.fit(
            agent.ctx, self._models.gateway(agent).context_window, messages,
            measure=lambda items: self._calls.input_tokens(agent, items),
            confirm_retry=lambda: self._calls.confirm_retry(agent))


def _image_blocks(agent: Agent) -> list[dict[str, Any]]:
    """模型服务接受的图片格式，同一张图只发一次。"""
    return [{"type": "file", "file_id": file_id} for file_id in dict.fromkeys(agent.image_files.values())]
