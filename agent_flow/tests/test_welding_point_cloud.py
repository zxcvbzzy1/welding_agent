"""点云焊缝提取的离线算法和轨迹格式。"""
import csv
import json
from pathlib import Path
from uuid import uuid4

import numpy as np
import pytest
from PIL import Image
from scipy.spatial.transform import Rotation

from infra.welding.point_cloud import pipeline
from infra.welding.point_cloud.geometry import fit_planes
from infra.welding.point_cloud.io import prepare_cloud, read_point_cloud, rigid_transform
from infra.welding.point_cloud.motion import load_seam
from infra.welding.point_cloud.synthetic import fixture_cloud


@pytest.fixture
def output_root(tmp_path):
    return tmp_path / "outputs"


def two_faces(angle=90, gap=False, separate=False):
    t, r = np.meshgrid(np.arange(61.), np.arange(31.))
    first = np.c_[r.ravel(), t.ravel(), np.zeros(t.size)]
    theta = np.deg2rad(angle)
    second = np.c_[r.ravel() * np.cos(theta), t.ravel(), r.ravel() * np.sin(theta)]
    if separate:
        first = first[first[:, 0] >= 12]
        second = second[r.ravel() >= 12]
    points = np.vstack((first, second))
    if gap:
        points = points[(points[:, 1] < 24) | (points[:, 1] > 36)]
    return points


def extract(tmp_path, points, **kwargs):
    path = tmp_path / "cloud.xyz"
    np.savetxt(path, points)
    output = tmp_path / "outputs" / uuid4().hex
    result = pipeline.extract_weld_seams(str(path), **{"input_frame": "robot_base", "output_dir": output, **kwargs})
    return result, json.loads(Path(result["trajectory_path"]).read_text())


@pytest.mark.parametrize("angle", [35, 60, 90, 120, 150])
@pytest.mark.parametrize("tilted", [False, True])
def test_arbitrary_dihedral_and_rigid_transform(tmp_path, output_root, angle, tilted):
    points = two_faces(angle)
    rotation = Rotation.from_euler("xyz", [34, -27, 18], degrees=True).as_matrix() if tilted else np.eye(3)
    offset = np.array([200, -150, 70])
    rng = np.random.default_rng(20)
    points += rng.normal(0, .08, points.shape)
    points = points @ rotation.T + offset
    result, document = extract(tmp_path, points, voxel_size_mm=0, plane_distance_threshold_mm=.5)
    assert len(document["planes"]) == 2
    assert result["seam_count"] == 1
    seam = document["seams"][0]
    actual = (np.array([seam["start"], seam["end"]]) - offset) @ rotation
    actual = actual[np.argsort(actual[:, 1])]
    np.testing.assert_allclose(actual, [[0, 0, 0], [0, 60, 0]], atol=.6)
    assert not seam["executable"]  # Geometry is valid without a scanning viewpoint.
    assert "相机位置" in seam["quality"]["orientation_error"]
    with pytest.raises(ValueError, match="姿态不可用"):
        load_seam(result["trajectory_path"], seam["id"])


def test_support_gaps_split_instead_of_bridge(tmp_path, output_root):
    result, document = extract(tmp_path, two_faces(gap=True))
    assert result["seam_count"] == 2
    for seam in document["seams"]:
        assert seam["end"][1] <= 24 or seam["start"][1] >= 36


def test_unmeasured_intersections_and_parallel_planes(tmp_path, output_root):
    result, _ = extract(tmp_path, two_faces(separate=True))
    assert result["seam_count"] == 0
    assert result["intersection_quality"]["reason"]
    t, r = np.meshgrid(np.arange(61.), np.arange(31.))
    points = np.c_[r.ravel(), t.ravel(), np.zeros(t.size)]
    result, _ = extract(tmp_path, np.vstack((points, points + [0, 0, 20])))
    assert result["seam_count"] == 0


def test_multi_plane_poses_artifacts_and_legacy_aliases(tmp_path, output_root):
    points, _, view, _ = fixture_cloud(noise_mm=.1, outliers=True)
    rotation = Rotation.from_euler("xyz", [28, 37, -11], degrees=True).as_matrix()
    result, document = extract(tmp_path, points @ rotation.T, camera_position_base=view @ rotation.T)
    assert len(document["planes"]) == 3
    assert result["seam_count"] == 3
    assert result["executable_seam_count"] == 3, result["seams"]
    for seam in document["seams"]:
        load_seam(result["trajectory_path"], seam["id"])
        matrices = Rotation.from_euler("xyz", np.array(seam["poses"])[:, 3:], degrees=True).as_matrix()
        np.testing.assert_allclose(np.linalg.det(matrices), 1, atol=1e-8)
    with open(result["csv_path"]) as stream:
        assert len(list(csv.DictReader(stream))) == result["point_count"]
    with Image.open(result["image_path"]) as image:
        assert image.size == (1600, 1280)
    alias, alias_doc = extract(tmp_path, points @ rotation.T, model_type="h_section", h_width_mm=999)
    assert alias["warnings"]
    assert alias_doc["model_type"] == "auto"
    assert alias["seam_count"] == result["seam_count"]


def test_units_camera_and_tcp_correction(tmp_path, output_root):
    points = two_faces()
    viewpoint = np.array([100., 100, 100])
    first, doc1 = extract(tmp_path, points, camera_position_base=viewpoint)
    transform = np.eye(4)
    transform[:3, :3] = Rotation.from_euler("xyz", [12, -20, 31], degrees=True).as_matrix()
    transform[:3, 3] = viewpoint
    source = tmp_path / "camera.xyz"
    np.savetxt(source, ((points - viewpoint) @ transform[:3, :3]) / 1000)
    second = pipeline.extract_weld_seams(str(source), input_frame="camera", unit="m", camera_to_base=transform, tcp_rotation_offset_deg=[0, 0, 25],
                                         output_dir=output_root / "camera")
    doc2 = json.loads(Path(second["trajectory_path"]).read_text())
    assert first["executable_seam_count"] == second["executable_seam_count"] == 1
    a, b = doc1["seams"][0], doc2["seams"][0]
    np.testing.assert_allclose([a["start"], a["end"]], [b["start"], b["end"]], atol=.5)
    ra = Rotation.from_euler("xyz", a["poses"][0][3:], degrees=True).as_matrix()
    rb = Rotation.from_euler("xyz", b["poses"][0][3:], degrees=True).as_matrix()
    np.testing.assert_allclose(rb, ra @ Rotation.from_euler("xyz", [0, 0, 25], degrees=True).as_matrix(), atol=.02)
    load_seam(second["trajectory_path"], "L1")


def test_pose_failure_preserves_geometry(tmp_path, output_root):
    result, document = extract(tmp_path, two_faces(), camera_position_base=[100, 100, 100], posture_width_mm=.1)
    assert result["seam_count"] == 1
    assert result["executable_seam_count"] == 0
    assert document["seams"][0]["quality"]["orientation_error"]


@pytest.mark.parametrize("options", [{"model_type": "other"}, {"max_planes": 0}, {"max_gap_mm": -1},
    {"sample_step_mm": 0}, {"seed": -1}, {"ransac_iterations": 0}, {"min_seam_length_mm": 2},
    {"voxel_size_mm": float("nan")}, {"input_frame": "camera"}, {"unit": "cm"}])
def test_invalid_arguments_do_not_write(tmp_path, output_root, options):
    with pytest.raises(ValueError):
        extract(tmp_path, two_faces(), **options)
    assert not output_root.exists()


@pytest.mark.parametrize("matrix", [np.diag([2, 1, 1, 1]), np.diag([-1, 1, 1, 1]), np.zeros((4, 4)), np.eye(3)])
def test_invalid_rigid_matrices(matrix):
    with pytest.raises(ValueError):
        rigid_transform(matrix)


def test_input_order_and_seed_stable():
    points = two_faces() + np.random.default_rng(4).normal(0, .1, (3782, 3))
    clouds = [prepare_cloud(p, "mm", "robot_base", None, None, 1)[1] for p in (points, points[::-1])]
    np.testing.assert_array_equal(*clouds)
    first, second = [fit_planes(c) for c in clouds]
    assert len(first) == len(second)
    for a, b in zip(first, second):
        np.testing.assert_array_equal(a.normal, b.normal)


@pytest.mark.parametrize("extension,binary", [("ply", False), ("ply", True), ("pcd", False), ("pcd", True), ("xyz", False)])
def test_cloud_formats(tmp_path, extension, binary):
    expected = np.array([[1, 2, 3], [4, 5, 6], [7, 8, 9]], dtype=float)
    source = tmp_path / f"cloud.{extension}"
    if extension == "ply":
        header = ("ply\nformat " + ("binary_little_endian" if binary else "ascii")
                  + " 1.0\nelement vertex 3\nproperty float x\nproperty float y\nproperty float z\nproperty uchar red\nend_header\n")
        if binary:
            rows = np.empty(3, dtype=[("x", "<f4"), ("y", "<f4"), ("z", "<f4"), ("red", "u1")])
            for i, axis in enumerate("xyz"):
                rows[axis] = expected[:, i]
            rows["red"] = 255
            source.write_bytes(header.encode() + rows.tobytes())
        else:
            source.write_text(header + "1 2 3 255\n4 5 6 255\n7 8 9 255\n")
    elif extension == "pcd":
        # Extra fields and arbitrary XYZ ordering must not alter coordinates.
        header = ("VERSION .7\nFIELDS intensity z x y\nSIZE 4 4 4 4\nTYPE F F F F\nCOUNT 1 1 1 1\n"
                  "WIDTH 3\nHEIGHT 1\nPOINTS 3\nDATA " + ("binary" if binary else "ascii") + "\n")
        rows = np.column_stack((np.ones(3), expected[:, [2, 0, 1]]))
        if binary:
            source.write_bytes(header.encode() + rows.astype("<f4").tobytes())
        else:
            source.write_text(header + "\n".join(" ".join(map(str, row)) for row in rows))
    else:
        np.savetxt(source, expected)
    np.testing.assert_allclose(read_point_cloud(source), expected)


def test_corrupt_and_compressed_pcd_rejected(tmp_path):
    source = tmp_path / "cloud.pcd"
    header = "FIELDS x y z\nSIZE 4 4 4\nTYPE F F F\nWIDTH 3\nPOINTS 3\nDATA "
    for mode, data in (("binary_compressed", b""), ("binary", b"123"), ("ascii", b"1 2 3\n")):
        source.write_bytes((header + mode + "\n").encode() + data)
        with pytest.raises(ValueError):
            read_point_cloud(source)
