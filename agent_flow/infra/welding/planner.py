"""焊缝和轨迹计算：CAD 在本机计算，点云交给焊接服务。"""
from __future__ import annotations

from pathlib import Path
from threading import Event
from typing import Any

from infra.welding.weld_jobs import run_job
from infra.welding.weld_service import WeldService


class LocalAndRemotePlanner:
    def __init__(self, service: WeldService):
        self._service = service

    def plan_cad(self, output: Path, arguments: dict[str, Any]) -> dict[str, Any]:
        # trimesh、scipy 和 matplotlib 较大，用到时才加载。
        from infra.welding.cad.cad_path import generate_cad_welding_path

        return generate_cad_welding_path(**arguments, output_dir=output)

    def extract_point_cloud(self, output: Path, arguments: dict[str, Any], cancel: Event) -> dict[str, Any]:
        return run_job(self._service, "/api/v1/extractions/point-cloud", arguments, output=output, cancel=cancel)
