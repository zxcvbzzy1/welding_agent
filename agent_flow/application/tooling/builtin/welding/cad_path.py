"""cad_welding_path 工具：从 CAD 网格生成焊接轨迹。"""
from __future__ import annotations

import asyncio
from functools import partial
from typing import Any

from application.ports.welding import SeamPlanner
from application.tooling.binding import ToolBinding, ToolContext
from application.tooling.builtin.welding.calls import declared, local_path, output_directory
from domain.tool import Tool, ToolError

CAD_WELDING_PATH = Tool(
    name="cad_welding_path",
    field="system",
    description=(
        "从本地 CAD 三角网格提取内角焊缝并生成焊接轨迹预览 PNG 和 CSV。"
        "支持 STL/OBJ/PLY/OFF/GLB/GLTF，输入坐标按毫米解释，默认绕 X 轴旋转 90 度。"
        "产物保存到工作目录的 welding 文件夹，返回 image_path、csv_path 和 "
        "inline_artifact_arguments；将后者原样传给 inline_artifact 即可展示图片。"
    ),
    input_schema={
        "type": "object",
        "properties": {
            "model_path": {"type": "string", "description": "本地网格文件绝对路径"},
            "min_length_threshold": {"type": "number", "exclusiveMinimum": 0, "default": 5.0,
                                     "description": "最小焊缝长度（毫米）"},
            "rotation_x_deg": {"type": "number", "default": 90.0, "description": "绕 X 轴旋转角度；不旋转填 0"},
            "home_pos": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3,
                         "description": "旋转后模型坐标系的 Home [x,y,z]；省略则自动计算"},
            "approach_dist": {"type": "number", "exclusiveMinimum": 0,
                              "description": "下枪/退刀距离，默认模型最大尺寸的 0.5 倍"},
            "safe_clearance": {"type": "number", "exclusiveMinimum": 0,
                               "description": "空移表面采样安全间距，默认模型最大尺寸的 0.05 倍"},
            "max_iter": {"type": "integer", "minimum": 1, "maximum": 50000, "default": 3000},
            "seed": {"type": "integer", "minimum": 0, "default": 0, "description": "随机种子，便于复现"},
        },
        "required": ["model_path"],
        "additionalProperties": False,
    },
)


async def _handle(planner: SeamPlanner, context: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    values = declared(CAD_WELDING_PATH, arguments)
    values["model_path"] = local_path(context, values.get("model_path"))
    try:
        # 计算和绘图较慢，在线程里执行。
        return await asyncio.to_thread(planner.plan_cad, output_directory(context, "cad"), values)
    except Exception as exc:
        raise ToolError(f"CAD 焊接轨迹生成失败: {exc}") from exc


def cad_welding_path_tool(planner: SeamPlanner) -> ToolBinding:
    return ToolBinding(CAD_WELDING_PATH, partial(_handle, planner))
