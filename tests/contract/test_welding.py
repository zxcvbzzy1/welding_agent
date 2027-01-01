"""焊接工具：点云和仿真的卡片、归属，以及机械臂真实运动的确认。用例只拒绝运动，不会控制机械臂。"""
from __future__ import annotations

import base64
import io
import struct
import zipfile

import pytest
from client import API, script

MOTION = "robot_move_to", {"target_pose": [400, 0, 300, 180, 0, 0]}
PLY = ("ply\nformat ascii 1.0\nelement vertex 4\nproperty float x\nproperty float y\nproperty float z\nend_header\n"
       "0 0 0\n100 0 0\n0 100 0\n0 0 100\n")


def write(path: str, content: str) -> tuple[str, dict]:
    return "file", {"operation": "write", "write": {"path": path, "content": content}}


def corner() -> str:
    """L 形棱柱的 OBJ 模型，两块板之间有一条内角焊缝。"""
    outline = [(0, 0), (60, 0), (60, 10), (10, 10), (10, 60), (0, 60)]
    lines = [f"v {x} {y} {z}" for z in (0, 80) for x, y in outline]
    lines += ["f 4 3 2 1", "f 6 5 4 1", "f 7 8 9 10", "f 7 10 11 12"]
    for i in range(6):
        j = (i + 1) % 6
        lines.append(f"f {i + 1} {j + 1} {j + 7} {i + 7}")
    return "\n".join(lines) + "\n"


def bundled(user, card: dict) -> str:
    response = user.http.post(f"{API}/artifacts/bundle", json={"artifacts": [card], "filename": "a.zip"})
    archive = zipfile.ZipFile(io.BytesIO(response.content))
    [name] = archive.namelist()
    return archive.read(name).decode()


@pytest.fixture
def chat(user) -> str:
    return user.create_conversation(user.create_agent(
        "file", "inline_artifact", "cad_welding_path", "robot_simulate_trajectory", "robot_move_to", "robot_move_seam"))


def test_point_cloud_card_is_private(user, other, chat):
    show = "inline_artifact", {"artifact_type": "point_cloud", "point_cloud": {"title": "工件", "file_path": "part.ply"}}
    [card] = user.artifacts_of(chat, user.run_tools(chat, write("part.ply", PLY), show))
    assert (card["type"], card["title"]) == ("point_cloud", "工件") and card["url"].startswith(f"{API}/point-clouds/")
    assert user.http.get(card["url"]).text == PLY
    assert other.http.get(card["url"]).status_code == 404
    assert user.http.get(f"{API}/point-clouds/{'0' * 32}").status_code == 404
    assert bundled(user, card) == PLY
    # 读不到内容时压缩包里只有链接，和其他产物一样
    assert bundled(other, card) == card["url"]


def test_simulation_card_is_private(user, other, chat):
    """需要 fake_weld.py。"""
    run_id = user.run_tools(chat, write("trajectory.json", "{}"), ("robot_simulate_trajectory", {"trajectory_path": "trajectory.json"}))
    [card] = user.artifacts_of(chat, run_id)
    assert card["type"] == "robot_simulation" and card["url"] == f"{API}/robot-simulations/{card['simulation_id']}"
    data = user.ok(user.http.get(card["url"]))["item"]
    assert data["robot"] == "fairino5_v6" and data["seams"][0]["id"] == "L1"
    assert other.http.get(card["url"]).status_code == 404


def test_reply_places_the_simulation_card(user, chat):
    """需要 fake_weld.py。工具结果里带卡片的引用，智能体写在回答里就能展开显示。"""
    simulate = "robot_simulate_trajectory", {"trajectory_path": "trajectory.json"}
    _, run_id = user.ask(chat, f"[[show]] {script(write('trajectory.json', '{}'), simulate)}")
    user.answer_of(chat, run_id)
    [reply] = [m for m in user.messages(chat)["items"] if m["run_id"] == run_id and m["sender_type"] == "agent"]
    assert [part["type"] for part in reply["content_parts"]] == ["text", "artifact", "text"]
    card = reply["content_parts"][1]["metadata"]
    assert card["artifact"]["type"] == "robot_simulation" and not card.get("unplaced")


def test_cad_path_is_shown_as_an_image(user, chat):
    run_id = user.run_tools(chat, write("corner.obj", corner()), ("cad_welding_path", {"model_path": "corner.obj", "max_iter": 200}))
    [done] = [e["payload"] for e in user.run_events(run_id) if e["name"] == "tool.succeeded" and e["payload"]["tool_name"] == "cad_welding_path"]
    assert done["respond"]["seam_count"] >= 1
    [image] = user.artifacts_of(chat, user.run_tools(chat, ("inline_artifact", done["respond"]["inline_artifact_arguments"])))
    head, _, content = image["url"].partition(",")
    raw = base64.b64decode(content)
    assert head == "data:image/png;base64" and struct.unpack(">I", raw[16:20])[0] > 0


def test_real_motion_is_always_confirmed(user, chat):
    """完全访问和“本会话都允许”都不能跳过机械臂运动的确认，也不能把它设为不审批。"""
    user.ok(user.update_permissions(chat, full_access=True))
    assert user.update_permissions(chat, tools={"robot_move_to": "allow"}).status_code == 400
    for _ in range(2):
        _, run_id = user.ask(chat, script(MOTION))
        item = user.wait_question(run_id)
        assert item["tool_name"] == "robot_move_to" and not item["permissions"]
        assert user.resolve(item, True, remember=True).status_code == 400
        user.ok(user.resolve(item, False))
        user.answer_of(chat, run_id)
        assert any(event["name"] == "tool.failed" for event in user.run_events(run_id))


def test_seam_preview_needs_no_confirmation(user, chat):
    move = {"trajectory_path": "missing.json", "seam_id": "L1", "tool_id": 1}
    run_id = user.run_tools(chat, ("robot_move_seam", move))
    assert user.questions(run_id) == []
    _, run_id = user.ask(chat, script(("robot_move_seam", {**move, "dry_run": False})))
    user.ok(user.resolve(user.wait_question(run_id), False))
