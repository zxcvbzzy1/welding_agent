"""装配焊接工具用到的设备、计算服务和预览。"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from application.ports.welding import Camera, RobotArm, SeamPlanner
from application.welding.previews import WeldingPreviews
from bootstrap.settings import WeldingSettings
from infra.welding.camera import CameraHttpClient
from infra.welding.planner import LocalAndRemotePlanner
from infra.welding.robot_arm import RobotMotionTool
from infra.welding.simulations import RemoteSimulations
from infra.welding.snapshots import PointCloudSnapshots
from infra.welding.weld_service import WeldService


@dataclass(frozen=True)
class Welding:
    camera: Camera
    robot: RobotArm
    planner: SeamPlanner
    previews: WeldingPreviews


def build_welding(settings: WeldingSettings, root: Path) -> Welding:
    """创建对象时不连接任何设备。"""
    service = WeldService(settings.service.url, settings.service.timeout)
    return Welding(
        CameraHttpClient(settings.camera.base_url, settings.camera.serial_number), RobotMotionTool(settings.robot.ip),
        LocalAndRemotePlanner(service),
        WeldingPreviews(PointCloudSnapshots(root / "point_clouds", settings.point_cloud_roots),
                        RemoteSimulations(service, root / "robot_simulations")))
