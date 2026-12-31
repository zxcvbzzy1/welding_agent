"""焊接工具共用的调用方式。"""
from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from pathlib import Path
from threading import Event
from typing import Any

from application.tooling.binding import ToolContext
from domain.tool import Tool


def declared(tool: Tool, arguments: dict[str, Any]) -> dict[str, Any]:
    """只取工具说明里写明的参数。"""
    return {key: arguments[key] for key in tool.input_schema["properties"] if key in arguments}


def local_path(context: ToolContext, value: Any) -> Any:
    """相对路径以工作目录为准。没有这个文件时原样返回，它可能是焊接服务上的路径。"""
    if not isinstance(value, str) or not value:
        return value
    path = Path(context.agent.work_path) / Path(value).expanduser()
    return str(path) if path.is_file() else value


def output_directory(context: ToolContext, name: str) -> Path:
    """每次生成使用单独的目录，不覆盖之前的结果。"""
    return Path(context.agent.work_path) / "welding" / name / uuid.uuid4().hex


async def run_cancellable(call: Callable[[Event], Any], *, finish: bool = False) -> Any:
    """在线程里执行，任务取消时通知它停止。finish 表示等它收尾以后再结束。"""
    cancel = Event()
    worker = asyncio.create_task(asyncio.to_thread(call, cancel))
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError:
        cancel.set()
        # 取出异常，避免日志里出现未处理的提示。
        worker.add_done_callback(lambda task: task.cancelled() or task.exception())
        if finish:
            await asyncio.wait([worker])
        raise
