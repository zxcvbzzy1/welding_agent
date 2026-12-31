"""工具表：说明、执行函数和审核规则的唯一登记处。"""
from __future__ import annotations

from collections.abc import Iterable

from application.tooling.binding import ToolBinding
from domain.tool import Tool


class ToolRegistry:
    """顺序就是提供给模型的顺序，保持稳定可以提高服务端缓存命中。"""

    def __init__(self, bindings: Iterable[ToolBinding] = ()):
        self._bindings: dict[str, ToolBinding] = {}
        for binding in bindings:
            self.add(binding)

    def add(self, binding: ToolBinding) -> None:
        if binding.tool.name in self._bindings:
            raise ValueError(f"工具重复登记: {binding.tool.name}")
        self._bindings[binding.tool.name] = binding

    def tools(self) -> list[Tool]:
        return [binding.tool for binding in self._bindings.values()]

    def get(self, name: str) -> ToolBinding | None:
        return self._bindings.get(name)

    def always_confirm(self, name: str) -> bool:
        """每次执行前都必须由用户确认，会话的任何设置都不能跳过。用于真实设备的运动。"""
        binding = self.get(name)
        return binding is not None and bool(binding.tool.metadata.get("require_human_confirm"))

    def approval_configurable(self, name: str) -> bool:
        """能不能放进会话的审批名单。"""
        binding = self.get(name)
        return binding is not None and binding.tool.approval_configurable
