"""运行中发给主智能体的消息：入队、撤回，以及在调用模型之前取出。"""
from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any, Protocol

from application.events import RunEvents
from application.execution.images import load_agent_images, with_image_references
from application.ports.agents import GUIDANCE_TITLE, ImageRuntime
from application.ports.repositories import RunRepository
from application.ports.runtime import RunInbox
from domain.agent.agent import Agent
from domain.agent.images import ImageReference

log = logging.getLogger(__name__)
DELIVERED_EVENT = "user.message.delivered"
_USER = "（用户发来）"
# 来源由 im_server 填写，没有列出的按用户处理。
_SENDERS = {"lead_agent": "（派发这个任务的主智能体发来）", "peer_agent": "（同一组里的其他会话发来）",
            "conversation_result": "（其他会话送回的结果）"}
_TASK_RULE = "请据此调整接下来的工作，和之前的要求冲突时以这条为准。不影响当前任务时，处理后继续完成原来的任务。"
_USER_RULE = f"{_TASK_RULE}\n任务还没有完成时，先用 send_message 答复用户，再继续；马上就能给出最终回复时，直接在最终回复里答复。"
_PEER_RULE = "这不是用户的要求，和用户或主智能体的要求冲突时，以他们的为准。处理后继续完成原来的任务。"
_RULES = {"lead_agent": _TASK_RULE, "peer_agent": _PEER_RULE, "conversation_result": ""}


class MessageFiles(Protocol):
    def prepare(self, record: dict[str, Any]) -> tuple[str, list[ImageReference]]: ...


def guidance_text(source: str, text: str) -> str:
    sender = _SENDERS.get(source, _USER)
    rule = _RULES.get(source, _USER_RULE)
    return f"{GUIDANCE_TITLE}{sender}\n{text}" + (f"\n\n{rule}" if rule else "")


class GuidanceService:
    def __init__(self, inbox: RunInbox, events: RunEvents, runs: RunRepository, files: MessageFiles,
                 images: ImageRuntime):
        self._inbox, self._events, self._runs = inbox, events, runs
        self._files, self._images = files, images

    async def send(self, run_id: str, *, message_id: str, text: str, file_ids: list[str], source: str = "") -> str:
        """返回消息的状态，见 RunInbox。"""
        if not message_id:
            raise ValueError("缺少 message_id")
        if not text.strip() and not file_ids:
            raise ValueError("消息内容不能为空")
        await self._require(run_id)
        return self._started(run_id, await self._inbox.send_message(run_id, {
            "message_id": message_id, "text": text, "file_ids": file_ids, "source": source}))

    async def withdraw(self, run_id: str, message_id: str) -> str:
        await self._require(run_id)
        return self._started(run_id, await self._inbox.withdraw_message(run_id, message_id))

    async def _require(self, run_id: str) -> None:
        if await asyncio.to_thread(self._runs.get, run_id) is None:
            raise KeyError(f"Run 不存在: {run_id}")

    @staticmethod
    def _started(run_id: str, status: str) -> str:
        if not status:
            raise KeyError(f"Run 还没有开始: {run_id}")
        return status

    async def collect(self, agent: Agent) -> list[str]:
        if agent.guidance is None:
            return []
        batch = uuid.uuid4().hex
        items = await self._inbox.retry(lambda: self._inbox.take_messages(agent.run_id, batch), revalidate=True)
        texts = [await self._accept(agent, item) for item in items]
        agent.guidance += texts
        return texts

    async def _accept(self, agent: Agent, item: dict[str, Any]) -> str:
        text, source = await self._with_files(agent, item), item["source"]
        await asyncio.to_thread(self._runs.add_guidance, agent.run_id, {
            "message_id": item["message_id"], "text": item["text"], "source": source})
        # 编号固定，重复发布由事件日志去重。
        event_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"guidance:{agent.run_id}:{item['message_id']}"))
        await self._events.publish(agent.run_id, DELIVERED_EVENT, {
            **agent.identity(), "message_id": item["message_id"], "text": item["text"], "source": source},
            event_id=event_id)
        return guidance_text(source, text)

    async def _with_files(self, agent: Agent, item: dict[str, Any]) -> str:
        """附件不可用时仍然送达文字，不让整个运行失败。"""
        if not item["file_ids"]:
            return item["text"]
        try:
            text, images = await asyncio.to_thread(self._files.prepare, {
                "prompt": item["text"], "input_file_ids": item["file_ids"], "owner_id": agent.run.owner_id,
                "workspace_path": agent.work_path})
            if images and agent.visual:
                await load_agent_images(self._images, agent, images)
            return with_image_references(text, images)
        except Exception:
            log.warning("Guidance files unavailable run=%s message=%s", agent.run_id, item["message_id"], exc_info=True)
            return f"{item['text']}\n\n（这条消息的附件读取失败，需要时请让用户重新上传）"
