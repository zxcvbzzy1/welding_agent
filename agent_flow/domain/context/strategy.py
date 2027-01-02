from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any, TypeVar

from domain.context.short_term_memory import ShortTermMemory, memory_field
from domain.ctx import Ctx
from domain.text import EstimatedTokenCounter

_counter = EstimatedTokenCounter()
T = TypeVar("T")
# 压缩后的历史以这段文字开头，用量统计据此把它归入工具反馈。
TOOL_SUMMARY_TITLE = "## 先前工具反馈：重要事实、已有决策与未完成事项（矛盾时以后面的反馈为准）\n"


@dataclass
class ContextItem:
    """
    Strategy 处理后交给 Provider 的中间结构，不持久化。
    source  : 来源标识，如 "tool:search#1"
    content : 实际注入 prompt 的文本
    metadata: 透传的额外信息，Provider 可按需使用
    """
    source:   str
    content:  str
    metadata: dict = field(default_factory=dict)

    @property
    def tokens(self) -> int:
        return max(1, len(self.content))

class ContextStrategy(ABC):
    """
    从 ShortTermMemory 取原文，处理后返回 ContextItem 列表。
    支持 | 运算符串联成 Pipeline。
    """

    @abstractmethod
    def apply(self, memory: ShortTermMemory, field: memory_field, c: Ctx) -> list[ContextItem]:
        ...

    def __or__(self, other: ContextStrategy) -> StrategyPipeline:
        return StrategyPipeline([self, other])


class ItemStrategy(ContextStrategy, ABC):
    """
    只对已有 ContextItem 列表做变换，不再读 memory。
    Pipeline 中第二个及之后的策略应继承此类。
    """

    def apply(self, memory: ShortTermMemory, field: memory_field, c: Ctx) -> list[ContextItem]:
        # 单独使用时从 memory 拿指定 field 的原文再变换
        items = FullHistoryStrategy().apply(memory, field, c)
        return self.transform(items, c)

    @abstractmethod
    def transform(self, items: list[ContextItem], c: Ctx) -> list[ContextItem]:
        ...

class StrategyPipeline(ContextStrategy):
    """
    串联多个策略，前者输出作为后者输入。
    注意：Pipeline 内第一个策略从 memory 读取，
    后续策略接收上一个策略产出的 ContextItem 列表。
    """

    def __init__(self, strategies: list[ContextStrategy]) -> None:
        self._strategies = strategies

    def apply(self, memory: ShortTermMemory, field: memory_field, c: Ctx) -> list[ContextItem]:
        # 第一个策略从 memory 产出初始 items
        items = self._strategies[0].apply(memory, field, c)
        # 后续策略对 items 做变换，用 ItemStrategy 包装
        for s in self._strategies[1:]:
            if isinstance(s, ItemStrategy):
                items = s.transform(items, c)
            else:
                # 非 ItemStrategy 重新从 memory 读，结果追加
                items = s.apply(memory, field, c)
        return items

    def __or__(self, other: ContextStrategy) -> StrategyPipeline:
        return StrategyPipeline([*self._strategies, other])





# ── 内置策略 ─────────────────────────────────────────────────────

class FullHistoryStrategy(ContextStrategy):
    """透传所有输出原文，不做任何处理。"""

    def apply(self, memory: ShortTermMemory, field: memory_field, c: Ctx) -> list[ContextItem]:
        items: list[ContextItem] = []

        counts = {}
        for index, (key, raw) in enumerate(memory.iter_field(field)):
            counts[key] = counts.get(key, 0) + 1
            if raw:
                items.append(ContextItem(
                    source=f"{key}#{index + 1 if field == 'tool_respond' else counts[key]}", content=raw,
                    metadata={"field": field, "name": key, "tool_name": key, "call_index": counts[key]},
                ))
        return items


async def summarize_history(summarize, history: list[tuple[str, str]], recent: list[tuple[str, str]]) -> str:
    """最多尝试三次，仍失败时抛出异常，由调用方保留原文。"""
    if summarize is None:
        raise RuntimeError("未配置上下文摘要回调")
    for attempt in range(3):
        try:
            summary = await summarize(history, recent)
            if not isinstance(summary, str) or not summary.strip():
                raise ValueError("上下文摘要为空")
            return summary.strip()
        except Exception:
            if attempt == 2:
                raise
            await asyncio.sleep(attempt + 1)
    raise AssertionError("unreachable")


class CompactHistoryStrategy(FullHistoryStrategy):
    """输入接近上下文上限时，把较早的工具反馈归纳成摘要，最新的几轮保留原文。"""

    summary_key = "__previous_tool_feedback__"
    # 达到这个比例就放不下了，剩下的空间留给模型输出。
    full_ratio = 0.95
    # 保留的原文最多占上下文的这个比例。
    keep_ratio = 0.2

    def __init__(self, trigger_ratio: float = 0.9, keep_recent: int = 10):
        if not self.keep_ratio < trigger_ratio <= self.full_ratio or keep_recent < 1:
            raise ValueError(f"触发压缩的比例必须大于 {self.keep_ratio}，不超过 {self.full_ratio}，并且至少保留 1 条原文")
        self.trigger_ratio, self.keep_recent = trigger_ratio, keep_recent

    def due(self, tokens: int, window: int) -> bool:
        return tokens >= window * self.trigger_ratio

    def full(self, tokens: int, window: int) -> bool:
        return tokens > window * self.full_ratio

    def older(self, rounds: Sequence[tuple[int, int]], window: int, *, force: bool = False) -> int:
        """rounds 是每一轮的反馈条数和 token 数，返回从最早开始有多少轮需要归纳。

        最新一轮总是保留。force 表示已经放不下：没有更早的内容时，连保留的部分也归纳。
        """
        count = tokens = 0
        for index in range(len(rounds) - 1, -1, -1):
            count, tokens = count + rounds[index][0], tokens + rounds[index][1]
            if index + 1 < len(rounds) and (count > self.keep_recent or tokens > window * self.keep_ratio):
                return index + 1
        return len(rounds) if force else 0

    async def compact(self, memory: ShortTermMemory, field: memory_field, window: int, *, force: bool = False,
                      summarize=None, notify=None) -> bool | None:
        """压缩短期记忆里的反馈。返回是否成功，没有可以压缩的内容时返回 None。"""
        snapshot = memory.iter_field(field)
        # 第一条是上次的摘要时，和这次的内容一起归纳，只剩摘要时不再压缩。
        start = int(bool(snapshot) and snapshot[0][0] == self.summary_key)
        older = self.older([(1, _counter.count(raw)) for _, raw in snapshot[start:]], window, force=force)
        if not older:
            return None
        replaced, recent = snapshot[:start + older], snapshot[start + older:]

        async def emit(phase, **details):
            if notify is not None:
                await notify(phase, {"field": field, "before_items": len(snapshot), **details})
        await emit("started")
        try:
            summary = await summarize_history(summarize, replaced, recent)
        except Exception as exc:
            await emit("failed", error=str(exc))
            return False
        entry = (self.summary_key, TOOL_SUMMARY_TITLE + summary)
        committed = memory.replace_prefix(field, replaced, [entry])
        try:
            await emit("finished" if committed else "failed", after_items=len(memory.iter_field(field)),
                       **({} if committed else {"error": "压缩期间记忆前缀已变更，保留原文"}))
        except BaseException:
            if committed:
                # A completion notification can itself pause at the runtime guard.
                # Cancellation/revocation there must retain the original feedback;
                # compare the prefix so a concurrent reset is never rolled back.
                memory.replace_prefix(field, [entry], replaced)
            raise
        return committed


def history_compaction(providers: Iterable[Any]) -> CompactHistoryStrategy:
    """工具反馈的压缩设置，沿用上下文配置里的；没有配置时使用默认值。"""
    for provider in providers:
        strategy = getattr(provider, "strategy", None)
        if getattr(provider, "field", None) == "tool_respond" and isinstance(strategy, CompactHistoryStrategy):
            return strategy
    return CompactHistoryStrategy()


class ContextTooLarge(RuntimeError):
    def __init__(self):
        super().__init__("输入超过模型的上下文容量，并且没有可以压缩的工具反馈。请缩短消息，减少收藏、记忆等固定内容，或新建会话")


async def fit_window(rule: CompactHistoryStrategy, window: int, *, build: Callable[[], T], measure: Callable[[T], int],
                     compact: Callable[[bool], Awaitable[bool | None]],
                     confirm_retry: Callable[[], Awaitable[None]]) -> T:
    """拼出这次调用的输入，达到触发比例时先压缩。压缩失败但还放得下时照常继续，放不下时询问用户是否重试。"""
    content = build()
    tokens = measure(content)
    while rule.due(tokens, window):
        force = rule.full(tokens, window)
        compacted = await compact(force)
        content = build()
        tokens = measure(content)
        if not rule.full(tokens, window):
            break
        if compacted is None and force:
            raise ContextTooLarge()
        if compacted is False:
            await confirm_retry()
    return content


class LatestOnlyStrategy(ContextStrategy):
    """只取最新一次输出。"""

    def apply(self, memory: ShortTermMemory, field: memory_field, c: Ctx) -> list[ContextItem]:
        items: list[ContextItem] = []
        for key in memory.keys_by_field(field):
            raw = memory.get(field, key, 0)
            if raw:
                items.append(ContextItem(
                    source=f"{key}#latest",
                    content=raw,
                    metadata={"field": field, "name": key, "tool_name": key},
                ))
        return items


class ConsumeOnceStrategy(ContextStrategy):
    """
    一次性（起始）策略：读取 field 下全部原文注入一次，随即把这些来源从
    memory 删除——同一条信息只会出现在紧接着的一次上下文里，之后不再出现。

    典型用途：错误回灌。Agent 解析失败后把不合规输出写入 error 字段，
    下一轮上下文注入该错误提醒模型纠正；注入完即删除，再下一轮就不再出现
    （除非又产生了新的错误）。

    删除来源需要访问 memory，因此继承 ContextStrategy（apply 能拿到 memory），
    而非只接收 items 的 ItemStrategy。仅用作 pipeline 的起始/唯一策略。
    """

    def apply(self, memory: ShortTermMemory, field: memory_field, c: Ctx) -> list[ContextItem]:
        items: list[ContextItem] = []
        consumed_keys = list(memory.keys_by_field(field))
        for key in consumed_keys:
            for i in range(memory.count(field, key)):
                raw = memory.get(field, key, i + 1)
                if raw:
                    items.append(ContextItem(
                        source=f"{key}#{i+1}",
                        content=raw,
                        metadata={"field": field, "name": key, "tool_name": key, "call_index": i + 1},
                    ))
        # 注入后立即删除来源，保证下一轮不再出现
        for key in consumed_keys:
            memory.delete_key(field, key)
        return items


# 中间策略
class TokenBudgetStrategy(ItemStrategy):
    """超出 token 上限时从最旧的 item 开始丢弃。"""

    def __init__(self, token_limit: int) -> None:
        self._limit = token_limit

    def transform(self, items: list[ContextItem], c: Ctx) -> list[ContextItem]:
        if sum(i.tokens for i in items) <= self._limit:
            return items
        # 从最旧（列表头部）开始丢
        kept = list(items)
        while kept and sum(i.tokens for i in kept) > self._limit:
            kept.pop(0)
        return kept


class RecencyStrategy(ItemStrategy):
    """只保留最近 N 条 item。"""

    def __init__(self, keep_last: int) -> None:
        self._n = keep_last

    def transform(self, items: list[ContextItem], c: Ctx) -> list[ContextItem]:
        return items[-self._n:]


class SummarizeStrategy(ItemStrategy):
    """
    超长 item 替换为摘要。
    outline_fn: (source, content) -> summary_str
    为 None 时降级为截断。
    """

    def __init__(
        self,
        threshold:  int = 800,
        outline_fn: Callable[[str, str], str] | None = None,
    ) -> None:
        self._threshold = threshold
        self._outline_fn = outline_fn

    def transform(self, items: list[ContextItem], c: Ctx) -> list[ContextItem]:
        result: list[ContextItem] = []
        for item in items:
            if len(item.content) <= self._threshold:
                result.append(item)
            else:
                summary = (
                    self._outline_fn(item.source, item.content)
                    if self._outline_fn
                    else item.content[:self._threshold] + "\n\n[内容已截断]"
                )
                result.append(ContextItem(
                    source=item.source,
                    content=summary,
                    metadata={**item.metadata, "summarized": True},
                ))
        return result


class FilterByToolStrategy(ItemStrategy):
    """只保留指定工具名的 item。"""

    def __init__(self, names: list[str]) -> None:
        self._names = set(names)

    def transform(self, items: list[ContextItem], c: Ctx) -> list[ContextItem]:
        return [
            i for i in items
            if i.metadata.get("name") in self._names
        ]

