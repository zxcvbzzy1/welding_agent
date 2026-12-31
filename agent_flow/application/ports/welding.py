"""焊接工具使用的设备、计算服务和预览文件。infra.welding 提供实现。"""
from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from threading import Event
from typing import Any, Protocol

# robot_move_by 每个分量的上限，位置单位 mm，角度单位 degree。
MAX_DELTA_VALUE = 300.0

Record = dict[str, Any]


class Camera(Protocol):
    async def capture(self, kind: str) -> Record:
        """kind 为 2d、depth 或 point-cloud。需要时自动连接相机，结果里的 file_urls 是可以访问的地址。"""


class RobotArm(Protocol):
    """真实的机械臂。都是阻塞调用，同一时间只执行一个。"""

    def move_to(self, target_pose: Sequence[float]) -> Record: ...

    def move_by(self, delta_pose: Sequence[float]) -> Record: ...

    def get_current_pose(self) -> Record: ...

    def move_seam(self, trajectory_path: str, seam_id: str, tool_id: int, *, vel: float = 5.0, dry_run: bool = True,
                  cancel_event: Event | None = None) -> Record: ...


class SeamPlanner(Protocol):
    """计算焊缝和轨迹，不连接机械臂。文件写入 output 目录。"""

    def plan_cad(self, output: Path, arguments: Record) -> Record: ...

    def extract_point_cloud(self, output: Path, arguments: Record, cancel: Event) -> Record: ...


class PointClouds(Protocol):
    """展示过的点云。保存的是副本，工作目录删除以后仍能查看。"""

    def create(self, path: Path, *, workspace: Path, owner_id: str, run_id: str) -> Record: ...

    def open(self, point_cloud_id: str) -> tuple[Record, Path]:
        """不存在时抛 KeyError。"""


class Simulations(Protocol):
    """机械臂轨迹仿真，计算由焊接服务完成，结果在本地保存一份。"""

    def create(self, arguments: Record, *, owner_id: str, run_id: str, cancel: Event) -> Record: ...

    def open(self, simulation_id: str) -> tuple[Record, Path]:
        """返回记录和仿真数据文件，不存在时抛 KeyError。"""
