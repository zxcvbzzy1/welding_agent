"""diff_editor 工具：先把修改展示给用户，用户应用后才写入文件。"""
from __future__ import annotations

import asyncio
from typing import Any

from application.tooling.binding import ToolBinding, ToolContext
from application.tooling.builtin.artifacts import build_artifact, file_format, file_language, publish_artifact
from application.workspaces.edits import FileEditService, text_digest
from domain.tool import Tool, ToolError

DIFF_EDITOR = Tool(
    name="diff_editor",
    description=(
        "与用户协同修改某个文件的工具，通过 operation 选择操作：\n"
        "- propose_edit：读取目标文件，基于你给出的 new_content 生成一份 Diff 卡片，"
        "由用户在卡片上一键应用后才真正落盘（不要用 file.write 直接覆盖需要协同确认的文件）。"
        "可选 instruction（本次修改说明）、selection（用户选中的局部代码，用于局部修改）。\n"
        "- open_document：把某文件以可编辑文档卡片打开，用户可在卡片内编辑并回写原文件。\n"
        "两个操作都返回卡片的引用，写进最终回答里卡片才会展开显示。\n"
        "路径处理：绝对路径直接使用，相对路径相对于工作目录解析。"
    ),
    field="system",
    input_schema={
        "type": "object",
        "required": ["operation"],
        "properties": {
            "operation": {
                "type": "string",
                "enum": ["propose_edit", "open_document"],
                "description": "要执行的协同编辑操作",
            },
            "propose_edit": {
                "type": "object",
                "description": "提出一处文件修改并生成 Diff 卡片的参数。必填 path、new_content（修改后的完整文件内容）。",
                "properties": {
                    "path": {"type": "string", "description": "目标文件路径（绝对或相对工作目录）"},
                    "new_content": {"type": "string", "description": "修改后的完整文件内容"},
                    "instruction": {"type": "string", "description": "本次修改说明（可选，展示在卡片标题/元信息）"},
                    "selection": {
                        "type": "object",
                        "description": "用户选中的局部代码（局部修改场景，可选）",
                        "properties": {
                            "start": {"type": "integer", "description": "选区起始偏移（可选）"},
                            "end": {"type": "integer", "description": "选区结束偏移（可选）"},
                            "text": {"type": "string", "description": "选中的原文本（可选）"},
                        },
                    },
                },
            },
            "open_document": {
                "type": "object",
                "description": "把某文件以可编辑文档卡片打开的参数。必填 path。",
                "properties": {
                    "path": {"type": "string", "description": "目标文件路径"},
                    "title": {"type": "string", "description": "卡片标题（可选）"},
                },
            },
        },
    },
)


class DiffEditor:
    def __init__(self, edits: FileEditService):
        self._edits = edits
        self._operations = {"propose_edit": self._propose, "open_document": self._open}

    async def handle(self, context: ToolContext, arguments: dict[str, Any]) -> str:
        operation = str(arguments.get("operation") or "").strip().lower()
        if operation not in self._operations:
            raise ToolError(f"不支持的 operation: {operation}")
        params = arguments.get(operation)
        if not isinstance(params, dict) or not params.get("path"):
            raise ToolError(f"操作 {operation} 需要提供 `{operation}` 参数对象，并包含 path")
        try:
            return await self._operations[operation](context, params)
        except (ValueError, KeyError, OSError) as exc:
            raise ToolError(f"{operation} 失败: {exc}") from exc

    @staticmethod
    def _metadata(context: ToolContext, **extra: Any) -> dict[str, Any]:
        return {"agent_id": context.agent.id, "run_id": context.run_id,
                "workspace_id": context.agent.run.workspace_id, "kind": "diff_editor", **extra}

    async def _propose(self, context: ToolContext, params: dict[str, Any]) -> str:
        if "new_content" not in params:
            raise ValueError("需要提供 new_content（修改后的完整文件内容）")
        instruction = str(params.get("instruction") or "")
        proposed = await asyncio.to_thread(self._edits.propose, context.agent.work_path, params["path"],
                                           str(params["new_content"]))
        if proposed is None:
            return f"{params['path']}: 新内容与当前文件一致，无需修改。"
        edit, before = proposed
        title = f"编辑 {edit.path}" + (f" · {instruction[:40]}" if instruction else "")
        reference = await publish_artifact(context, "diff", build_artifact("diff", {
            "title": title, "before": before, "after": edit.after, "file_path": edit.path,
            "language": file_language(edit.path), "metadata": self._metadata(
                context, edit_id=edit.edit_id, base_sha=edit.base_sha, instruction=instruction,
                selection=params.get("selection") or None, is_new_file=before == "")}))
        return f"已生成 Diff（edit_id={edit.edit_id}），用户在卡片上应用后才会写入。文件: {edit.path}。引用：{reference}"

    async def _open(self, context: ToolContext, params: dict[str, Any]) -> str:
        root = context.agent.work_path
        if not await asyncio.to_thread(self._edits.exists, root, params["path"]):
            raise ValueError(f"文件不存在: {params['path']}")
        path, content = await asyncio.to_thread(self._edits.read, root, params["path"])
        reference = await publish_artifact(context, "document", build_artifact("document", {
            "title": params.get("title") or path, "content": content, "format": file_format(path),
            "language": file_language(path), "editable": True,
            "metadata": self._metadata(context, file_path=path, base_sha=text_digest(content))}))
        return f"已创建可编辑文档卡片: {path}。引用：{reference}"


def diff_editor_tool(edits: FileEditService) -> ToolBinding:
    return ToolBinding(DIFF_EDITOR, DiffEditor(edits).handle)
