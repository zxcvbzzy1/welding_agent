"""给 SDK 的模型接口加上共用的超时重试和运行事件。"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from dataclasses import replace
from typing import Any

from agents import Model, ModelResponse, ModelSettings, OpenAIChatCompletionsModel, Usage
from agents.items import TResponseInputItem
from agents.models.chatcmpl_converter import Converter
from openai import AsyncOpenAI

from application.ports.agents import ModelCall, ModelCalls, ReasoningEvents
from application.ports.metrics import CallMetrics
from application.ports.training import Message, TurnRecording
from infra.agents_sdk.session import TurnSession
from infra.llm.gateway import Fragment, ModelGateway, record_usage

log = logging.getLogger(__name__)
_BODY = {"response.output_text.delta", "response.refusal.delta", "response.function_call_arguments.delta"}
_THINKING = {"response.reasoning_text.delta", "response.reasoning_summary_text.delta"}


def model_settings(gateway: ModelGateway) -> ModelSettings:
    return ModelSettings(max_tokens=gateway.max_tokens, include_usage=True, extra_body={"reasoning_split": True})


def chat_messages(instructions: str | None, items: list[TResponseInputItem]) -> list[dict[str, Any]]:
    """实际会发送的消息，用来估算用量。"""
    messages = [dict(message) for message in Converter.items_to_messages(items)]
    return [{"role": "system", "content": instructions or ""}, *messages]


def reply_message(model: str, output: list[Any]) -> Message | None:
    """模型的回复，格式和下一次调用时带回给模型的相同。没有内容时为 None。"""
    items = [item.model_dump(exclude_unset=True) for item in output]
    messages = Converter.items_to_messages(items, model=model, should_replay_reasoning_content=lambda _: True)
    if not messages:
        return None
    # SDK 只带回调用工具时的思考，最后一次回复的思考要自己补上。
    think = _reasoning(output)
    return {**messages[0], **({"reasoning_content": think} if think else {})}


def _classify(event: Any) -> Fragment:
    if event.type in _BODY:
        return "body" if event.delta else None
    if event.type == "response.output_item.added" and event.item.type == "function_call":
        return "body"
    return "progress" if event.type in _THINKING and event.delta else None


class GatewayModel(Model):
    def __init__(self, gateway: ModelGateway, calls: ModelCalls, events: ReasoningEvents, session: TurnSession,
                 recording: TurnRecording):
        self._gateway, self._calls, self._events = gateway, calls, events
        self._session, self._recording = session, recording
        # DeepSeek、GLM 和 MiniMax 都要求把思考内容带回给模型。
        self._client = _ModelClient(gateway.request_client)
        self._base = OpenAIChatCompletionsModel(gateway.model, self._client,
                                                should_replay_reasoning_content=lambda _: True)

    async def get_response(self, system_instructions, input, model_settings, tools, output_schema, handoffs, tracing,
                           *, previous_response_id=None, conversation_id=None, prompt=None) -> ModelResponse:
        self._session.ensure_active()
        try:
            return await self._respond(system_instructions, input, model_settings, tools, output_schema, handoffs, tracing)
        except asyncio.CancelledError as exc:
            self._session.interrupted = self._session.interrupted or exc
            raise

    async def _respond(self, system_instructions, input, settings, *options) -> ModelResponse:
        session = self._session
        messages = chat_messages(system_instructions, input)
        response = None
        async with self._calls.call(session.agent, session.role, self._gateway, messages, session.tools) as call:
            self._client.metrics = call.metrics
            limited = replace(settings, max_tokens=call.max_tokens)

            def open_stream() -> AsyncIterator[Any]:
                return self._base.stream_response(system_instructions, input, limited, *options)

            stream = self._gateway.attempts(open_stream, _classify, progress=call.report, metrics=call.metrics,
                                            call_id=call.id)
            try:
                async for event in stream:
                    if event.type == "response.output_text.delta":
                        call.delta(event.delta)
                    elif event.type == "response.completed":
                        response = event.response
            finally:
                await stream.aclose()
            if response is None:
                raise RuntimeError("模型没有返回完整的结果")
            self._record(call, response.output)
            session.think, session.note = _reasoning(response.output), _text(response.output)
            await call.complete(session.note)
        await self._publish_turn(response.output)
        return ModelResponse(output=response.output, usage=_usage(response.usage), response_id=None)

    def stream_response(self, *args: Any, **kwargs: Any) -> AsyncIterator[Any]:
        raise NotImplementedError("流式片段已经在 get_response 里发布，请使用 Runner.run")

    def _record(self, call: ModelCall, output: list[Any]) -> None:
        try:
            self._recording.save(call.id, *self._client.sent, reply_message(self._gateway.model, output), call.metrics)
        except Exception:
            log.warning("Training turn was not recorded call=%s", call.id, exc_info=True)

    async def _publish_turn(self, output: list[Any]) -> None:
        session = self._session
        await self._events.think(session.agent, session.think)
        for item in output:
            if item.type == "function_call":
                await self._events.tool_reasoning(session.agent, item.name, item.arguments,
                                                  session.note or session.think)


def _text(output: list[Any]) -> str:
    return "".join(getattr(part, "text", None) or getattr(part, "refusal", None) or ""
                   for item in output if item.type == "message" for part in item.content)


def _reasoning(output: list[Any]) -> str:
    return "".join(part.text for item in output if item.type == "reasoning"
                   for part in (item.summary or item.content or []))


def _usage(usage: Any) -> Usage:
    if usage is None:
        return Usage(requests=1)
    return Usage(requests=1, input_tokens=usage.input_tokens, output_tokens=usage.output_tokens,
                 total_tokens=usage.total_tokens, input_tokens_details=usage.input_tokens_details,
                 output_tokens_details=usage.output_tokens_details)


class _ModelClient:
    """在 SDK 和模型服务之间调整图片格式，并记录用量和实际发送的内容。

    SDK 生成的图片格式是 {"file": {"file_id": …}}，模型服务要求 file_id 在外层。
    SDK 会把没有返回的缓存命中数量填成 0，所以用量要在它转换之前读取。
    """

    def __init__(self, client: AsyncOpenAI):
        self._client, self.metrics = client, CallMetrics()
        self.sent: tuple[list[Message], list[dict[str, Any]]] = [], []  # 最近一次请求的消息和工具
        self.chat = self.completions = self

    def __getattr__(self, name: str) -> Any:
        return getattr(self._client, name)

    async def create(self, **params: Any) -> Any:
        params["messages"] = [{**message, "content": [_flatten(part) for part in message["content"]]}
                              if isinstance(message.get("content"), list) else message
                              for message in params["messages"]]
        tools = params.get("tools")
        self.sent = params["messages"], tools if isinstance(tools, list) else []
        return _MeasuredStream(await self._client.chat.completions.create(**params), self.metrics)


class _MeasuredStream:
    def __init__(self, stream: Any, metrics: CallMetrics):
        self._stream, self._metrics = stream, metrics

    def __getattr__(self, name: str) -> Any:
        return getattr(self._stream, name)

    async def __aiter__(self) -> AsyncIterator[Any]:
        async for chunk in self._stream:
            record_usage(self._metrics, chunk.usage)
            yield chunk


def _flatten(part: dict[str, Any]) -> dict[str, Any]:
    file_id = part.get("file", {}).get("file_id") if part.get("type") == "file" else None
    return {"type": "file", "file_id": file_id} if file_id else part
