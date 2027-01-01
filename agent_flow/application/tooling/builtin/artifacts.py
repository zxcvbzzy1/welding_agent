"""inline_artifact 工具，以及各种产物卡片的内容格式。"""
from __future__ import annotations

import asyncio
import uuid
from functools import partial
from pathlib import Path
from typing import Any

from application.tooling.binding import ToolBinding, ToolContext
from application.welding.previews import WeldingPreviews
from domain.agent.artifacts import CreatedArtifact
from domain.tool import Tool, ToolError

INLINE_ARTIFACT = Tool(
    name="inline_artifact",
    description=(
        "创建可以放进回答的产物卡片，支持图片、diff、可编辑文档、网页、点云预览和机械臂轨迹仿真。用户要求有产物时使用。"
        "结果里的 reference 是这个产物的引用，写进最终回答的位置就是卡片显示的位置。"
        "图片可通过 image.file_path 读取工作目录内的本地图片。"
        "点云优先使用 point_cloud.file_id（上传文件 ID）或 file_path（工作目录内的本地 PLY 路径），无需启动 HTTP 服务。"
    ),
    field="system",
    input_schema={
        "type": "object",
        "properties": {
            "artifact_type": {
                "type": "string",
                "enum": ["image", "diff", "document", "web", "point_cloud", "robot_simulation"],
                "description": "产物类型",
            },
            "image": {
                "type": "object",
                "description": "图片消息产物参数",
                "properties": {
                    "title": {"type": "string", "description": "图片标题"},
                    "url": {"type": "string", "description": "图片 URL"},
                    "file_path": {
                        "type": "string",
                        "description": "工作目录内的本地 PNG/JPEG/GIF/WebP 图片路径，最大 10 MiB；与 url 二选一",
                    },
                    "alt": {"type": "string", "description": "图片替代文本"},
                    "mime_type": {"type": "string", "description": "图片 MIME 类型"},
                    "metadata": {"type": "object", "description": "前端渲染附加信息"},
                },
            },
            "diff": {
                "type": "object",
                "description": "diff 卡片产物参数",
                "properties": {
                    "title": {"type": "string", "description": "diff 标题"},
                    "before": {"type": "string", "description": "修改前内容"},
                    "after": {"type": "string", "description": "修改后内容"},
                    "file_path": {"type": "string", "description": "对应文件路径"},
                    "language": {"type": "string", "description": "代码语言"},
                    "metadata": {"type": "object", "description": "前端渲染附加信息"},
                },
            },
            "document": {
                "type": "object",
                "description": "文档预览产物参数",
                "properties": {
                    "title": {"type": "string", "description": "文档标题"},
                    "content": {"type": "string", "description": "文档内容"},
                    "format": {
                        "type": "string",
                        "description": "文档格式，如 md、py、js、txt、json",
                    },
                    "language": {
                        "type": "string",
                        "description": "代码或文档语言，用于高亮",
                    },
                    "mime_type": {"type": "string", "description": "内容 MIME 类型"},
                    "editable": {"type": "boolean", "description": "是否支持编辑"},
                    "metadata": {"type": "object", "description": "前端渲染附加信息"},
                },
            },
            "web": {
                "type": "object",
                "description": "网页预览产物参数",
                "properties": {
                    "title": {"type": "string", "description": "网页产物标题"},
                    "url": {"type": "string", "description": "网页 URL"},
                    "html": {"type": "string", "description": "网页预览 HTML 内容"},
                    "preview_title": {"type": "string", "description": "网页预览标题"},
                    "metadata": {"type": "object", "description": "前端渲染附加信息"},
                },
            },
            "robot_simulation": {
                "type": "object", "description": "已生成的离线机械臂仿真",
                "required": ["simulation_id"], "properties": {
                    "simulation_id": {"type": "string", "description": "robot_simulate_trajectory 返回的仿真 ID"},
                    "title": {"type": "string"}}},
            "point_cloud": {
                "type": "object",
                "description": "PLY 点云预览，file_id、file_path、url 三选一；优先使用 file_id 或 file_path",
                "oneOf": [{"required": ["file_id"]}, {"required": ["file_path"]}, {"required": ["url"]}],
                "properties": {
                    "title": {"type": "string", "description": "点云标题"},
                    "file_id": {"type": "string", "description": "用户上传的 PLY 文件 ID，使用带鉴权的后端下载接口"},
                    "file_path": {"type": "string", "description": "本地 PLY 路径，最大 100 MiB。仅允许工作目录和配置的 welding.point_cloud_roots 目录；文件会复制为持久化产物"},
                    "url": {"type": "string", "description": "兼容已有相机服务的 HTTP/HTTPS URL；不要填本机文件路径或自行启动临时文件服务"},
                    "source_label": {"type": "string", "description": "预览器显示的文件名"},
                    "mime_type": {"type": "string", "description": "点云文件 MIME 类型"},
                    "point_count": {"type": "integer", "description": "保存的点数量"},
                    "metadata": {"type": "object", "description": "前端渲染附加信息"},
                },
            },
        },
        "required": ["artifact_type"],
    },
)

_FORMATS = {
    "md": ("markdown", "text/markdown"), "markdown": ("markdown", "text/markdown"),
    "py": ("python", "text/x-python"), "js": ("javascript", "text/javascript"),
    "ts": ("typescript", "text/typescript"), "tsx": ("tsx", "text/tsx"), "jsx": ("jsx", "text/jsx"),
    "json": ("json", "application/json"), "html": ("html", "text/html"), "css": ("css", "text/css"),
    "txt": ("text", "text/plain")}
_TEXT_FIELDS = {"image": ("title", "url", "alt"), "diff": ("title", "before", "after", "file_path", "language"),
                "document": ("title", "content"), "web": ("title", "url", "html", "preview_title")}


def file_format(path: str) -> str:
    return Path(path).suffix.lstrip(".").lower() or "txt"


def file_language(path: str) -> str:
    extension = file_format(path)
    return _FORMATS.get(extension, (extension, ""))[0]


def build_artifact(kind: str, params: dict[str, Any]) -> dict[str, Any]:
    if kind not in _TEXT_FIELDS:
        raise ValueError(f"不支持的 artifact_type: {kind}")
    artifact = {"type": kind, **{key: params.get(key) or "" for key in _TEXT_FIELDS[kind]},
                "metadata": params.get("metadata") or {}, "editable": False}
    if kind == "image":
        artifact["mime_type"] = params.get("mime_type") or "image/*"
    elif kind == "web":
        artifact["mime_type"] = "text/html"
    elif kind == "document":
        name = str(params.get("format") or "md").strip().lower()
        language, mime_type = _FORMATS.get(name, (name, "text/plain"))
        artifact.update(format=name, language=params.get("language") or language,
                        mime_type=params.get("mime_type") or mime_type, editable=bool(params.get("editable", True)))
    return artifact


async def publish_artifact(context: ToolContext, kind: str, artifact: dict[str, Any]) -> str:
    """返回产物的引用，工具要把它写进结果，智能体才能放进回答。"""
    created = CreatedArtifact(uuid.uuid4().hex[:6], kind, str(artifact.get("title") or ""))
    await context.publish(f"artifacts.{kind}", {"artifact_type": kind, "ref": created.ref, "artifact": artifact})
    context.agent.artifacts.append(created)
    return created.reference


async def _handle(previews: WeldingPreviews, context: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    kind = str(arguments.get("artifact_type") or "").strip().lower()
    section = arguments.get(kind)
    if not isinstance(section, dict):
        raise ToolError(f"{kind} 产物必须提供 `{kind}` 对象参数")
    try:
        build = previews.builder(kind, section)
        artifact = (await asyncio.to_thread(build, context.agent.run, section) if build
                    else build_artifact(kind, section))
    except (KeyError, OSError, ValueError) as exc:
        detail = exc.args[0] if isinstance(exc, KeyError) else exc
        raise ToolError(f"内联产物创建失败: {detail}") from exc
    reference = await publish_artifact(context, kind, artifact)
    # 内容模型自己写过，不需要再返回一遍。
    return {"artifact_type": kind, "title": artifact["title"], "reference": reference, "status": "已创建"}


def inline_artifact_tool(previews: WeldingPreviews) -> ToolBinding:
    return ToolBinding(INLINE_ARTIFACT, partial(_handle, previews))
