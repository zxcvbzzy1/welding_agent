"""FAIRINO 机器人的直线运动和位姿读取。"""
from __future__ import annotations

import sys
import threading
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

FAIRINO_SDK_ROOT = Path(__file__).resolve().parents[3] / "fr_robot"

Pose6D = list[float]


class FairinoLinearMotion:
    """Small wrapper around FAIRINO MoveL for Cartesian linear motion."""

    motion_lock = threading.RLock()

    def __init__(
        self,
        robot,
        tool: int = 0,
        user: int = 0,
        vel: float = 20.0,
        acc: float = 0.0,
        ovl: float = 100.0,
        blendR: float = -1.0,
        max_linear_delta: float | None = 50.0,
        max_angle_delta: float | None = 20.0,
    ):
        self.robot = robot
        self.tool = int(tool)
        self.user = int(user)
        self.vel = float(vel)
        self.acc = float(acc)
        self.ovl = float(ovl)
        self.blendR = float(blendR)
        self.max_linear_delta = max_linear_delta
        self.max_angle_delta = max_angle_delta

    @classmethod
    def connect(
        cls,
        robot_ip: str,
        tool: int = 0,
        user: int = 0,
        vel: float = 20.0,
        acc: float = 0.0,
        ovl: float = 100.0,
        blendR: float = -1.0,
        max_linear_delta: float | None = 50.0,
        max_angle_delta: float | None = 20.0,
    ):
        # SDK 放在仓库根目录的 fr_robot，不随代码提交；只有真正连接机器人时才需要。
        if str(FAIRINO_SDK_ROOT) not in sys.path:
            sys.path.append(str(FAIRINO_SDK_ROOT))
        try:
            from fairino import Robot
        except ImportError as exc:
            raise RuntimeError("未安装 FAIRINO SDK；离线提取和 dry_run 仍可使用") from exc
        robot = Robot.RPC(robot_ip)
        return cls(
            robot=robot,
            tool=tool,
            user=user,
            vel=vel,
            acc=acc,
            ovl=ovl,
            blendR=blendR,
            max_linear_delta=max_linear_delta,
            max_angle_delta=max_angle_delta,
        )

    def current_pose(self) -> Pose6D:
        return _get_actual_tcp_pose(self.robot)

    def move_to(
        self,
        desc_pos: Sequence[float],
        tool: int | None = None,
        user: int | None = None,
        vel: float | None = None,
        acc: float | None = None,
        ovl: float | None = None,
        blendR: float | None = None,
        **kwargs,
    ) -> int:
        pose = self._validate_pose(desc_pos)
        error = self.robot.MoveL(
            desc_pos=pose,
            tool=self.tool if tool is None else int(tool),
            user=self.user if user is None else int(user),
            vel=self.vel if vel is None else float(vel),
            acc=self.acc if acc is None else float(acc),
            ovl=self.ovl if ovl is None else float(ovl),
            blendR=self.blendR if blendR is None else float(blendR),
            **kwargs,
        )
        if error != 0:
            raise RuntimeError(f"MoveL failed: {error}")
        return error

    def move_by(
        self,
        delta_pose: Sequence[float],
        check_delta: bool = True,
        **kwargs,
    ) -> Pose6D:
        delta = self._validate_pose(delta_pose)
        if check_delta:
            self._check_delta(delta)
        target = [
            current + delta_value
            for current, delta_value in zip(self.current_pose(), delta)
        ]
        self.move_to(target, **kwargs)
        return target

    @staticmethod
    def _validate_pose(pose: Sequence[float]) -> Pose6D:
        values = [float(v) for v in pose]
        if len(values) != 6:
            raise ValueError("pose must be [x, y, z, rx, ry, rz]")
        return values

    def _check_delta(self, delta: Pose6D) -> None:
        if self.max_linear_delta is not None:
            max_linear = max(abs(v) for v in delta[:3])
            if max_linear > float(self.max_linear_delta):
                raise ValueError(
                    "move_by expects a small delta pose, but linear delta "
                    f"{delta[:3]} exceeds {self.max_linear_delta} mm. "
                    "Use move_to() for an absolute target pose, or pass "
                    "check_delta=False intentionally."
                )
        if self.max_angle_delta is not None:
            max_angle = max(abs(v) for v in delta[3:])
            if max_angle > float(self.max_angle_delta):
                raise ValueError(
                    "move_by expects a small delta pose, but angle delta "
                    f"{delta[3:]} exceeds {self.max_angle_delta} degree. "
                    "Use move_to() for an absolute target pose, or pass "
                    "check_delta=False intentionally."
                )


def _safe_sdk_call(func, *args, **kwargs):
    try:
        return func(*args, **kwargs)
    except TypeError as exc:
        if "_ctypes.CField" in str(exc) or "not subscriptable" in str(exc):
            return None
        raise


def _safe_int(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _safe_float_list(value, expected_len: int) -> list[float] | None:
    try:
        values = [float(value[i]) for i in range(expected_len)]
    except (TypeError, ValueError, IndexError):
        return None
    return values


def _current_robot_observation(robot) -> dict[str, Any]:
    pose = _get_actual_tcp_pose(robot, flag=1)
    observation = {
        "state": pose,
        "tcp_pose": pose,
        "cartesian_position": pose[:3],
        "euler_angles": pose[3:],
        "units": {"position": "mm", "angle": "degree"},
    }

    tool_result = _safe_sdk_call(robot.GetActualTCPNum)
    if isinstance(tool_result, tuple) and tool_result[0] == 0:
        tool_id = _safe_int(tool_result[1])
        if tool_id is not None:
            observation["tool_id"] = tool_id

    user_result = _safe_sdk_call(robot.GetActualWObjNum)
    if isinstance(user_result, tuple) and user_result[0] == 0:
        user_id = _safe_int(user_result[1])
        if user_id is not None:
            observation["user_id"] = user_id

    speed_result = _safe_sdk_call(robot.GetActualTCPSpeed)
    if isinstance(speed_result, tuple) and speed_result[0] == 0:
        tcp_speed = _safe_float_list(speed_result[1], 6)
        if tcp_speed is not None:
            observation["tcp_speed"] = tcp_speed

    return observation


def _get_actual_tcp_pose(robot, flag: int = 1, timeout: float = 3.0) -> Pose6D:
    deadline = time.time() + timeout
    last_error = None

    while time.time() < deadline:
        try:
            result = robot.GetActualTCPPose(flag)
            if isinstance(result, tuple) and result[0] == 0:
                return [float(v) for v in result[1]]
            last_error = result
        except TypeError as exc:
            if "_ctypes.CField" not in str(exc) and "not subscriptable" not in str(exc):
                raise
            last_error = exc

        direct_pose = _get_actual_tcp_pose_from_xmlrpc(robot, flag)
        if direct_pose is not None:
            return direct_pose

        state_pose = _get_actual_tcp_pose_from_state(robot)
        if state_pose is not None:
            return state_pose

        time.sleep(0.05)

    raise RuntimeError(
        "GetActualTCPPose failed because robot realtime state is not ready. "
        "Check robot connection and realtime state port 20004. "
        f"Last error: {last_error}"
    )


def _get_actual_tcp_pose_from_xmlrpc(robot, flag: int) -> Pose6D | None:
    server = getattr(robot, "robot", None)
    if server is None:
        return None

    try:
        result = server.GetActualTCPPose(int(flag))
    except Exception:
        return None

    if not isinstance(result, (list, tuple)) or len(result) < 7:
        return None
    if int(result[0]) != 0:
        return None
    return [float(v) for v in result[1:7]]


def _get_actual_tcp_pose_from_state(robot) -> Pose6D | None:
    state = getattr(robot, "robot_state_pkg", None)
    pose = getattr(state, "tl_cur_pos", None)
    if pose is None or not hasattr(pose, "__getitem__"):
        return None

    try:
        return [float(pose[i]) for i in range(6)]
    except TypeError:
        return None
