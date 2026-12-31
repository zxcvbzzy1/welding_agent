"""会话权限：完全访问、工具名单，以及用户选择“本会话都允许”的操作。对会话里的全部智能体有效。"""
from __future__ import annotations

import asyncio
import time
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from application.events import HumanConfirmationService
from application.ports.repositories import PermissionRepository
from domain.access import TOOL_RULES, ConversationAccess
from domain.agent.agent import Agent
from domain.permission import Permission
from domain.tool import ReviewDecision

REMEMBERED = "用户已允许，本会话不再询问"
FOLLOWED = "本会话已经允许这类操作"


def _parse(items: Iterable[dict[str, Any]]) -> tuple[Permission, ...]:
    return tuple(Permission(item["kind"], item["value"]) for item in items)


class PermissionService:
    def __init__(self, repository: PermissionRepository, confirmations: HumanConfirmationService,
                 configurable: Callable[[str], bool], always_confirm: Callable[[str], bool] = lambda name: False):
        """configurable 判断一个工具能不能设置审批，没有登记的工具也不能。always_confirm 判断是不是每次都必须确认。"""
        self._repository, self._confirmations, self._configurable = repository, confirmations, configurable
        self._always_confirm = always_confirm

    async def judge(self, agent: Agent, tool: str, decision: ReviewDecision) -> ReviewDecision:
        """按会话的设置调整审核结果。每次都重新读取，修改以后立即生效。"""
        if decision.verdict == "ask" and self._always_confirm(tool):
            # 不带范围，所以只能允许这一次。
            return ReviewDecision("ask", decision.reason)
        if not agent.run.conversation_id:
            return decision
        return (await self._access(agent.run.conversation_id)).judge(tool, decision)

    async def _access(self, conversation_id: str) -> ConversationAccess:
        record = await self.get(conversation_id)
        return ConversationAccess(record["full_access"], record["tools"], _parse(record["items"]))

    async def approve(self, run_id: str, confirmation_id: str) -> dict[str, Any]:
        """允许这次操作，并在会话里记住。范围以审核时保存的为准，不接受调用方指定。"""
        for item in await self._confirmations.list_pending(run_id):
            if item["confirmation_id"] == confirmation_id and not item.get("permissions"):
                raise ValueError("这项操作不能在会话里记住")
        item = await self._confirmations.resolve(run_id, confirmation_id, approved=True, reason=REMEMBERED)
        # 可能已经被拒绝，或者随任务取消。
        if not item.get("approved") or not item.get("permissions"):
            return item
        for permission in _parse(item["permissions"]):
            await asyncio.to_thread(self._repository.add, item["conversation_id"], {
                **permission.to_dict(), "agent_id": item["agent_id"], "agent_name": item["agent_name"],
                "created_at": time.time()})
        await self._follow(run_id, item["conversation_id"])
        return item

    async def _follow(self, run_id: str, conversation_id: str) -> None:
        """同一次运行里正在等待、现在已经允许的操作不用再逐个确认。"""
        access = await self._access(conversation_id)
        for item in await self._confirmations.list_pending(run_id):
            # 提问和创建方案要用户给出内容，真实设备的运动每次都要确认，都不能自动通过。
            if item["kind"] != "approval" or self._always_confirm(item["tool_name"]):
                continue
            decision = ReviewDecision("ask", permissions=_parse(item.get("permissions") or ()))
            if access.judge(item["tool_name"], decision).verdict == "allow":
                await self._confirmations.resolve(run_id, item["confirmation_id"], approved=True, reason=FOLLOWED)

    async def get(self, conversation_id: str) -> dict[str, Any]:
        """返回 items、full_access 和 tools。没有设置过时是空的，全部逐项询问。"""
        record = await asyncio.to_thread(self._repository.get, conversation_id) or {}
        return {"items": record.get("items", []), "full_access": record.get("full_access", False),
                "tools": record.get("tools", {})}

    async def update(self, conversation_id: str, *, full_access: bool | None = None,
                     tools: Mapping[str, str] | None = None, run_id: str = "") -> None:
        """只修改给出的部分，工具的规则为空表示移出名单。run_id 是进行中的任务，现在允许的等待项一起通过。"""
        tools = dict(tools or {})
        for name, rule in tools.items():
            if not self._configurable(name):
                raise ValueError(f"不能设置这个工具的审批: {name}")
            if rule and rule not in TOOL_RULES:
                raise ValueError("工具的审批规则必须是 allow、ask，或者为空")
        await asyncio.to_thread(self._repository.update, conversation_id, full_access, tools)
        if run_id:
            await self._follow(run_id, conversation_id)

    async def revoke(self, conversation_id: str, permission_id: str) -> None:
        """下一次操作时重新询问。已经撤销过时不报错。"""
        await asyncio.to_thread(self._repository.remove, conversation_id, permission_id)

    async def copy(self, source_id: str, target_id: str) -> None:
        """新会话沿用来源会话现在的权限，之后互不影响。重复调用不会覆盖新会话后来的修改。"""
        if not source_id or not target_id or source_id == target_id:
            raise ValueError("缺少来源会话或新会话")
        await asyncio.to_thread(self._repository.create, target_id, await self.get(source_id))

    async def delete(self, conversation_id: str) -> None:
        await asyncio.to_thread(self._repository.delete, conversation_id)
