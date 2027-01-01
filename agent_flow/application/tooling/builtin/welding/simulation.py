"""robot_simulate_trajectory 工具：离线仿真并创建卡片，不连接机械臂。"""
from __future__ import annotations

from functools import partial
from typing import Any

from application.tooling.binding import ToolBinding, ToolContext
from application.tooling.builtin.artifacts import publish_artifact
from application.tooling.builtin.welding.calls import declared, local_path, run_cancellable
from application.welding.previews import WeldingPreviews
from domain.tool import Tool, ToolError

ROBOT_SIMULATE_TRAJECTORY = Tool(
    name="robot_simulate_trajectory", field="robot",
    description=("读取 trajectory_path 指向的本地轨迹 JSON，通过 FastAPI/MoveIt 求解并检查 FR5 关节运动，并创建循环播放的仿真卡片，reference 是卡片的引用，不要再调用 inline_artifact。"
                 "输入是文件路径而非 JSON 内容；兼容 point_cloud_weld_seams 的 trajectory_path。"
                 "默认展示全部焊缝，可在卡片内选择 seam_id。不可达点标记失败，不连接或控制真实机械臂。"
                 "tcp_offset_pose 是法兰到焊枪 TCP 的安装位姿，mm/degree；省略时使用临时仿真偏移 [0,0,200,0,0,0]，不代表实际标定。"),
    input_schema={"type": "object", "additionalProperties": False, "required": ["trajectory_path"],
        "properties": {
            "trajectory_path": {"type": "string", "description": "服务器上 schema_version=1 轨迹 JSON 文件路径"},
            "seam_id": {"type": "string", "description": "可选：仅预览指定焊缝；省略展示全部"},
            "tcp_offset_pose": {"type": "array", "items": {"type": "number"}, "minItems": 6, "maxItems": 6,
                                "description": "法兰到 TCP [x,y,z,rx,ry,rz]，mm/degree，Rz Ry Rx"},
            "speed_mm_s": {"type": "number", "exclusiveMinimum": 0, "default": 20}}},
)


async def _handle(previews: WeldingPreviews, context: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    values = declared(ROBOT_SIMULATE_TRAJECTORY, arguments)
    values["trajectory_path"] = local_path(context, values.get("trajectory_path"))
    try:
        artifact = await run_cancellable(lambda cancel: previews.simulate(context.agent.run, values, cancel))
    except Exception as exc:
        raise ToolError(f"轨迹仿真失败: {exc}") from exc
    reference = await publish_artifact(context, "robot_simulation", artifact)
    return {"artifact_type": "robot_simulation", "reference": reference, "artifact": artifact}


def robot_simulate_trajectory_tool(previews: WeldingPreviews) -> ToolBinding:
    return ToolBinding(ROBOT_SIMULATE_TRAJECTORY, partial(_handle, previews))
