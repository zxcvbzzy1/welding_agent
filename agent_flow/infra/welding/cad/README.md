# CAD 焊接轨迹工具

算法和离屏渲染位于 `cad_path.py`，`CADTpath copy.py` 是命令行入口。工具 `cad_welding_path` 的说明和参数在 `application/tooling/builtin/welding/cad_path.py`。

## 智能体调用

```json
{"model_path": "models/small3.stl"}
```

`model_path` 可以是工作目录内的相对路径，也可以是绝对路径。返回 `image_path`、`csv_path`、`seam_count`、`point_count`、计算参数以及 `inline_artifact_arguments`，将后者原样传给 `inline_artifact` 即可展示图片。

每次生成保存在工作目录的 `welding/cad/<ID>/`，包含 PNG 预览和 CSV，不覆盖旧产物。CSV 包含 Index、Stage、相对 Home 的 XYZ（毫米）和 Rx/Ry/Rz（度）。

## 参数与边界

- 输入为 STL/OBJ/PLY/OFF/GLB/GLTF 三角网格，数值坐标按毫米解释；STEP/IGES 需先转换，米制模型需先缩放。
- 默认保留原脚本绕 X 轴旋转 90 度的行为，`rotation_x_deg: 0` 可关闭旋转。
- `min_length_threshold` 默认 5 mm，仅提取近似垂直面的内凹共享边。
- `home_pos` 是旋转后模型坐标系的 `[x,y,z]`；省略则按包围盒生成。
- `approach_dist` 和 `safe_clearance` 默认分别为最大尺寸的 0.5 和 0.05 倍。
- `max_iter` 默认 3000，`seed` 默认 0；固定种子可复现表面采样和随机路径。
- 避障失败时工具返回错误，不再强行用直线连接。平滑轨迹会复检，失败则保留规划折线。
- 这是几何轨迹预览，沿用原脚本的表面点云避障；没有验证实体内部、焊枪体积、下枪/退刀碰撞或机器人运动学，不能据此直接驱动机器人。

## 本地运行

不指定模型时使用同目录的 `small3.stl`：

```bash
cd agent_flow && .venv/bin/python 'infra/welding/cad/CADTpath copy.py'
.venv/bin/python -m pytest tests/test_welding_cad.py -q
```
