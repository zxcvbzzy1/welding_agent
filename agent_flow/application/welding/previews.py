"""点云、机械臂仿真和本地图片的产物卡片，以及打开卡片时读取的文件。"""
from __future__ import annotations

import base64
import mimetypes
from collections.abc import Callable
from pathlib import Path
from threading import Event
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

from application.ports.welding import PointClouds, Simulations
from domain.ctx_data import RunScope

MAX_IMAGE_BYTES = 10 * 1024 * 1024
IMAGE_TYPES = frozenset({"image/png", "image/jpeg", "image/gif", "image/webp"})
SIMULATION_TITLE = "机械臂轨迹仿真"

Artifact = dict[str, Any]


def _web_address(value: str) -> bool:
    url = urlsplit(value)
    return bool(url.scheme in {"http", "https"} and url.netloc and not url.username and not url.password
                or not url.scheme and not url.netloc and url.path.startswith("/api/im/"))


def _point_cloud(params: dict[str, Any], **values: Any) -> Artifact:
    return {"type": "point_cloud", "title": params.get("title") or "", "source_label": params.get("source_label") or "",
            "mime_type": params.get("mime_type") or "application/octet-stream",
            "point_count": int(params.get("point_count") or 0), "metadata": params.get("metadata") or {},
            "editable": False, **values}


def _simulation(record: dict[str, Any], title: str) -> Artifact:
    return {"type": "robot_simulation", "title": title, "simulation_id": record["simulation_id"],
            "url": f"/api/im/robot-simulations/{record['simulation_id']}", "run_id": record["run_id"],
            "summary": record["summary"], "tcp_calibrated": record["tcp_calibrated"], "editable": False,
            "mime_type": "application/json"}


class WeldingPreviews:
    """owner_id 不符时按不存在处理。"""

    def __init__(self, point_clouds: PointClouds, simulations: Simulations):
        self._point_clouds, self._simulations = point_clouds, simulations

    # ── 生成卡片 ─────────────────────────────────────────────────

    def builder(self, kind: str, params: dict[str, Any]) -> Callable[[RunScope, dict[str, Any]], Artifact] | None:
        """需要读取本地文件的产物由这里生成，其他的返回 None。"""
        if kind == "image" and params.get("file_path"):
            return self._image
        return {"point_cloud": self._point_cloud, "robot_simulation": self._saved_simulation}.get(kind)

    @staticmethod
    def _image(run: RunScope, params: dict[str, Any]) -> Artifact:
        if params.get("url"):
            raise ValueError("image.file_path 与 image.url 只能提供一个")
        root = Path(run.work_path).resolve()
        path = (root / Path(params["file_path"]).expanduser()).resolve()
        if not path.is_relative_to(root):
            raise ValueError("本地图片必须位于当前工作目录内")
        if not path.is_file():
            raise ValueError(f"图片文件不存在: {path}")
        mime_type = mimetypes.guess_type(path.name)[0]
        if mime_type not in IMAGE_TYPES:
            raise ValueError("本地图片仅支持 PNG/JPEG/GIF/WebP")
        if path.stat().st_size > MAX_IMAGE_BYTES:
            raise ValueError("本地图片不能超过 10 MiB")
        # 内容直接放进地址，浏览器不需要访问服务器上的文件。
        content = base64.b64encode(path.read_bytes()).decode("ascii")
        return {"type": "image", "title": params.get("title") or "", "url": f"data:{mime_type};base64,{content}",
                "alt": params.get("alt") or "", "mime_type": mime_type,
                "metadata": {**(params.get("metadata") or {}), "file_path": str(path)}, "editable": False}

    def _point_cloud(self, run: RunScope, params: dict[str, Any]) -> Artifact:
        sources = {key: str(params.get(key) or "").strip() for key in ("file_id", "file_path", "url")}
        if sum(map(bool, sources.values())) != 1:
            raise ValueError("point_cloud 必须且只能提供 file_id、file_path、url 中的一个")
        if sources["file_id"]:
            try:
                file_id = str(UUID(sources["file_id"]))
            except ValueError:
                raise ValueError("point_cloud.file_id 必须是有效的上传文件 UUID") from None
            return _point_cloud(params, file_id=file_id, url=f"/api/im/files/{file_id}/download")
        if sources["file_path"]:
            workspace = Path(run.work_path)
            record = self._point_clouds.create(workspace / Path(sources["file_path"]).expanduser(), workspace=workspace,
                                               owner_id=run.owner_id, run_id=run.run_id)
            identity = record["point_cloud_id"]
            return _point_cloud(params, point_cloud_id=identity, url=f"/api/im/point-clouds/{identity}",
                                point_count=record["point_count"],
                                source_label=params.get("source_label") or record["source_label"])
        if not _web_address(sources["url"]):
            raise ValueError("point_cloud.url 必须是 HTTP/HTTPS 或 /api/im/ 地址；本机文件请使用 file_path")
        return _point_cloud(params, url=sources["url"])

    def _saved_simulation(self, run: RunScope, params: dict[str, Any]) -> Artifact:
        record, _ = self._owned(self._simulations, str(params.get("simulation_id") or ""), run.owner_id, "仿真不存在")
        return _simulation(record, params.get("title") or SIMULATION_TITLE)

    def simulate(self, run: RunScope, arguments: dict[str, Any], cancel: Event) -> Artifact:
        record = self._simulations.create(arguments, owner_id=run.owner_id, run_id=run.run_id, cancel=cancel)
        return _simulation(record, SIMULATION_TITLE)

    # ── 读取内容 ─────────────────────────────────────────────────

    def point_cloud(self, point_cloud_id: str, owner_id: str) -> tuple[str, Path]:
        """返回文件名和内容。"""
        record, path = self._owned(self._point_clouds, point_cloud_id, owner_id, "点云不存在")
        return record["source_label"], path

    def simulation(self, simulation_id: str, owner_id: str) -> tuple[str, Path]:
        _, path = self._owned(self._simulations, simulation_id, owner_id, "仿真不存在")
        return f"{simulation_id}.json", path

    @staticmethod
    def _owned(store: PointClouds | Simulations, identity: str, owner_id: str, message: str) -> tuple[dict[str, Any], Path]:
        try:
            record, path = store.open(identity)
        except KeyError:
            raise KeyError(message) from None
        if not owner_id or record["owner_id"] != owner_id:
            raise KeyError(message)
        return record, path
