"""机械臂轨迹仿真：由焊接服务计算，结果和归属在本地保存一份。"""
from __future__ import annotations

import json
import re
from pathlib import Path
from threading import Event
from typing import Any

from infra.welding.weld_files import cache_json
from infra.welding.weld_jobs import run_job
from infra.welding.weld_service import WeldService

_IDENTITY = re.compile(r"[a-f0-9]{32}")


class RemoteSimulations:
    def __init__(self, service: WeldService, root: Path):
        self._service, self._root = service, root

    def create(self, arguments: dict[str, Any], *, owner_id: str, run_id: str, cancel: Event) -> dict[str, Any]:
        result = run_job(self._service, "/api/v1/simulations", {"speed_mm_s": 20, **arguments, "run_id": run_id},
                         cancel=cancel)
        identity = str(result.get("simulation_id") or "")
        if _IDENTITY.fullmatch(identity) is None:
            raise ValueError("服务返回的仿真 ID 无效")
        data = self._service.request("GET", f"/api/v1/simulations/{identity}")
        if data.get("simulation_id") != identity:
            raise ValueError("服务返回的仿真 ID 不匹配")
        record = {"simulation_id": identity, "owner_id": owner_id, "run_id": run_id, "summary": data["summary"],
                  "tcp_calibrated": data["tcp_calibrated"]}
        cache_json(self._data(identity), data)
        # 最后写入归属，没有写完的仿真不能读取。
        cache_json(self._record(identity), record)
        return record

    def open(self, simulation_id: str) -> tuple[dict[str, Any], Path]:
        if _IDENTITY.fullmatch(simulation_id) is None:
            raise KeyError(simulation_id)
        try:
            return json.loads(self._record(simulation_id).read_text(encoding="utf-8")), self._data(simulation_id)
        except FileNotFoundError:
            raise KeyError(simulation_id) from None

    def _data(self, identity: str) -> Path:
        return self._root / identity / "simulation.json"

    def _record(self, identity: str) -> Path:
        return self._root / identity / "metadata.json"
