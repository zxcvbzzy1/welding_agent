"""上下文的配置模板。只描述用哪些来源和策略，不创建对象。"""
from __future__ import annotations

import copy
from typing import Any

from domain.tool import ASK_USER_TOOL

DEFAULT_FIELDS = ["system", "search", "memory", "write_agent", "human", "robot", "camera"]
AGENT_FIELDS = ["system", "human"]
# 输入达到上下文的 90% 时归纳较早的反馈，最新的内容保留原文，最多 10 条。
TOOL_OUTPUT_STRATEGY = {"pipeline": [{"type": "compact_history", "trigger_ratio": 0.9, "keep_recent": 10}]}
FULL_STRATEGY = {"pipeline": [{"type": "full_history"}]}
_ORDER = {"available_tools": 0, "pinned_context": 10, "long_term_memory": 20, "skill": 30, "history": 40,
          "user_prompt": 50, "available_executors": 60, "tool_output": 70, "plan_observations": 80,
          "executor_status": 90, "state": 100, "error": 110}


def _provider(provider_id: str, **params: Any) -> dict[str, Any]:
    return {"provider_id": provider_id, "enabled": True, "params": params}


def _memory_providers(history_limit: int) -> list[dict[str, Any]]:
    history = {"pipeline": [{"type": "full_history"}, {"type": "recency", "keep_last": history_limit}]}
    return [_provider("history", memory_field="agent_history", strategy_config=history),
            _provider("tool_output", memory_field="tool_respond", strategy_config=TOOL_OUTPUT_STRATEGY)]


def context_template(kind: str, *, fields: list[str] | None = None, tools: list[str] | None = None,
                     history_limit: int = 50) -> list[dict[str, Any]]:
    """kind 为 executor、planner 或 step。"""
    if kind == "step":
        return [_provider("plan_step_prompt")]
    common = [_provider("pinned_context"), _provider("state"), _provider("user_prompt"), _provider("error"),
              _provider("long_term_memory"), _provider("skill", memory_field="skill", strategy_config=FULL_STRATEGY)]
    if kind == "executor":
        extra = [_provider("available_tools", available_fields=list(DEFAULT_FIELDS if fields is None else fields),
                           available_tools=list(tools or []))]
    elif kind == "planner":
        extra = [_provider("available_tools", available_fields=[], available_tools=[ASK_USER_TOOL]),
                 _provider("available_executors"), _provider("executor_status"), _provider("plan_observations")]
    else:
        raise ValueError(f"未知上下文类型: {kind}")
    return normalize_providers([*common, *extra, *_memory_providers(history_limit)])


def normalize_providers(config: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """补齐运行必需的来源：可用工具、提问工具和工具反馈，并固定顺序以提高缓存命中。"""
    providers = copy.deepcopy(config)
    tools = next((item for item in providers if item.get("provider_id") == "available_tools"), None)
    if tools is None:
        tools = _provider("available_tools", available_fields=[], available_tools=[])
        providers.append(tools)
    params = tools.get("params") or {}
    if params.get("available_fields") is None and not params.get("available_tools"):
        params["available_fields"] = list(DEFAULT_FIELDS)
    params["available_tools"] = list(dict.fromkeys([*(params.get("available_tools") or []), ASK_USER_TOOL]))
    tools.update(enabled=True, params=params)
    feedback = [item for item in providers if item.get("provider_id") == "tool_output"]
    if not feedback:
        feedback = [_provider("tool_output")]
        providers.extend(feedback)
    for item in feedback:
        item.update(enabled=True, params={**(item.get("params") or {}), "memory_field": "tool_respond",
                                          "strategy_config": copy.deepcopy(TOOL_OUTPUT_STRATEGY)})
    return sorted(providers, key=lambda item: _ORDER.get(item.get("provider_id"), 65))


def with_required(kind: str | None, config: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """补上所有智能体都有的来源，没有内容时它们不输出。配置里已经写明的不再添加，关闭的保持关闭。"""
    declared = {item.get("provider_id") for item in config}
    providers = list(config)
    if kind != "step" and "long_term_memory" not in declared:
        providers.insert(1, _provider("long_term_memory"))
    return [*providers, *(_provider(name) for name in ("pinned_context", "error", "skill") if name not in declared)]


def with_tools(config: list[dict[str, Any]], *, fields: list[str], tools: list[str]) -> list[dict[str, Any]]:
    """把可用工具限定为用户选择的范围。"""
    others = [item for item in config if item.get("provider_id") != "available_tools"]
    return normalize_providers([*others, _provider("available_tools", available_fields=list(fields),
                                                   available_tools=list(tools))])


def selected_tools(config: list[dict[str, Any]]) -> dict[str, list[str]]:
    params = next((item.get("params") or {} for item in config if item.get("provider_id") == "available_tools"), {})
    return {"tool_fields": list(params.get("available_fields") or []),
            "tool_names": list(params.get("available_tools") or [])}


CATALOG = {
    "providers": [
        {"provider_id": "long_term_memory", "name": "长期记忆", "params": []},
        {"provider_id": "user_prompt", "name": "用户需求", "params": []},
        {"provider_id": "state", "name": "执行状态", "params": []},
        {"provider_id": "error", "name": "错误回灌(一次性)", "params": ["memory_field"]},
        {"provider_id": "pinned_context", "name": "固定上下文(收藏)", "params": []},
        {"provider_id": "skill", "name": "召回技能", "params": ["memory_field", "strategy_config"]},
        {"provider_id": "available_tools", "name": "可用工具", "params": ["available_fields", "available_tools"]},
        {"provider_id": "history", "name": "对话历史", "params": ["memory_field", "strategy_config"]},
        {"provider_id": "tool_output", "name": "工具反馈", "params": ["memory_field", "strategy_config"]},
        {"provider_id": "available_executors", "name": "可用执行者", "params": []},
        {"provider_id": "executor_status", "name": "执行者状态", "params": []},
        {"provider_id": "plan_observations", "name": "计划观察", "params": []},
        {"provider_id": "plan_step_prompt", "name": "计划步骤 Prompt", "params": []},
    ],
    "strategies": [
        {"type": "compact_history", "name": "工具反馈压缩", "params": ["trigger_ratio", "keep_recent"]},
        {"type": "full_history", "name": "完整历史", "params": []},
        {"type": "latest_only", "name": "仅最新", "params": []},
        {"type": "recency", "name": "最近 N 条", "params": ["keep_last"]},
        {"type": "token_budget", "name": "Token 预算", "params": ["token_limit"]},
        {"type": "summarize", "name": "超长摘要/截断", "params": ["threshold"]},
        {"type": "filter_by_tool", "name": "按工具过滤", "params": ["tool_names"]},
    ],
}
