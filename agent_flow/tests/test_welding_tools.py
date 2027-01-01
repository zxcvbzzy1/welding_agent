"""焊接工具接入智能体以后的行为：强制确认、产物卡片、归属和取消。需要临时的 MongoDB 和 Redis。"""
from __future__ import annotations

import asyncio
import base64
import copy
import hashlib
import json
import sys
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import ModuleType, SimpleNamespace

import grpc
import httpx
import pytest

# 测试环境在 conftest.py 里，没有随仓库提交时跳过。
pytest.importorskip("conftest")
from conftest import OWNER, Turn  # noqa: E402

from bootstrap.agent_runner import ToolCallMode  # noqa: E402
from bootstrap.settings import Settings  # noqa: E402
from gen.agentflow.v1 import welding_pb2 as pb  # noqa: E402
from gen.agentflow.v1 import welding_pb2_grpc  # noqa: E402
from infra.welding.cad import cad_path  # noqa: E402
from rpc.server import RpcServer  # noqa: E402

TOKEN = "t" * 40
PLY = (b"ply\nformat ascii 1.0\nelement vertex 2\nproperty float x\nproperty float y\nproperty float z\nend_header\n"
       b"0 0 0\n1 1 1\n")
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")
SIMULATION = "a" * 32
MOTIONS = [("robot_move_to", {"target_pose": [1, 2, 3, 4, 5, 6]}), ("robot_move_by", {"delta_pose": [1, 0, 0, 0, 0, 0]})]


class WeldServer(BaseHTTPRequestHandler):
    """焊接计算服务：上传、任务、产物和仿真。blocked 为真时任务一直不结束。"""

    requests: list = []
    blocked = False

    def _reply(self, body, status=200):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.requests.append(("POST", self.path, body))
        if self.path == "/api/v1/files":
            self._reply({"file_id": "f1", "file_path": "/server/input"})
        elif self.path.endswith("/cancel"):
            self._reply({"status": "cancelled"})
        else:
            self._reply({"job_id": "sim" if "simulations" in self.path else "extract", "status": "running"})

    def do_GET(self):
        self.requests.append(("GET", self.path, b""))
        if self.path == f"/api/v1/simulations/{SIMULATION}":
            self._reply({"simulation_id": SIMULATION, "run_id": "r", "summary": {"seams": 1}, "tcp_calibrated": False})
        elif "/files/" in self.path:
            self._reply(PNG if self.path.endswith("image") else b"{}")
        elif self.blocked:
            self._reply({"job_id": "x", "status": "running"})
        elif self.path.endswith("/sim"):
            self._reply({"job_id": "sim", "status": "succeeded", "result": {"simulation_id": SIMULATION}})
        else:
            self._reply({"job_id": "extract", "status": "succeeded", "result": {
                "seam_count": 1, "inline_artifact_arguments": {"artifact_type": "image", "image": {"file_path": "/server/x.png"}}}})

    def do_DELETE(self):
        self.requests.append(("DELETE", self.path, b""))
        self.send_response(204)
        self.end_headers()

    def log_message(self, *_):
        pass


@pytest.fixture
def weld():
    handler = type("Handler", (WeldServer,), {"requests": [], "blocked": False})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield handler, f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


@pytest.fixture
def mode():
    return ToolCallMode.NATIVE


@pytest.fixture
def robot(monkeypatch):
    """离线的 FAIRINO SDK，记录每次运动。"""
    class Robot:
        def __init__(self):
            self.calls, self.connections = [], 0

        def GetActualTCPPose(self, flag=1):
            return 0, [0, 0, 0, 0, 0, 0]

        def MoveL(self, **values):
            self.calls.append(copy.deepcopy(values["desc_pos"]))
            return 0

        def CloseRPC(self):
            pass

    item = Robot()

    def connect(ip):
        item.connections += 1
        return item
    module = ModuleType("fairino")
    module.Robot = SimpleNamespace(RPC=connect)
    monkeypatch.setitem(sys.modules, "fairino", module)
    return item


@pytest.fixture
def service(flow, weld):
    """让已经创建好的容器使用本机的假计算服务。"""
    flow.container.welding.planner._service.url = weld[1]
    return weld[0]


def script(flow, *turns):
    """依次返回这些工具调用，最后结束。"""
    left = [Turn(tools=[turn]) for turn in turns]
    flow.model.reply = lambda request: left.pop(0) if left else Turn("完成")


async def respond(flow, run_id, name):
    return next(event["payload"] for event in await flow.events(run_id)
                if event["name"] in {"tool.succeeded", "tool.failed"} and event["payload"]["tool_name"] == name)


async def reference(flow, run_id, name, kind):
    """工具结果里的引用和产物的编号一致，智能体才能把卡片放进回答。"""
    ref = next(event["payload"]["ref"] for event in await flow.events(run_id) if event["name"] == f"artifacts.{kind}")
    return (await respond(flow, run_id, name))["respond"]["reference"] == f"{{{{artifact:{ref}}}}}"


async def artifact(flow, run_id, kind):
    return next(event["payload"]["artifact"] for event in await flow.events(run_id) if event["name"] == f"artifacts.{kind}")


# ── 真实运动 ─────────────────────────────────────────────────────

@pytest.mark.parametrize("tool,arguments", MOTIONS)
async def test_motion_is_confirmed_every_time_under_full_access(flow, robot, tool, arguments):
    conversation = uuid.uuid4().hex
    await flow.services.permissions.update(conversation, full_access=True)
    script(flow, (tool, arguments), (tool, arguments))
    run_id = await flow.start(memory_scope={"user_id": OWNER, "conversation_id": conversation})
    for moved in range(2):
        item = await flow.confirmation(run_id)
        assert item["tool_name"] == tool and item["permissions"] == [] and len(robot.calls) == moved
        with pytest.raises(ValueError, match="不能在会话里记住"):
            await flow.services.permissions.approve(run_id, item["confirmation_id"])
        # 等待时再次打开完全访问也不会自动通过。
        await flow.services.permissions.update(conversation, full_access=True, run_id=run_id)
        assert await flow.services.confirmations.list_pending(run_id) and len(robot.calls) == moved
        await flow.services.confirmations.resolve(run_id, item["confirmation_id"], approved=True, reason="")
    assert (await flow.wait(run_id))["status"] == "finished"
    assert len(robot.calls) == 2


@pytest.mark.parametrize("tool", ["robot_move_to", "robot_move_by", "robot_move_seam"])
async def test_motion_cannot_be_whitelisted(flow, tool):
    with pytest.raises(ValueError):
        await flow.services.permissions.update("c", tools={tool: "allow"})


async def test_whitelist_saved_elsewhere_is_ignored(flow, robot):
    """直接写进数据库的白名单也不能跳过确认。"""
    flow.container.permissions._repository.update("c", True, {"robot_move_to": "allow"})
    script(flow, MOTIONS[0])
    run_id = await flow.start(memory_scope={"user_id": OWNER, "conversation_id": "c"})
    item = await flow.confirmation(run_id)
    await flow.services.confirmations.resolve(run_id, item["confirmation_id"], approved=False, reason="不安全")
    await flow.wait(run_id)
    assert not robot.connections
    assert (await respond(flow, run_id, "robot_move_to"))["respond"] == "不安全"


async def test_motion_is_confirmed_without_conversation(flow, robot):
    script(flow, MOTIONS[0])
    run_id = await flow.start()
    item = await flow.confirmation(run_id)
    assert not robot.connections
    await flow.services.confirmations.resolve(run_id, item["confirmation_id"], approved=True, reason="")
    await flow.wait(run_id)
    assert robot.calls == [[1, 2, 3, 4, 5, 6]]


async def test_pose_and_dry_run_need_no_confirmation(flow, robot):
    """离线预览轨迹有误时由执行报告，不弹出确认。"""
    script(flow, ("robot_get_current_pose", {}), ("robot_move_seam", {"trajectory_path": "none.json", "seam_id": "L1", "tool_id": 3}))
    result = await flow.run()
    assert result["status"] == "finished"
    assert (await respond(flow, result["run_id"], "robot_get_current_pose"))["success"]
    assert "轨迹文件不存在" in (await respond(flow, result["run_id"], "robot_move_seam"))["respond"]
    assert not [name for name in await flow.names(result["run_id"]) if "confirm" in name] and not robot.calls


@pytest.mark.parametrize("dry_run", [False, "true", 0, None])
async def test_seam_motion_is_confirmed(flow, robot, dry_run):
    await flow.services.permissions.update("c", full_access=True)
    script(flow, ("robot_move_seam", {"trajectory_path": "none.json", "seam_id": "L1", "tool_id": 3, "dry_run": dry_run}))
    run_id = await flow.start(memory_scope={"user_id": OWNER, "conversation_id": "c"})
    item = await flow.confirmation(run_id)
    await flow.services.confirmations.resolve(run_id, item["confirmation_id"], approved=False, reason="")
    await flow.wait(run_id)
    assert not robot.connections


# ── 产物 ─────────────────────────────────────────────────────────

async def test_cad_path_is_saved_in_workspace_and_shown(flow):
    model = Path(cad_path.__file__).with_name("small3.stl")
    (flow.root / "part.stl").write_bytes(model.read_bytes())
    script(flow, ("cad_welding_path", {"model_path": "part.stl"}))
    result = await flow.run()
    response = (await respond(flow, result["run_id"], "cad_welding_path"))["respond"]
    assert Path(response["csv_path"]).is_relative_to(flow.root / "welding" / "cad")
    script(flow, ("inline_artifact", response["inline_artifact_arguments"]))
    shown = await flow.run()
    image = await artifact(flow, shown["run_id"], "image")
    assert base64.b64decode(image["url"].split(",", 1)[1]) == Path(response["image_path"]).read_bytes()
    # 图片内容只放在产物里，不返回给模型。
    assert "base64" not in json.dumps((await respond(flow, shown["run_id"], "inline_artifact"))["respond"])


async def test_extract_and_simulate_through_service(flow, service):
    (flow.root / "cloud.ply").write_bytes(PLY)
    script(flow, ("point_cloud_weld_seams", {"point_cloud_path": "cloud.ply", "input_frame": "robot_base"}),
           ("robot_simulate_trajectory", {"trajectory_path": "/server/trajectory.json"}))
    result = await flow.run()
    response = (await respond(flow, result["run_id"], "point_cloud_weld_seams"))["respond"]
    assert Path(response["image_path"]).read_bytes() == PNG
    assert Path(response["trajectory_path"]).is_relative_to(flow.root / "welding" / "point_cloud")
    assert response["inline_artifact_arguments"]["image"]["file_path"] == response["image_path"]
    submitted = {path: json.loads(body) for method, path, body in service.requests if method == "POST" and body.startswith(b"{")}
    assert submitted["/api/v1/extractions/point-cloud"]["point_cloud_path"] == "/server/input"
    assert submitted["/api/v1/simulations"] == {
        "trajectory_path": "/server/trajectory.json", "run_id": result["run_id"], "speed_mm_s": 20}
    assert ("DELETE", "/api/v1/files/f1", b"") in service.requests
    card = await artifact(flow, result["run_id"], "robot_simulation")
    assert card["url"] == f"/api/im/robot-simulations/{SIMULATION}" and card["summary"] == {"seams": 1}
    assert await reference(flow, result["run_id"], "robot_simulate_trajectory", "robot_simulation")


async def test_cancelling_run_cancels_service_job(flow, service):
    service.blocked = True
    script(flow, ("robot_simulate_trajectory", {"trajectory_path": "/server/trajectory.json"}))
    run_id = await flow.start()
    while not any(method == "GET" for method, *_ in service.requests):
        await asyncio.sleep(0.02)
    await flow.services.runs.cancel(run_id)
    assert (await flow.wait(run_id))["status"] == "cancelled"
    for _ in range(100):
        if any(path.endswith("/cancel") for _, path, _ in service.requests):
            return
        await asyncio.sleep(0.02)
    pytest.fail("没有取消计算任务")


async def test_point_cloud_sources(flow, tmp_path):
    (flow.root / "cloud.ply").write_bytes(PLY)
    outside = tmp_path / "outside.ply"
    outside.write_bytes(PLY)
    (flow.root / "link.ply").symlink_to(outside)
    (flow.root / "bad.ply").write_bytes(b"not a ply")
    file_id = str(uuid.uuid4())
    accepted = {"file_path": "cloud.ply"}, {"file_id": file_id}, {"url": "http://camera.test/a.ply"}
    for source in accepted:
        script(flow, ("inline_artifact", {"artifact_type": "point_cloud", "point_cloud": source}))
        run = await flow.run()
        card = await artifact(flow, run["run_id"], "point_cloud")
        assert card["url"] == {"file_id": f"/api/im/files/{file_id}/download", "url": "http://camera.test/a.ply",
                               "file_path": f"/api/im/point-clouds/{card.get('point_cloud_id')}"}[next(iter(source))]
    for source in ({"file_path": str(outside)}, {"file_path": "link.ply"}, {"file_path": "bad.ply"}, {"file_id": "x"},
                   {"url": "file:///etc/passwd"}, {"file_id": file_id, "url": "http://a.test"}, {}):
        script(flow, ("inline_artifact", {"artifact_type": "point_cloud", "point_cloud": source}))
        run = await flow.run()
        assert not (await respond(flow, run["run_id"], "inline_artifact"))["success"], source


async def test_image_must_be_in_workspace(flow, tmp_path):
    (tmp_path / "a.png").write_bytes(PNG)
    (flow.root / "link.png").symlink_to(tmp_path / "a.png")
    (flow.root / "a.txt").write_text("x")
    for path in (str(tmp_path / "a.png"), "link.png", "missing.png", "a.txt"):
        script(flow, ("inline_artifact", {"artifact_type": "image", "image": {"file_path": path}}))
        run = await flow.run()
        assert not (await respond(flow, run["run_id"], "inline_artifact"))["success"], path


async def test_camera_capture_shows_card(flow):
    def handle(request):
        if request.url.path.endswith("/current"):
            return httpx.Response(200, json={"serial_number": "1"})
        return httpx.Response(200, json={"capture_id": "c", "captured_at": "t", "files": {"point_cloud": "a/b.ply"},
                                         "point_cloud": {"saved_points": 20}})
    flow.container.welding.camera._transport = httpx.MockTransport(handle)
    script(flow, ("camera_capture_point_cloud", {}))
    run = await flow.run()
    card = await artifact(flow, run["run_id"], "point_cloud")
    assert card["point_count"] == 20 and card["url"].endswith("/api/v1/files/a/b.ply") and card["source_label"] == "b.ply"
    assert await reference(flow, run["run_id"], "camera_capture_point_cloud", "point_cloud")


# ── 读取卡片的内容 ───────────────────────────────────────────────

async def test_downloads_are_private_and_survive_workspace(flow, service):
    (flow.root / "cloud.ply").write_bytes(PLY)
    script(flow, ("inline_artifact", {"artifact_type": "point_cloud", "point_cloud": {"file_path": "cloud.ply"}}),
           ("robot_simulate_trajectory", {"trajectory_path": "/server/trajectory.json"}))
    run = await flow.run()
    cloud = (await artifact(flow, run["run_id"], "point_cloud"))["point_cloud_id"]
    flow.services.workspaces.delete(flow.workspace["workspace_id"], OWNER)
    server = RpcServer(flow.container.services(), token=TOKEN, listen="127.0.0.1:0")
    await server.start()
    async with grpc.aio.insecure_channel(f"127.0.0.1:{server.port}") as channel:
        stub = welding_pb2_grpc.WeldingServiceStub(channel)

        async def read(method, request):
            items = [item async for item in method(request, metadata=(("authorization", f"Bearer {TOKEN}"),), timeout=10)]
            data = b"".join(item.chunk for item in items[1:-1])
            assert hashlib.sha256(data).hexdigest() == items[-1].sha256
            return items[0].name, data
        assert await read(stub.DownloadPointCloud, pb.DownloadPointCloudRequest(owner_id=OWNER, point_cloud_id=cloud)) \
            == ("cloud.ply", PLY)
        name, data = await read(stub.DownloadRobotSimulation, pb.DownloadRobotSimulationRequest(
            owner_id=OWNER, simulation_id=SIMULATION))
        assert name == f"{SIMULATION}.json" and json.loads(data)["simulation_id"] == SIMULATION
        for owner, identity in (("other", None), ("", None), (OWNER, "b" * 32), (OWNER, "../../x")):
            for method, request in (
                    (stub.DownloadPointCloud, pb.DownloadPointCloudRequest(owner_id=owner, point_cloud_id=identity or cloud)),
                    (stub.DownloadRobotSimulation, pb.DownloadRobotSimulationRequest(owner_id=owner, simulation_id=identity or SIMULATION))):
                with pytest.raises(grpc.aio.AioRpcError) as failure:
                    await read(method, request)
                assert failure.value.code() == grpc.StatusCode.NOT_FOUND
    await server.stop()


def test_settings_have_defaults_and_reject_unknown_fields(settings):
    assert settings.welding.robot.ip == "192.168.58.2" and settings.welding.camera.base_url
    with pytest.raises(ValueError):
        Settings.model_validate({**settings.model_dump(), "welding": {"auto_confirm": "approve"}})
