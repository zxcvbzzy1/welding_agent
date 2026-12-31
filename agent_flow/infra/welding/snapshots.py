"""展示过的点云，每份保存在单独的目录，与智能体的工作目录无关。"""
from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path
from typing import Any
from uuid import uuid4

MAX_POINT_CLOUD_BYTES = 100 * 1024 * 1024
MAX_HEADER_BYTES = 64 * 1024


def read_ply_header(stream) -> int:
    """Validate a bounded ASCII header, leaving the binary/ascii body untouched."""
    header = bytearray()
    while len(header) < MAX_HEADER_BYTES:
        line = stream.readline(MAX_HEADER_BYTES - len(header))
        header.extend(line)
        if not line:
            break
        if line.rstrip(b"\r\n") == b"end_header":
            break
    lines = header.decode("ascii", errors="replace").splitlines()
    if not lines or lines[0] != "ply" or lines[-1] != "end_header":
        raise ValueError("文件不是有效的 PLY，或文件头超过 64 KiB")
    if not any(line in {"format ascii 1.0", "format binary_little_endian 1.0", "format binary_big_endian 1.0"} for line in lines):
        raise ValueError("不支持的 PLY 格式")
    vertex_count = 0
    vertex_properties = set()
    current_element = ""
    for line in lines:
        values = line.split()
        if values[:1] == ["element"] and len(values) == 3:
            current_element = values[1]
            if current_element == "vertex":
                vertex_count = int(values[2])
        elif current_element == "vertex" and values[:1] == ["property"] and len(values) == 3:
            vertex_properties.add(values[2])
    if vertex_count <= 0 or not {"x", "y", "z"}.issubset(vertex_properties):
        raise ValueError("PLY 必须包含非空 vertex 点集及 x、y、z 坐标")
    return vertex_count


class PointCloudSnapshots:
    def __init__(self, root: Path, allowed_roots: list[Path]):
        self._root, self._allowed = root, [item.resolve() for item in allowed_roots]

    def create(self, path: Path, *, workspace: Path, owner_id: str, run_id: str) -> dict[str, Any]:
        path = path.resolve()
        if not any(path.is_relative_to(root) for root in (workspace.resolve(), *self._allowed)):
            raise ValueError("点云路径不在允许目录内；请使用工作目录，或在配置里添加 welding.point_cloud_roots")
        if path.suffix.lower() != ".ply" or not path.is_file():
            raise ValueError("点云文件不存在或不是 .ply 文件")
        identity = uuid4().hex
        directory = self._root / identity
        directory.mkdir(parents=True)
        try:
            point_count, size = _copy(path, directory / "points.ply")
            record = {"point_cloud_id": identity, "owner_id": owner_id, "run_id": run_id, "source_label": path.name,
                      "point_count": point_count, "size": size}
            # 最后写入说明文件，没有写完的副本不能读取。
            (directory / "metadata.json").write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
            return record
        except BaseException:
            shutil.rmtree(directory)
            raise

    def open(self, point_cloud_id: str) -> tuple[dict[str, Any], Path]:
        if re.fullmatch(r"[a-f0-9]{32}", point_cloud_id) is None:
            raise KeyError(point_cloud_id)
        directory = self._root / point_cloud_id
        path = directory / "points.ply"
        try:
            return json.loads((directory / "metadata.json").read_text(encoding="utf-8")), path
        except FileNotFoundError:
            raise KeyError(point_cloud_id) from None


def _copy(source_path: Path, target: Path) -> tuple[int, int]:
    """返回点数和字节数。"""
    with source_path.open("rb") as source, target.open("xb") as output:
        if os.fstat(source.fileno()).st_size > MAX_POINT_CLOUD_BYTES:
            raise ValueError("点云文件不能超过 100 MiB")
        point_count, size = read_ply_header(source), 0
        source.seek(0)
        while chunk := source.read(1024 * 1024):
            size += len(chunk)
            if size > MAX_POINT_CLOUD_BYTES:
                raise ValueError("点云文件不能超过 100 MiB")
            output.write(chunk)
    return point_count, size
