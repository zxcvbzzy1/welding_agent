"""估算一次模型调用的输入用量，以及各部分的占比和内容。"""
from __future__ import annotations

import json
import time
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any
from weakref import WeakKeyDictionary

from application.ports.agents import GUIDANCE_TITLE, ModelLimits
from domain.agent.agent import Agent
from domain.context.strategy import TOOL_SUMMARY_TITLE
from domain.execution import current_execution_id
from domain.text import EstimatedTokenCounter
from domain.tool import Tool

IMAGE_TOKENS = 1024
TOOL_OUTPUT = "tool_output"
IMAGES = "images"
_counter = EstimatedTokenCounter()


@dataclass(frozen=True)
class Component:
    """输入里的一部分。title 用来区分同一类里的多条内容，text 是实际发送的文字。"""

    id: str
    name: str
    tokens: int
    text: str = ""
    title: str = ""


def _text(content: Any) -> str:
    if isinstance(content, list):
        return "\n\n".join(block.get("text", "") for block in content if block.get("type") == "text")
    return "" if content is None else str(content)


def _images(content: Any) -> int:
    return sum(block.get("type") in {"file", "image_url"} for block in content) if isinstance(content, list) else 0


def _sections(agent: Agent, index: int) -> list[Component]:
    """用前缀差值拆分各个来源，合计与整段文字一致。"""
    items, prefix = [], ""
    for position, section in enumerate(agent.context_engine.last_sections):
        updated = "\n\n".join(filter(None, [prefix, section["text"]]))
        items.append(Component(f"{index}:{position}", section["name"],
                               _counter.count(updated) - _counter.count(prefix), section["text"]))
        prefix = updated
    return items


def _message(index: int, message: dict[str, Any], text: str, calls: dict[str, str]) -> Component:
    """拼接的上下文以外的一条消息。工具的调用和结果归在一起，按发生的顺序排列。"""
    role, name, title = message.get("role"), "other_input", ""
    if role == "system":
        name = "system_prompt"
    elif role == "tool":
        name, title = TOOL_OUTPUT, f"{calls.get(message.get('tool_call_id', ''), '工具')} 的结果"
    elif requested := message.get("tool_calls"):
        functions = [item.get("function") or {} for item in requested]
        calls.update((item.get("id", ""), function.get("name", "")) for item, function in zip(requested, functions,
                                                                                             strict=True))
        name, title = TOOL_OUTPUT, "调用 " + "、".join(function.get("name", "") for function in functions)
        text = "\n\n".join(filter(None, [text, *(function.get("arguments", "") for function in functions)]))
    elif role == "user" and text.startswith(TOOL_SUMMARY_TITLE):
        name, title = TOOL_OUTPUT, "较早反馈的摘要"
    elif role == "user" and text.startswith(GUIDANCE_TITLE):
        name = "guidance"
    return Component(str(index), name, _counter.count(text), text, title)


def context_components(agent: Agent, messages: list[dict[str, Any]], tools: Sequence[Tool] = ()) -> list[Component]:
    """按发送的顺序列出输入的各个部分。"""
    components: list[Component] = []
    calls: dict[str, str] = {}
    images = 0
    for index, message in enumerate(messages):
        text = _text(message.get("content"))
        images += _images(message.get("content"))
        if message.get("role") == "user" and text and text == agent.context_engine.last_text:
            components.extend(_sections(agent, index))
        else:
            components.append(_message(index, message, text, calls))
    serialized = _counter.count(json.dumps(messages, ensure_ascii=False, separators=(",", ":"), default=str))
    overhead = max(0, serialized - sum(item.tokens for item in components))
    components.append(Component("message_format", "message_format", overhead))
    if tools:
        definitions = json.dumps([tool.to_dict() for tool in tools], ensure_ascii=False)
        # 工具定义由单独的字段发送，模型在系统指令之后读到它。
        components.insert(1, Component("tools", "available_tools", _counter.count(definitions), definitions))
    if images:
        components.append(Component(IMAGES, IMAGES, images * IMAGE_TOKENS))
    return components


class TokenCalibration:
    """用模型服务返回的输入 token 数修正估算。每个智能体单独记录，内容不同，偏差也不同。"""

    # 个别兼容接口返回的数量不可信，限制修正的幅度。
    LOWEST, HIGHEST = 0.5, 4.0

    def __init__(self):
        self._scales: WeakKeyDictionary[Agent, float] = WeakKeyDictionary()

    def apply(self, agent: Agent, components: list[Component]) -> list[Component]:
        scale = self._scales.get(agent, 1.0)
        return [item if item.name == IMAGES else replace(item, tokens=round(item.tokens * scale)) for item in components]

    def learn(self, agent: Agent, components: list[Component], actual: int | None) -> None:
        """components 是修正前的估算。图片按固定数量估算，不参与修正。"""
        images = sum(item.tokens for item in components if item.name == IMAGES)
        text = sum(item.tokens for item in components) - images
        if actual and text:
            self._scales[agent] = min(self.HIGHEST, max(self.LOWEST, (actual - images) / text))


def usage_of(agent: Agent, role: str, limits: ModelLimits, components: list[Component],
             tools: Sequence[Tool] = ()) -> dict[str, Any]:
    """这是估算值，不等于服务端的计费用量。"""
    names = [tool.name for tool in tools] or [
        name for section in agent.context_engine.last_sections if section["name"] == "available_tools"
        for name in section["provider"].names()]
    image_tokens = sum(item.tokens for item in components if item.name == IMAGES)
    return {
        "execution_id": current_execution_id.get(), "context_id": agent.definition.context_id, "model": limits.model,
        "phase": role, "created_at": time.time(), "context_window": limits.context_window,
        "input_tokens": sum(item.tokens for item in components),
        "components": [{"id": item.id, "name": item.name, "tokens": item.tokens} for item in components],
        "count_method": _counter.name, "available_tool_names": sorted(set(names)), "estimated": True,
        "image_count": image_tokens // IMAGE_TOKENS, "image_tokens": image_tokens,
        "image_tokens_estimated": bool(image_tokens)}
