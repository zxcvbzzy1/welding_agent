"""机械臂工具。真实运动每次都要用户确认，完全访问和“本会话都允许”对它们无效。"""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from functools import partial
from typing import Any

from application.ports.welding import MAX_DELTA_VALUE, RobotArm
from application.tooling.binding import ToolBinding, ToolContext
from application.tooling.builtin.welding.calls import declared, local_path, run_cancellable
from domain.agent.agent import Agent
from domain.tool import ReviewDecision, Tool, ToolError, ToolResult

ROBOT_MOVE_TO = Tool(
    name="robot_move_to",
    description=(
        "控制 FAIRINO 机器人 TCP 直线移动到绝对目标位姿。"
        "只需要提供 target_pose: [x, y, z, rx, ry, rz]。"
    ),
    field="robot",
    input_schema={
        "type": "object",
        "properties": {
            "target_pose": {
                "type": "array",
                "description": "绝对目标 TCP 位姿 [x, y, z, rx, ry, rz]，位置单位 mm，角度单位 degree",
                "items": {"type": "number"},
                "minItems": 6,
                "maxItems": 6,
            }
        },
        "required": ["target_pose"],
        "additionalProperties": False,
    },
    metadata={"require_human_confirm": True},
    approval_configurable=False,
)


ROBOT_MOVE_BY = Tool(
    name="robot_move_by",
    description=(
        "控制 FAIRINO 机器人 TCP 按增量做直线运动。"
        "只需要提供 delta_pose: [dx, dy, dz, drx, dry, drz]"
    ),
    field="robot",
    input_schema={
        "type": "object",
        "properties": {
            "delta_pose": {
                "type": "array",
                "description": "TCP 增量 [dx, dy, dz, drx, dry, drz]",
                "items": {"type": "number", "minimum": -MAX_DELTA_VALUE, "maximum": MAX_DELTA_VALUE},
                "minItems": 6,
                "maxItems": 6,
            }
        },
        "required": ["delta_pose"],
        "additionalProperties": False,
    },
    metadata={"require_human_confirm": True},
    approval_configurable=False,
)


ROBOT_GET_CURRENT_POSE = Tool(
    name="robot_get_current_pose",
    description="获取 FAIRINO 机器人当前末端执行器 TCP 位姿，返回格式为 [x, y, z, rx, ry, rz]。",
    field="robot",
    input_schema={
        "type": "object",
        "properties": {},
        "additionalProperties": False,
    },
)


ROBOT_MOVE_SEAM = Tool(
    name="robot_move_seam", field="robot",
    description=(
        "读取 point_cloud_weld_seams 输出的 JSON，执行指定单条焊缝的接近、沿缝直线运动和退刀。"
        "默认 dry_run=true，仅校验和展示轨迹，不连接机器人。实际执行前必须已到轨迹接近点，"
        "且当前工具为指定的已标定焊枪 TCP、工件坐标系为 0；位置/姿态误差不得超过 2 mm/2 度。"
        "tool_id 必须与提取时的 TCP 轴向修正对应。实际运动需要人工确认，任一点失败即停止。"
        "不负责焊缝间空移，不控制起弧。vel 为速度百分比。"
    ),
    input_schema={
        "type": "object", "additionalProperties": False,
        "required": ["trajectory_path", "seam_id", "tool_id"],
        "properties": {
            "trajectory_path": {"type": "string", "description": "提取工具输出的 trajectory.json 本地路径"},
            "seam_id": {"type": "string", "description": "单条焊缝编号，例如 L1"},
            "tool_id": {"type": "integer", "minimum": 1, "maximum": 14, "description": "已标定焊枪工具编号"},
            "vel": {"type": "number", "exclusiveMinimum": 0, "maximum": 100, "default": 5.0},
            "dry_run": {"type": "boolean", "default": True},
        },
    },
    metadata={"require_human_confirm": True},
    approval_configurable=False,
)


def _review_motion(agent: Agent, arguments: dict[str, Any]) -> ReviewDecision:
    return ReviewDecision("ask", "机械臂将真实运动，请确认目标位姿和周围环境安全")


def _review_seam(agent: Agent, arguments: dict[str, Any]) -> ReviewDecision:
    """离线预览不需要确认。参数不是布尔值时也要确认，由执行时报告错误。"""
    if arguments.get("dry_run", True) is True:
        return ReviewDecision("allow")
    return ReviewDecision("ask", "机械臂将真实执行单条焊缝的接近、沿缝运动和退刀，请确认轨迹、焊枪编号和周围环境安全")


async def _simple(call: Callable[..., dict[str, Any]], fields: tuple[str, ...], context: ToolContext,
                  arguments: dict[str, Any]) -> dict[str, Any]:
    missing = [name for name in fields if name not in arguments]
    if missing:
        raise ToolError(f"缺少参数 {'、'.join(missing)}")
    try:
        return await asyncio.to_thread(call, *(arguments[name] for name in fields))
    except Exception as exc:
        raise ToolError(f"机器人运动失败: {exc}") from exc


async def _seam(robot: RobotArm, context: ToolContext, arguments: dict[str, Any]) -> ToolResult:
    values = declared(ROBOT_MOVE_SEAM, arguments)
    values["trajectory_path"] = local_path(context, values.get("trajectory_path"))
    try:
        # 已经发出的一段运动不能撤回，取消以后不再发送后面的点，等连接关闭再结束。
        response = await run_cancellable(lambda cancel: robot.move_seam(**values, cancel_event=cancel), finish=True)
    except Exception as exc:
        raise ToolError(f"机器人运动失败: {exc}") from exc
    return ToolResult(response["success"], response)


def robot_tools(robot: RobotArm) -> list[ToolBinding]:
    return [
        ToolBinding(ROBOT_MOVE_TO, partial(_simple, robot.move_to, ("target_pose",)), _review_motion),
        ToolBinding(ROBOT_MOVE_BY, partial(_simple, robot.move_by, ("delta_pose",)), _review_motion),
        ToolBinding(ROBOT_GET_CURRENT_POSE, partial(_simple, robot.get_current_pose, ())),
        ToolBinding(ROBOT_MOVE_SEAM, partial(_seam, robot), _review_seam)]
