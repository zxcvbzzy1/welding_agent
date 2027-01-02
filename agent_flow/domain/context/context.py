"""按顺序拼接各个上下文来源。"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import TypeVar

from domain.context.default_short_term_memory import ShortTermMemory
from domain.context.strategy import fit_window, history_compaction
from domain.ctx import ContextProvider, Ctx

log = logging.getLogger(__name__)
T = TypeVar("T")
TOOL_FIELD = "tool_respond"


class ContextEngine:

    def __init__(
        self,
        providers: list[ContextProvider],
        memory:    ShortTermMemory,
        *, summarize=None, notify=None,
    ) -> None:
        self.providers = providers
        self._memory    = memory
        self.summarize, self.notify = summarize, notify
        self._compact_lock = asyncio.Lock()
        self.last_sections = []
        self.last_text = ""
        self.last_ctx: Ctx | None = None

    async def fit(self, c: Ctx, window: int, messages: Callable[[str], T], *, measure: Callable[[T], int],
                  confirm_retry: Callable[[], Awaitable[None]]) -> T:
        """拼接上下文并交给 messages 组成模型输入，接近 window 时压缩较早的工具反馈。"""
        rule = history_compaction(self.providers)
        self.build(c)

        async def compact(force: bool) -> bool | None:
            async with self._compact_lock:
                done = await rule.compact(self._memory, TOOL_FIELD, window, force=force, summarize=self.summarize,
                                          notify=self.notify)
            self.refresh_tool_sections()
            return done

        return await fit_window(rule, window, build=lambda: messages(self.last_text), measure=measure,
                                compact=compact, confirm_retry=confirm_retry)

    def build(self, c: Ctx, *, exclude: frozenset[str] = frozenset()) -> str:
        self.last_sections = []
        self.last_ctx = c
        for p in self.providers:
            if not p.enabled or p.name in exclude:
                continue
            try:
                text = "\n\n".join(piece for piece in p.get(c) if piece.strip())
                if text:
                    self.last_sections.append({"name": p.name, "text": text, "provider": p})
            except Exception:
                log.exception("Context provider failed: %s", p.name)
        self.last_text = "\n\n".join(section['text'] for section in self.last_sections)
        return self.last_text

    def refresh_tool_sections(self) -> str:
        """Refresh tools on a retry, without consuming other providers again."""
        for section in self.last_sections:
            provider = section['provider']
            if getattr(provider, 'field', None) == TOOL_FIELD:
                section['text'] = "\n\n".join(provider.get(self.last_ctx))
        self.last_text = "\n\n".join(s['text'] for s in self.last_sections if s['text'].strip())
        return self.last_text

    def get_memory(self) -> ShortTermMemory:
        return self._memory
