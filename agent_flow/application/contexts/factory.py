"""把上下文配置变成上下文引擎。"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from application.contexts.templates import with_required
from domain.agent.plan.providers import (
    AvailableExecutorsProvider,
    ExecutorStatusProvider,
    PlanObservationProvider,
    PlanStepPromptProvider,
)
from domain.context.context import ContextEngine
from domain.context.default_short_term_memory import DefaultShortTermMemory
from domain.context.providers import (
    ErrorProvider,
    HistoryProvider,
    PinnedContextProvider,
    SkillProvider,
    StateProvider,
    ToolOutputProvider,
    UserPromptProvider,
)
from domain.context.strategy import (
    CompactHistoryStrategy,
    ContextStrategy,
    FilterByToolStrategy,
    FullHistoryStrategy,
    LatestOnlyStrategy,
    RecencyStrategy,
    StrategyPipeline,
    SummarizeStrategy,
    TokenBudgetStrategy,
)
from domain.ctx import ContextProvider
from domain.memory.long.providers import MemoryDocumentProvider
from domain.tool import AvailableToolsProvider, ToolCatalog

MEMORY_FIELDS = ["tool_respond", "agent_history", "error", "skill"]
_SIMPLE = {
    "long_term_memory": MemoryDocumentProvider, "user_prompt": UserPromptProvider, "state": StateProvider,
    "pinned_context": PinnedContextProvider, "available_executors": AvailableExecutorsProvider,
    "executor_status": ExecutorStatusProvider, "plan_observations": PlanObservationProvider,
    "plan_step_prompt": PlanStepPromptProvider}
_FROM_MEMORY = {"skill": (SkillProvider, "skill"), "history": (HistoryProvider, "agent_history"),
                "tool_output": (ToolOutputProvider, "tool_respond")}
_STRATEGIES: dict[str, Callable[[dict[str, Any]], ContextStrategy]] = {
    "compact_history": lambda c: CompactHistoryStrategy(float(c.get("trigger_ratio", 0.9)), int(c.get("keep_recent", 10))),
    "full_history": lambda c: FullHistoryStrategy(),
    "latest_only": lambda c: LatestOnlyStrategy(),
    "recency": lambda c: RecencyStrategy(int(c["keep_last"])),
    "token_budget": lambda c: TokenBudgetStrategy(int(c["token_limit"])),
    "summarize": lambda c: SummarizeStrategy(int(c["threshold"])),
    "filter_by_tool": lambda c: FilterByToolStrategy(_tool_names(c)),
}


def _tool_names(config: dict[str, Any]) -> list[str]:
    names = config.get("tool_names")
    if not isinstance(names, list):
        raise ValueError("filter_by_tool.tool_names 必须是列表")
    return names


def build_strategy(config: dict[str, Any] | None) -> ContextStrategy:
    pipeline = config.get("pipeline") if isinstance(config, dict) else None
    if not isinstance(pipeline, list) or not pipeline:
        raise ValueError("strategy_config 必须包含非空 pipeline")
    items = []
    for item in pipeline:
        kind = item.get("type") if isinstance(item, dict) else None
        if kind not in _STRATEGIES:
            raise ValueError(f"未知 strategy: {kind}")
        items.append(_STRATEGIES[kind](item))
    return items[0] if len(items) == 1 else StrategyPipeline(items)


class ContextEngineFactory:
    def __init__(self, tools: ToolCatalog):
        self._tools = tools

    def build(self, record: dict[str, Any]) -> ContextEngine:
        """每次返回新的引擎和短期记忆，运行之间互不影响。"""
        memory = DefaultShortTermMemory(MEMORY_FIELDS)
        config = record.get("provider_config") or []
        if not any(item.get("enabled", True) is not False for item in config):
            raise ValueError("至少需要一个启用的 provider")
        providers = [self._provider(item, memory) for item in with_required(record.get("kind"), config)
                     if item.get("enabled", True) is not False]
        return ContextEngine(providers=providers, memory=memory)

    def _provider(self, config: dict[str, Any], memory: DefaultShortTermMemory) -> ContextProvider:
        provider_id, params = config.get("provider_id"), config.get("params") or {}
        if provider_id in _SIMPLE:
            return _SIMPLE[provider_id]()
        if provider_id in _FROM_MEMORY:
            cls, default_field = _FROM_MEMORY[provider_id]
            strategy = params.get("strategy_config")
            return cls(memory, params.get("memory_field", default_field), build_strategy(strategy) if strategy else None)
        if provider_id == "error":
            return ErrorProvider(memory, params.get("memory_field", "error"))
        if provider_id == "available_tools":
            return AvailableToolsProvider(self._tools, params.get("available_fields"), params.get("available_tools"))
        raise ValueError(f"未知 provider: {provider_id}")
