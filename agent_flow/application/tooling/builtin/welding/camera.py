"""相机采集工具。二维图像和点云采集成功后创建卡片，结果里带卡片的引用。"""
from __future__ import annotations

from functools import partial
from typing import Any

from application.ports.welding import Camera
from application.tooling.binding import ToolBinding, ToolContext
from application.tooling.builtin.artifacts import publish_artifact
from domain.tool import Tool, ToolError


def _empty_input_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {},
        "additionalProperties": False,
    }


CAMERA_CAPTURE_2D = Tool(
    name="camera_capture_2d",
    description=(
        "通过相机微服务采集一张 2D 图像。若相机尚未连接，工具会自动发现并连接相机；"
        "采集成功后返回文件地址，并创建图片卡片，reference 是卡片的引用，不要再调用 inline_artifact。"
    ),
    field="camera",
    input_schema=_empty_input_schema(),
)

CAMERA_CAPTURE_DEPTH = Tool(
    name="camera_capture_depth",
    description=(
        "通过相机微服务采集一张深度图。若相机尚未连接，工具会自动发现并连接相机；"
        "深度图以 TIFF 文件保存，工具返回可下载地址。"
    ),
    field="camera",
    input_schema=_empty_input_schema(),
)

CAMERA_CAPTURE_POINT_CLOUD = Tool(
    name="camera_capture_point_cloud",
    description=(
        "通过相机微服务采集完整纹理点云，并创建可交互的点云卡片，reference 是卡片的引用，不要再调用 inline_artifact。"
        "采集参数固定为最高表面平滑、噪声去除、离群点去除和边缘保留质量。"
    ),
    field="camera",
    input_schema=_empty_input_schema(),
)


def _point_cloud_file(files: dict[str, Any]) -> tuple[str, str]:
    for key in (
        "transformed_textured_point_cloud",
        "transformed_point_cloud",
        "textured_point_cloud",
        "point_cloud",
    ):
        path = files.get(key)
        if path:
            return key, str(path)
    return "", ""


def _preview(kind: str, result: dict[str, Any]) -> dict[str, Any] | None:
    """采集结果的产物卡片，深度图没有预览。"""
    files, urls = result.get("files") or {}, result.get("file_urls") or {}
    metadata = {"capture_id": result.get("capture_id", ""), "captured_at": result.get("captured_at", "")}
    if kind == "2d" and urls.get("image_2d"):
        return {"type": "image", "title": "相机 2D 图像", "url": urls["image_2d"], "alt": "相机采集的 2D 图像",
                "mime_type": "image/png", "editable": False,
                "metadata": {**metadata, "file_path": files.get("image_2d", "")}}
    if kind != "point-cloud":
        return None
    file_type, file_path = _point_cloud_file(files)
    if not urls.get(file_type):
        return None
    stats = result.get("point_cloud") or {}
    return {"type": "point_cloud", "title": "点云预览", "url": urls[file_type],
            "source_label": file_path.rsplit("/", 1)[-1], "mime_type": "application/octet-stream",
            "point_count": int(stats.get("saved_points") or 0), "editable": False,
            "metadata": {**metadata, "file_path": file_path, "file_type": file_type, "point_cloud": stats}}


async def _handle(camera: Camera, kind: str, context: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    try:
        result = await camera.capture(kind)
        artifact = _preview(kind, result)
    except Exception as exc:
        raise ToolError(f"相机采集失败: {exc}") from exc
    if artifact:
        return {**result, "reference": await publish_artifact(context, artifact["type"], artifact)}
    return result


def camera_tools(camera: Camera) -> list[ToolBinding]:
    return [ToolBinding(tool, partial(_handle, camera, kind)) for tool, kind in (
        (CAMERA_CAPTURE_2D, "2d"), (CAMERA_CAPTURE_DEPTH, "depth"), (CAMERA_CAPTURE_POINT_CLOUD, "point-cloud"))]
