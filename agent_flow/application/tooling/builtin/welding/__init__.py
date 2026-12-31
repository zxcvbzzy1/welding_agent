"""焊接工具：相机、机械臂、焊缝提取、轨迹规划和仿真。"""
from __future__ import annotations

from application.ports.welding import Camera, RobotArm, SeamPlanner
from application.tooling.binding import ToolBinding
from application.tooling.builtin.welding.cad_path import cad_welding_path_tool
from application.tooling.builtin.welding.camera import camera_tools
from application.tooling.builtin.welding.point_cloud import point_cloud_weld_seams_tool
from application.tooling.builtin.welding.robot import robot_tools
from application.tooling.builtin.welding.simulation import robot_simulate_trajectory_tool
from application.welding.previews import WeldingPreviews


def welding_tools(camera: Camera, robot: RobotArm, planner: SeamPlanner, previews: WeldingPreviews) -> list[ToolBinding]:
    return [cad_welding_path_tool(planner), point_cloud_weld_seams_tool(planner), *camera_tools(camera),
            *robot_tools(robot), robot_simulate_trajectory_tool(previews)]
