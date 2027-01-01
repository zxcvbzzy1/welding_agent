"""契约用例访问后端的唯一入口。接口路径有变化时，只改这个文件。"""
from __future__ import annotations

import json
import threading
import time
import uuid
from collections.abc import Callable
from typing import Any

import httpx

API = "/api/im"
WAIT = 15.0


def wait_until(probe: Callable[[], Any], what: str, timeout: float = WAIT) -> Any:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = probe()
        if value:
            return value
        time.sleep(0.1)
    raise AssertionError(f"{timeout:.0f} 秒内没有等到：{what}")


def script(*calls: tuple[str, dict]) -> str:
    return "\n".join(f"[[tool {name} {json.dumps(arguments, ensure_ascii=False)}]]" for name, arguments in calls)


class EventStream:
    """在后台线程里读 SSE，按到达顺序保存 (id, event, data)。"""

    def __init__(self, base_url: str, path: str, headers: dict, params: dict | None = None):
        self.frames: list[tuple[str, str, dict]] = []
        self.status = 0
        self.content_type = ""
        self._opened = threading.Event()
        self._client = httpx.Client(base_url=base_url, trust_env=False, timeout=httpx.Timeout(10, read=60))
        self._args = (path, headers, params)
        self._thread = threading.Thread(target=self._read, daemon=True)

    def __enter__(self) -> "EventStream":
        self._thread.start()
        assert self._opened.wait(10), "SSE 没有返回响应头"
        return self

    def __exit__(self, *_):
        self._client.close()

    def _read(self):
        path, headers, params = self._args
        try:
            with self._client.stream("GET", path, headers=headers, params=params) as response:
                self.status = response.status_code
                self.content_type = response.headers.get("content-type", "")
                self._opened.set()
                self._parse(response.iter_lines())
        except (httpx.HTTPError, RuntimeError):
            pass  # 用例结束时会主动关闭连接
        finally:
            self._opened.set()

    def _parse(self, lines):
        frame: dict[str, str] = {}
        for line in lines:
            if line:
                key, _, value = line.partition(":")
                frame[key] = value.removeprefix(" ")
            elif frame.get("data"):
                self.frames.append((frame.get("id", ""), frame.get("event", ""), json.loads(frame["data"])))
                frame = {}
            else:
                frame = {}

    def names(self) -> list[str]:
        return [name for _, name, _ in list(self.frames)]

    def wait(self, name: str, match: Callable[[dict], bool] = lambda _: True, timeout: float = WAIT):
        return wait_until(lambda: next((f for f in list(self.frames) if f[1] == name and match(f[2])), None),
                          f"SSE 事件 {name}", timeout)


class User:
    """一个已注册用户，以及这个用户能做的操作。"""

    def __init__(self, base_url: str):
        self.base_url = base_url
        self.http = httpx.Client(base_url=base_url, trust_env=False, timeout=30)
        self.name = "contract_" + uuid.uuid4().hex[:12]
        self.password = "Contract-" + uuid.uuid4().hex[:8]
        body = {"username": self.name, "email": f"{self.name}@example.com", "password": self.password}
        item = self.ok(self.http.post(f"{API}/auth/register", json=body))["item"]
        self.id, self.token = item["user"]["user_id"], item["token"]
        self.http.headers["Authorization"] = f"Bearer {self.token}"

    @staticmethod
    def ok(response: httpx.Response) -> dict:
        assert response.is_success, f"{response.request.method} {response.request.url.path} -> {response.status_code} {response.text}"
        return response.json()

    def create_agent(self, *tools: str, **metadata) -> str:
        body = {"name": "契约智能体", "role_prompt": "契约测试", "tool_names": list(tools), "metadata": metadata}
        return self.ok(self.http.post(f"{API}/agents", json=body))["item"]["agent_id"]

    def create_conversation(self, agent_id: str = "", title: str = "契约会话", **settings) -> str:
        response = self.http.post(f"{API}/conversations", json={"title": title, "lead_agent_id": agent_id, **settings})
        return self.ok(response)["item"]["conversation_id"]

    def post_message(self, conversation_id: str, text: str, file_ids=(), **fields) -> httpx.Response:
        parts = [{"type": "text", "text": text}] + [{"type": "file", "file_id": fid} for fid in file_ids]
        return self.http.post(f"{API}/conversations/{conversation_id}/messages", json={"content_parts": parts, **fields})

    def send(self, conversation_id: str, text: str, file_ids=(), **fields) -> dict:
        return self.ok(self.post_message(conversation_id, text, file_ids, **fields))["item"]

    def start_reply(self, conversation_id: str, message_id: str) -> httpx.Response:
        return self.http.post(f"{API}/conversations/{conversation_id}/tasks", json={"message_id": message_id})

    def ask(self, conversation_id: str, text: str, file_ids=(), **fields) -> tuple[dict, str]:
        """发送消息并启动执行，返回 (消息, run_id)。"""
        message = self.send(conversation_id, text, file_ids, **fields)
        return message, self.ok(self.start_reply(conversation_id, message["message_id"]))["item"]["run_id"]

    def say(self, conversation_id: str, text: str, **fields) -> dict:
        """像页面一样发送消息：没有任务时启动任务，有任务时排队。返回 {item, message, queued}。"""
        parts = [{"type": "text", "text": text}]
        return self.ok(self.http.post(f"{API}/conversations/{conversation_id}/tasks", json={"content_parts": parts, **fields}))

    def withdraw(self, message_id: str) -> httpx.Response:
        return self.http.post(f"{API}/messages/{message_id}/withdraw")

    def regenerate(self, conversation_id: str, message_id: str) -> httpx.Response:
        return self.http.post(f"{API}/conversations/{conversation_id}/messages/{message_id}/regenerate", json={})

    def messages(self, conversation_id: str, **params) -> dict:
        return self.ok(self.http.get(f"{API}/conversations/{conversation_id}/messages", params=params))

    def message(self, conversation_id: str, message_id: str) -> dict:
        return next(m for m in self.messages(conversation_id)["items"] if m["message_id"] == message_id)

    def wait_status(self, conversation_id: str, message_id: str, status: str, timeout: float = WAIT) -> dict:
        def probe():
            message = self.message(conversation_id, message_id)
            return message if message["status"] == status else None
        return wait_until(probe, f"消息状态 {status}", timeout)

    def answer_of(self, conversation_id: str, run_id: str) -> str:
        """等待一次执行的最终回复，返回文本。"""
        def probe():
            return next((m for m in self.messages(conversation_id)["items"]
                         if m["metadata"].get("source") == "agent_reply" and m["run_id"] == run_id), None)
        parts = wait_until(probe, "智能体回复")["content_parts"]
        return "".join(part.get("text", "") for part in parts if part["type"] == "text")

    def events(self, conversation_id: str, last_id: str = "") -> EventStream:
        headers = {"Authorization": f"Bearer {self.token}"}
        if last_id:
            headers["Last-Event-ID"] = last_id
        return EventStream(self.base_url, f"{API}/conversations/{conversation_id}/events", headers)

    def run_stream(self, run_id: str, agent_id: str = "") -> EventStream:
        headers = {"Authorization": f"Bearer {self.token}", "Accept": "text/event-stream"}
        return EventStream(self.base_url, f"{API}/runs/{run_id}/events", headers, {"agent_id": agent_id})

    def run_events(self, run_id: str) -> list[dict]:
        return self.ok(self.http.get(f"{API}/runs/{run_id}/events"))["items"]

    def cancel_run(self, run_id: str) -> httpx.Response:
        return self.http.post(f"{API}/tasks/{run_id}/cancel")

    def active_runs(self) -> list[str]:
        return [task["run_id"] for task in self.ok(self.http.get(f"{API}/tasks/active"))["items"]]

    def run_tools(self, conversation_id: str, *calls: tuple[str, dict], **fields) -> str:
        """让智能体依次调用这些工具，等它回复后返回 run_id。"""
        _, run_id = self.ask(conversation_id, script(*calls), **fields)
        self.answer_of(conversation_id, run_id)
        return run_id

    def task(self, run_id: str) -> dict:
        return self.ok(self.http.get(f"{API}/tasks/{run_id}"))["item"]

    def artifacts_of(self, conversation_id: str, run_id: str) -> list[dict]:
        parts = [part for m in self.messages(conversation_id)["items"]
                 if m["run_id"] == run_id and m["sender_type"] == "agent" for part in m["content_parts"]]
        return [part["metadata"]["artifact"] for part in parts if part["type"] == "artifact"]

    def add_favorite(self, conversation_id: str, content: str) -> dict:
        body = {"conversation_id": conversation_id, "content": content}
        return self.ok(self.http.post(f"{API}/favorites", json=body))["item"]

    def rate(self, message_id: str, rating: str) -> dict:
        return self.ok(self.http.put(f"{API}/messages/{message_id}/rating", json={"rating": rating}))["item"]

    def preview_export(self, query: dict) -> httpx.Response:
        return self.http.post(f"{API}/training-exports/preview", json=query)

    def export(self, query: dict) -> httpx.Response:
        return self.http.post(f"{API}/training-exports", json=query)

    def questions(self, run_id: str) -> list[dict]:
        return self.ok(self.http.get(f"{API}/runs/{run_id}/confirmations"))["items"]

    def wait_question(self, run_id: str) -> dict:
        return wait_until(lambda: self.questions(run_id), "待回答的问题")[0]

    def answer(self, question: dict, answers: list[dict], file_ids=()) -> httpx.Response:
        path = f"{API}/runs/{question['run_id']}/confirmations/{question['confirmation_id']}/answer"
        return self.http.post(path, json={"answers": answers, "file_ids": list(file_ids)})

    def resolve(self, item: dict, approved: bool, reason: str = "", **fields) -> httpx.Response:
        """remember=True 时，会话里的同类操作不再询问。"""
        path = f"{API}/runs/{item['run_id']}/confirmations/{item['confirmation_id']}"
        return self.http.post(path, json={"approved": approved, "reason": reason, **fields})

    def update_permissions(self, conversation_id: str, **changes) -> httpx.Response:
        return self.http.patch(f"{API}/conversations/{conversation_id}/permissions", json=changes)

    def permissions(self, conversation_id: str) -> list[dict]:
        return self.ok(self.http.get(f"{API}/conversations/{conversation_id}/permissions"))["items"]

    def create_plan(self, item: dict, plan: dict) -> httpx.Response:
        """确认创建方案，plan 是用户修改后的内容。"""
        path = f"{API}/runs/{item['run_id']}/confirmations/{item['confirmation_id']}/create"
        return self.http.post(path, json=plan)

    def creation_card(self, conversation_id: str) -> dict:
        def probe():
            return next((m["metadata"]["creation"] for m in self.messages(conversation_id)["items"]
                         if m["metadata"].get("source") == "creation"), None)
        return wait_until(probe, "创建方案的卡片")

    def dispatch_cards(self, conversation_id: str) -> list[dict]:
        """主智能体派发的子会话卡片，先派发的在前。"""
        return [m["metadata"]["dispatch"] for m in self.messages(conversation_id)["items"]
                if m["metadata"].get("source") == "dispatch"]

    def wait_results(self, conversation_id: str, count: int) -> list[dict]:
        """等待子会话送回至少 count 个结果。"""
        def probe():
            items = [m for m in self.messages(conversation_id)["items"] if m["metadata"].get("source") == "conversation_result"]
            return (items,) if len(items) >= count else None
        return wait_until(probe, f"{count} 个子会话结果")[0]

    def agents(self) -> list[dict]:
        return self.ok(self.http.get(f"{API}/agents"))["items"]

    def conversations(self) -> list[dict]:
        return self.ok(self.http.get(f"{API}/conversations"))["items"]

    def upload(self, name: str, content: bytes, mime: str = "text/plain") -> dict:
        return self.ok(self.http.post(f"{API}/files/upload", files={"file": (name, content, mime)}))["item"]

    def download(self, file_id: str) -> httpx.Response:
        return self.http.get(f"{API}/files/{file_id}/download")

    def delete_file(self, file_id: str) -> httpx.Response:
        return self.http.delete(f"{API}/files/{file_id}")

    # ── 知识库 ───────────────────────────────────────────────────

    def knowledge(self, method: str, path: str = "", **options) -> httpx.Response:
        return self.http.request(method, f"{API}/knowledge-bases{path}", **options)

    def create_base(self, name: str = "契约知识库", description: str = "") -> str:
        return self.ok(self.knowledge("POST", json={"name": name, "description": description}))["item"]["base_id"]

    def upload_document(self, base_id: str, name: str, content: bytes) -> httpx.Response:
        return self.knowledge("POST", f"/{base_id}/documents", files={"file": (name, content)})

    def add_document(self, base_id: str, name: str, content: bytes) -> dict:
        """上传并等待处理结束。"""
        document_id = self.ok(self.upload_document(base_id, name, content))["item"]["document_id"]

        def probe():
            items = self.ok(self.knowledge("GET", f"/{base_id}/documents"))["items"]
            item = next(one for one in items if one["document_id"] == document_id)
            return item if item["status"] in {"ready", "failed"} else None
        return wait_until(probe, "资料处理结束")

    def search_base(self, base_id: str, query: str) -> dict:
        return self.ok(self.knowledge("POST", f"/{base_id}/search", json={"query": query}))["item"]
