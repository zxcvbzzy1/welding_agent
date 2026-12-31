"""单条焊缝执行和机械臂运动，使用离线的假 SDK，不连接设备。"""
import copy
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from types import ModuleType, SimpleNamespace

import numpy as np
import pytest

from infra.welding.point_cloud import pipeline
from infra.welding.point_cloud.motion import execute_seam, load_seam
from infra.welding.point_cloud.synthetic import fixture_cloud
from infra.welding.robot_arm import RobotMotionTool

ROBOT_IP = "192.168.58.2"


@pytest.fixture
def sdk(monkeypatch):
    """Exercise the existing FairinoLinearMotion.connect with an offline SDK."""
    def forbidden(ip):
        pytest.fail("this operation must not connect")

    driver = SimpleNamespace(RPC=forbidden)
    module = ModuleType("fairino")
    module.Robot = driver
    monkeypatch.setitem(sys.modules, "fairino", module)
    return driver


@pytest.fixture(scope="module")
def trajectory(tmp_path_factory):
    root = tmp_path_factory.mktemp("robot-seam")
    points, _, viewpoint, _ = fixture_cloud()
    source = root / "cloud.xyz"
    np.savetxt(source, points)
    result = pipeline.extract_weld_seams(str(source), "three_plane", "robot_base", camera_position_base=viewpoint,
                                         output_dir=root / "outputs")
    return Path(result["trajectory_path"])


class FakeRobot:
    def __init__(self, approach, *, tool=3, user=0, fail_at=None, close_error=False):
        self.pose = list(approach)
        self.tool, self.user = tool, user
        self.calls = []
        self.closed = 0
        self.fail_at = fail_at
        self.close_error = close_error

    def GetActualTCPNum(self):
        return 0, self.tool

    def GetActualWObjNum(self):
        return 0, self.user

    def GetActualTCPPose(self, flag=1):
        return 0, self.pose

    def MoveL(self, **kwargs):
        self.calls.append(copy.deepcopy(kwargs))
        if len(self.calls) == self.fail_at:
            return 42
        self.pose = kwargs["desc_pos"]
        return 0

    def CloseRPC(self):
        self.closed += 1
        if self.close_error:
            raise RuntimeError("close failed")


def fake_for(trajectory, **options):
    _, _, waypoints = load_seam(trajectory, "L1")
    return FakeRobot(waypoints[0]["pose"], **options), waypoints


def test_dry_run_never_connects(trajectory, sdk):
    response = execute_seam(trajectory, "L1", 3)
    assert response["success"] is True
    assert response["dry_run"] is True
    assert response["completed_count"] == 0
    assert response["waypoints"][0]["stage"] == "APPROACH"


def test_one_connection_in_order_and_release(trajectory, sdk):
    fake, waypoints = fake_for(trajectory)
    connections = []

    def connect(ip):
        connections.append(ip)
        return fake

    sdk.RPC = connect
    response = execute_seam(trajectory, "L1", 3, dry_run=False)
    assert response["success"], response
    assert response["completed_count"] == len(waypoints) - 1
    assert connections == ["192.168.58.2"]
    assert fake.closed == 1
    for call, point in zip(fake.calls, waypoints[1:]):
        np.testing.assert_array_equal(call["desc_pos"], point["pose"])
        assert {key: call[key] for key in ("tool", "user", "vel", "blendR")} == {
            "tool": 3, "user": 0, "vel": 5.0, "blendR": -1.0}


@pytest.mark.parametrize("problem", ["tool", "user", "position", "angle", "read_error", "nan_pose"])
def test_preflight_failure_sends_no_motion(trajectory, problem, sdk):
    fake, _ = fake_for(trajectory)
    if problem == "tool":
        fake.tool = 4
    elif problem == "user":
        fake.user = 1
    elif problem == "position":
        fake.pose[0] += 2.01
    elif problem == "angle":
        fake.pose[3] += 2.01
    elif problem == "read_error":
        fake.GetActualTCPNum = lambda: (7, None)
    else:
        fake.pose[0] = float("nan")
    sdk.RPC = lambda ip: fake
    response = execute_seam(trajectory, "L1", 3, dry_run=False)
    assert response["success"] is False
    assert response["failed_stage"] == "PREFLIGHT"
    assert response["completed_count"] == 0
    assert not fake.calls
    assert fake.closed == 1


def test_euler_wrap_uses_rotation_distance(trajectory, sdk):
    fake, _ = fake_for(trajectory)
    fake.pose[5] += 360
    sdk.RPC = lambda ip: fake
    response = execute_seam(trajectory, "L1", 3, dry_run=False)
    assert response["success"] is True
    assert response["start_angle_error_deg"] < 1e-8


def test_sdk_failure_stops_and_reports_progress(trajectory, sdk):
    fake, _ = fake_for(trajectory, fail_at=3)
    sdk.RPC = lambda ip: fake
    response = execute_seam(trajectory, "L1", 3, dry_run=False)
    assert response["success"] is False
    assert len(fake.calls) == 3
    assert response["completed_count"] == 2
    assert response["failed_point_index"] == 3
    assert response["failed_stage"] == "WELDING"
    assert "42" in response["sdk_error"]
    assert fake.closed == 1


def test_connection_and_close_failure_reported(trajectory, sdk):
    def broken(ip):
        raise RuntimeError("no controller")

    sdk.RPC = broken
    response = execute_seam(trajectory, "L1", 3, dry_run=False)
    assert not response["success"]
    assert "no controller" in response["sdk_error"]
    fake, _ = fake_for(trajectory, close_error=True)
    sdk.RPC = lambda ip: fake
    response = execute_seam(trajectory, "L1", 3, dry_run=False)
    assert not response["success"]
    assert response["failed_stage"] == "CLOSE_RPC"
    assert fake.closed == 1


@pytest.mark.parametrize("options", [{"tool_id": 0}, {"tool_id": 15}, {"tool_id": True},
                                     {"vel": 0}, {"vel": 101}, {"vel": float("inf")}, {"dry_run": "false"}])
def test_bad_motion_parameters_never_connect(trajectory, options, sdk):
    with pytest.raises(ValueError):
        execute_seam(trajectory, "L1", **{"tool_id": 3, **options})


@pytest.mark.parametrize("problem", ["frame", "unit", "version", "nan", "stage", "duplicates", "missing",
                                     "unavailable", "jump", "approach", "mismatch", "correction", "orientation_spike"])
def test_corrupt_trajectories_never_connect(tmp_path, trajectory, problem, sdk):
    document = json.loads(trajectory.read_text())
    seam = document["seams"][0]
    if problem == "frame":
        document["frame"] = "camera"
    elif problem == "unit":
        document["units"]["position"] = "m"
    elif problem == "version":
        document["schema_version"] = 99
    elif problem == "nan":
        seam["waypoints"][1]["pose"][0] = float("nan")
    elif problem == "stage":
        seam["waypoints"][1]["stage"] = "AIR_MOVE"
    elif problem == "duplicates":
        document["seams"].append(copy.deepcopy(seam))
    elif problem == "missing":
        document["seams"] = []
    elif problem == "unavailable":
        seam["executable"] = False
    elif problem == "jump":
        seam["waypoints"][3]["pose"][0] += 50
        seam["poses"][2][0] += 50
    elif problem == "approach":
        seam["waypoints"][0]["pose"][0] += 30
        seam["approach_pose"][0] += 30
    elif problem == "correction":
        document["parameters"]["tcp_rotation_offset_deg"] = [0, 90, 0]
    elif problem == "orientation_spike":
        seam["waypoints"][3]["pose"][3] += 90
        seam["poses"][2][3] += 90
    else:
        seam["poses"][0][0] += 1
    source = tmp_path / "bad.json"
    source.write_text(json.dumps(document))

    with pytest.raises(ValueError):
        execute_seam(source, "L1", 3, dry_run=False)


def test_single_point_and_seam_motion_share_lock(trajectory, sdk):
    fake, _ = fake_for(trajectory)
    entered, release, second_requested, second_connected = Event(), Event(), Event(), Event()
    def first_connect(ip):
        entered.set()
        assert release.wait(timeout=5)
        return fake

    def second_connect(ip):
        second_connected.set()
        return fake

    def single_move():
        second_requested.set()
        RobotMotionTool(ROBOT_IP).move_to([0, 0, 0, 0, 0, 0])

    sdk.RPC = first_connect
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(execute_seam, trajectory, "L1", 3, dry_run=False)
        assert entered.wait(timeout=5)
        sdk.RPC = second_connect
        second = pool.submit(single_move)
        assert second_requested.wait(timeout=5)
        assert not second_connected.wait(timeout=0.1)
        release.set()
        assert first.result(timeout=5)["success"]
        second.result(timeout=5)
    assert second_connected.is_set()


def test_old_single_point_interfaces_and_finite_validation(sdk):
    fake = FakeRobot([1, 2, 3, 4, 5, 6], tool=0)
    sdk.RPC = lambda ip: fake
    response = RobotMotionTool(ROBOT_IP).move_by([1, 1, 1, 0, 0, 0])
    assert response["reached_pose"] == [2, 3, 4, 4, 5, 6]
    assert fake.calls[0]["tool"] == 0
    for pose in ([0] * 5, [0, 0, 0, 0, 0, float("nan")]):
        with pytest.raises(ValueError):
            RobotMotionTool(ROBOT_IP).move_to(pose)
