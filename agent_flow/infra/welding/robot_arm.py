"""FAIRINO 机器人的运动和位姿读取，由机器人工具调用。"""
from __future__ import annotations

import math
from collections.abc import Sequence

from application.ports.welding import MAX_DELTA_VALUE
from infra.welding.linear_motion import FairinoLinearMotion

TOOL = 0
USER = 0
VEL = 20.0
ACC = 0.0
OVL = 100.0
BLEND_R = -1.0


class RobotMotionTool:
    """每次操作单独连接，结束后断开。同一时间只允许一个操作。"""

    def __init__(self, robot_ip: str):
        self.robot_ip = robot_ip

    def move_to(self, target_pose: Sequence[float]) -> dict:
        pose = _validate_pose(target_pose, "target_pose")
        with FairinoLinearMotion.motion_lock:
            motion = self._connect_motion()
            try:
                motion.move_to(pose)
                return {
                    "message": "机器人运动完成",
                    "mode": "move_to",
                    "target_pose": _round_pose(pose),
                }
            finally:
                motion.robot.CloseRPC()

    def move_by(self, delta_pose: Sequence[float]) -> dict:
        delta = _validate_pose(delta_pose, "delta_pose")
        _validate_delta_limit(delta)
        with FairinoLinearMotion.motion_lock:
            motion = self._connect_motion()
            try:
                reached_pose = motion.move_by(delta, check_delta=True)
                return {
                    "message": "机器人运动完成",
                    "mode": "move_by",
                    "delta_pose": _round_pose(delta),
                    "reached_pose": _round_pose(reached_pose),
                }
            finally:
                motion.robot.CloseRPC()

    def get_current_pose(self) -> dict:
        with FairinoLinearMotion.motion_lock:
            motion = self._connect_motion()
            try:
                pose = motion.current_pose()
                return {
                    "message": "获取机器人当前末端执行器姿态成功",
                    "tcp_pose": _round_pose(pose),
                }
            finally:
                motion.robot.CloseRPC()

    def move_seam(self, trajectory_path, seam_id, tool_id, *, vel=5.0, dry_run=True, cancel_event=None):
        # numpy 和 scipy 只在执行时加载。
        from infra.welding.point_cloud.motion import execute_seam

        return execute_seam(trajectory_path, seam_id, tool_id, vel=vel, dry_run=dry_run,
                            robot_ip=self.robot_ip, cancel_event=cancel_event)

    def _connect_motion(self) -> FairinoLinearMotion:
        return FairinoLinearMotion.connect(
            robot_ip=self.robot_ip,
            tool=TOOL,
            user=USER,
            vel=VEL,
            acc=ACC,
            ovl=OVL,
            blendR=BLEND_R,
            max_linear_delta=MAX_DELTA_VALUE,
            max_angle_delta=MAX_DELTA_VALUE,
        )


def _validate_pose(values: Sequence[float], field_name: str) -> list[float]:
    if not isinstance(values, (list, tuple)):
        raise ValueError(f"{field_name} 必须是长度为 6 的数组")
    pose = [float(v) for v in values]
    if len(pose) != 6 or not all(math.isfinite(value) for value in pose):
        raise ValueError(f"{field_name} 必须是长度为 6 的有限数值数组")
    return pose


def _round_pose(values: Sequence[float] | None) -> list[float] | None:
    if values is None:
        return None
    return [round(float(value), 2) for value in values]


def _validate_delta_limit(delta_pose: Sequence[float]) -> None:
    for index, value in enumerate(delta_pose):
        if abs(float(value)) > MAX_DELTA_VALUE:
            raise ValueError(
                f"delta_pose[{index}]={value} 超过安全限制，"
                f"每个值绝对值必须 <= {MAX_DELTA_VALUE}"
            )
