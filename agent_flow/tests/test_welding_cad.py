"""CAD 焊接轨迹：预览图、CSV 和参数检查。"""
import csv
from pathlib import Path

import numpy as np
import pytest
import trimesh
from PIL import Image

from infra.welding.cad import cad_path

MODEL = Path(cad_path.__file__).with_name("small3.stl")


@pytest.fixture
def output(tmp_path):
    return tmp_path / "outputs"


def test_generates_image_and_csv(output):
    response = cad_path.generate_cad_welding_path(str(MODEL), output_dir=output)
    assert response["seam_count"] == 8
    with Path(response["csv_path"]).open() as source:
        rows = list(csv.DictReader(source))
    assert len(rows) == response["point_count"]
    assert {row["Stage"] for row in rows} == {"AIR_MOVE", "APPROACH", "WELDING", "RETRACT", "RETURN_HOME"}
    for row in (rows[0], rows[-1]):
        assert [float(row[f"{axis}(mm)"]) for axis in "XYZ"] == [0, 0, 0]
    assert np.isfinite([[float(value) for key, value in row.items() if key != "Stage"] for row in rows]).all()
    assert Path(response["image_path"]).parent == output
    with Image.open(response["image_path"]) as image:
        assert image.format == "PNG" and image.width > 1000 and image.height > 1000
        assert np.asarray(image).std() > 10
    assert response["inline_artifact_arguments"]["image"]["file_path"] == response["image_path"]


def test_missing_model(output):
    with pytest.raises(ValueError, match="模型文件不存在"):
        cad_path.generate_cad_welding_path("/missing/model.stl", output_dir=output)


@pytest.mark.parametrize("arguments", [
    {"min_length_threshold": 0}, {"safe_clearance": -1},
    {"approach_dist": float("nan")}, {"home_pos": [1, 2]},
    {"rotation_x_deg": float("inf")}, {"max_iter": 0}, {"seed": -1},
])
def test_invalid_parameters_rejected_before_writing(output, arguments):
    with pytest.raises(ValueError):
        cad_path.generate_cad_welding_path(str(MODEL), **arguments, output_dir=output)
    assert not output.exists()


def test_no_seams_rejected(output):
    with pytest.raises(ValueError, match="未提取"):
        cad_path.generate_cad_welding_path(str(MODEL), min_length_threshold=10000, output_dir=output)
    assert not output.exists()


def test_planning_failure_does_not_generate_forced_straight_path(output, monkeypatch):
    monkeypatch.setattr(cad_path.RRTStar3D, "plan", lambda self: None)
    with pytest.raises(ValueError, match="避障规划失败"):
        cad_path.generate_cad_welding_path(str(MODEL), output_dir=output)
    assert not output.exists()


def test_seed_reproducible_and_mission_segments_connected():
    mesh = trimesh.load(MODEL, force="mesh")
    mesh.fix_normals()
    seams = cad_path.generate_welding_trajectory_from_mesh(mesh)
    first = cad_path.plan_full_mission(mesh, seams, [180, -180, 180], 60, 6)
    second = cad_path.plan_full_mission(mesh, seams, [180, -180, 180], 60, 6)
    for a, b in zip(first, second):
        np.testing.assert_array_equal(a["path"], b["path"])
    for a, b in zip(first[:-1], first[1:]):
        np.testing.assert_allclose(a["path"][-1], b["path"][0])
