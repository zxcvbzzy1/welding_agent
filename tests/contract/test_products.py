"""智能体生成的产物：文件修改、文档、部署和打包下载。"""
import base64
import io
import zipfile

import pytest
from client import API, script


def write(path: str, content: str) -> tuple[str, dict]:
    return "file", {"operation": "write", "write": {"path": path, "content": content}}


@pytest.fixture
def chat(user) -> str:
    return user.create_conversation(user.create_agent("file", "diff_editor", "deploy", "inline_artifact"))


def test_apply_edit(user, other, chat):
    propose = ("diff_editor", {"operation": "propose_edit", "propose_edit": {"path": "a.txt", "new_content": "第二版\n"}})
    run_id = user.run_tools(chat, write("a.txt", "第一版\n"), propose)
    [diff] = user.artifacts_of(chat, run_id)
    assert diff["type"] == "diff"
    edit_id = diff["metadata"]["edit_id"]
    path = f"{API}/runs/{run_id}/edits/{edit_id}/apply"
    assert other.http.post(path).status_code == 404
    assert user.ok(user.http.post(path))["item"]["file_path"] == "a.txt"


def test_save_document_detects_conflicts(user, chat):
    opened = ("diff_editor", {"operation": "open_document", "open_document": {"path": "note.md"}})
    run_id = user.run_tools(chat, write("note.md", "原文"), opened)
    [document] = user.artifacts_of(chat, run_id)
    path, base = f"{API}/runs/{run_id}/files", document["metadata"]["base_sha"]
    first = user.http.put(path, json={"file_path": "note.md", "content": "改过", "base_sha": base})
    assert user.ok(first)["item"]["applied_sha"] != base
    stale = user.http.put(path, json={"file_path": "note.md", "content": "旧页面", "base_sha": base})
    assert stale.status_code == 409


def test_files_stay_inside_the_workspace(user, chat):
    run_id = user.run_tools(chat, write("a.txt", "a"))
    response = user.http.put(f"{API}/runs/{run_id}/files", json={"file_path": "../../escape.txt", "content": "x"})
    assert response.status_code in {400, 404}


def test_deployment_belongs_to_its_creator(user, other, chat):
    deploy = ("deploy", {"kind": "static", "title": "页面", "files": {"index.html": "<h1>契约</h1>"}})
    run_id = user.run_tools(chat, deploy)
    [artifact] = user.artifacts_of(chat, run_id)
    [listed] = user.ok(user.http.get(f"{API}/deployments"))["items"]
    path = f"{API}/deployments/{listed['deployment_id']}"
    assert artifact["deployment_id"] == listed["deployment_id"] and listed["status"] == "running"
    assert other.ok(other.http.get(f"{API}/deployments"))["items"] == []
    for method, suffix in (("DELETE", ""), ("POST", "/restart"), ("POST", "/touch"), ("GET", "/download")):
        assert other.http.request(method, path + suffix).status_code == 404
    archive = zipfile.ZipFile(io.BytesIO(user.http.get(path + "/download").content))
    assert archive.read("index.html").decode() == "<h1>契约</h1>"
    bundle = user.http.post(f"{API}/artifacts/bundle", json={"artifacts": [artifact], "filename": "全部.zip"})
    assert zipfile.ZipFile(io.BytesIO(bundle.content)).namelist() == ["页面/index.html"]
    assert user.http.post(path + "/touch").status_code == 204
    assert user.ok(user.http.delete(path))["item"]["status"] == "stopped"
    assert user.ok(user.http.post(path + "/restart"))["item"]["status"] == "running"
    user.ok(user.http.delete(path))


def test_inline_artifacts_reach_the_reply(user, chat):
    document = {"title": "说明", "content": "# 标题", "format": "markdown"}
    run_id = user.run_tools(chat, ("inline_artifact", {"artifact_type": "document", "document": document}))
    [artifact] = user.artifacts_of(chat, run_id)
    assert (artifact["type"], artifact["title"], artifact["content"]) == ("document", "说明", "# 标题")


def test_reply_places_the_referenced_artifact(user, chat):
    def document(title: str) -> tuple[str, dict]:
        return "inline_artifact", {"artifact_type": "document", "document": {"title": title, "content": title}}
    _, run_id = user.ask(chat, f"[[show]] {script(document('草稿'), document('定稿'))}")
    assert user.answer_of(chat, run_id) == "改动如下：完成。"
    [reply] = [m for m in user.messages(chat)["items"] if m["run_id"] == run_id and m["sender_type"] == "agent"]
    parts = [(part["type"], part.get("text"), part.get("metadata", {}).get("unplaced", False)) for part in reply["content_parts"]]
    assert parts == [("text", "改动如下：", False), ("artifact", "定稿", False), ("text", "完成。", False), ("artifact", "草稿", True)]


def test_message_during_the_run_places_the_artifact(user, chat):
    document = ("inline_artifact", {"artifact_type": "document", "document": {"title": "初稿", "content": "初稿"}})
    said = ("send_message", {"text": "先看初稿：\n\n{{latest}}\n\n{{artifact:nothing}}\n\n继续写。"})
    _, run_id = user.ask(chat, script(document, said, ("inline_artifact", {
        "artifact_type": "document", "document": {"title": "其他", "content": "其他"}})))
    user.answer_of(chat, run_id)
    message, reply = [m for m in user.messages(chat)["items"] if m["run_id"] == run_id and m["sender_type"] == "agent"]
    assert [(part["type"], part.get("text")) for part in message["content_parts"]] == [
        ("text", "先看初稿："), ("artifact", "初稿"), ("text", "继续写。")]
    assert [part.get("text") for part in reply["content_parts"] if part["type"] == "artifact"] == ["其他"]


def test_uploaded_artifact_is_private(user, other):
    body = {"filename": "头像.png", "content_type": "image/png", "content_base64": base64.b64encode(b"png").decode()}
    item = user.ok(user.http.post(f"{API}/artifacts/upload", json=body))["item"]
    response = user.http.get(item["url"])
    assert response.content == b"png" and response.headers["content-type"] == "image/png"
    assert other.http.get(item["url"]).status_code == 404
    assert [a["artifact_id"] for a in user.ok(user.http.get(f"{API}/artifacts"))["items"]] == [item["artifact_id"]]


def test_bundle_rejects_an_empty_list(user):
    assert user.http.post(f"{API}/artifacts/bundle", json={"artifacts": []}).status_code == 400
