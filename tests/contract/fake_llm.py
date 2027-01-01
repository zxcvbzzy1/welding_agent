"""契约测试用的假模型服务，兼容 OpenAI Chat Completions 流式接口。

只用标准库。根据上下文里最后一个 ``[[场景名]]`` 标记决定回复内容，不调用真实模型：

- ``[[echo]]``    直接结束，回复固定文本
- ``[[recall]]``  结束时列出上下文里出现过的 ``MEMO-xxxx`` 标记，用来检查历史、收藏、引用、附件是否传给模型
- ``[[ask]]``     先调用 ask_user 提问，得到回答后结束
- ``[[bash]]``    先调用一次 bash，再结束
- ``[[cite]]``    结束时列出上下文里出现过的知识库引用链接，可以和下面的工具调用一起写
- ``[[show]]``    结束时在两段文字中间引用最近创建的一个产物，和下面的工具调用一起写
- ``[[slow]]``    缓慢输出约 60 秒，用来测试取消
- ``[[linger]]``  缓慢输出约 2 秒，用来在回答写完之前再发消息
- ``[[fail]]``    返回 HTTP 400
- ``[[tool 工具名 {参数}]]``  依次调用这些工具，再结束。可以写多个，只调用这次请求提供的工具

脚本参数里的 ``{{latest}}`` 换成最近创建的一个产物的引用。

也模拟 ``/embeddings``：相同的字越多，向量越接近，用来检查知识库的向量检索。

请求带 ``tools`` 时按原生工具调用格式回复，否则按现有的 JSON 决策格式回复。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SCENARIO = re.compile(r"\[\[(echo|recall|cite|show|ask|bash|slow|linger|fail)\]\]")
SCRIPT = re.compile(r"\[\[tool (\w+) (?={)")
CURRENT = "\n用户需求："
RESULT = "## 运行中收到的新消息（其他会话送回的结果）"
MEMO = re.compile(r"MEMO-[0-9a-zA-Z]+")
CITATION = re.compile(r"\[[^\[\]]+\]\(/knowledge/[^)\s]+\)")
ARTIFACT = re.compile(r"\{\{artifact:[0-9a-f]+\}\}")
QUESTION = {"questions": [
    {"question": "选哪个颜色？", "type": "single", "options": ["红色", "蓝色"]},
    {"question": "补充说明", "type": "text"},
]}
SLOW = {"slow": 300, "linger": 10}  # 分成多少段输出，每段间隔 0.2 秒
TOOL_CALLS = {"ask": ("ask_user", QUESTION), "bash": ("bash", {"command": "echo contract-bash-ok"})}


def text_of(message: dict) -> str:
    content = message.get("content") or ""
    if isinstance(content, str):
        return content
    return "\n".join(part.get("text", "") for part in content if isinstance(part, dict))


def pick(messages: list[dict]) -> tuple[str, bool, str]:
    """返回 (场景, 工具是否已经执行过, 全部上下文)。"""
    visible = [message for message in messages if message.get("role") != "system"]
    text = "\n".join(text_of(message) for message in visible)
    found = list(SCENARIO.finditer(text))
    if not found:
        return "echo", False, text
    last_user = max((i for i, m in enumerate(visible) if m.get("role") == "user"), default=0)
    answered = any(m.get("role") == "tool" for m in visible[last_user:])
    return found[-1].group(1), answered or "[Observation]" in text[found[-1].end():], text


def scripts(messages: list[dict], offered: set[str]) -> tuple[list[dict], int]:
    """返回这次用户需求里写明的工具调用，以及已经执行过几个。"""
    # 执行中送回的子会话结果不打断脚本
    last = max((i for i, m in enumerate(messages) if m.get("role") == "user" and not text_of(m).startswith(RESULT)), default=0)
    # 同一条消息里还有对话历史，历史里的脚本已经执行过
    text, calls, position = text_of(messages[last]).rpartition(CURRENT)[2] if messages else "", [], 0
    while found := SCRIPT.search(text, position):
        arguments, position = json.JSONDecoder().raw_decode(text, found.end())
        if found.group(1) in offered:
            calls.append({"tool_name": found.group(1), "arguments": arguments})
    return calls, sum(message.get("role") == "tool" for message in messages[last:])


def with_latest(call: dict, context: str) -> dict:
    """把参数里的 {{latest}} 换成最近创建的产物。"""
    latest = (ARTIFACT.findall(context) or [""])[-1]
    return {**call, "arguments": {key: value.replace("{{latest}}", latest) if isinstance(value, str) else value
                                  for key, value in call["arguments"].items()}}


def final_text(scenario: str, context: str) -> str:
    if scenario == "recall":
        return "记得：" + "、".join(sorted(set(MEMO.findall(context))))
    if scenario == "cite":
        return "出处：" + "、".join(dict.fromkeys(CITATION.findall(context)))
    if scenario == "show":
        return "\n\n".join(["改动如下：", *ARTIFACT.findall(context)[-1:], "完成。"])
    return f"契约回复：{scenario}"


def decision(scenario: str, done: bool, context: str) -> tuple[str, dict | None]:
    if scenario in TOOL_CALLS and not done:
        name, arguments = TOOL_CALLS[scenario]
        return "", {"tool_name": name, "arguments": arguments}
    return final_text(scenario, context), None


def embedding(text: str, size: int = 256) -> list[float]:
    """每个字算到固定的一格里，两段文字相同的字越多，相似度越高。"""
    values = [0.0] * size
    for char in text:
        values[int.from_bytes(hashlib.md5(char.encode()).digest()[:4], "big") % size] += 1.0
    return values


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        return

    def _json(self, status: int, body: dict) -> None:
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        self._json(200, {"status": "ok"})

    def do_DELETE(self):
        self._json(200, {"id": self.path.rpartition("/")[2], "object": "file", "deleted": True})

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if self.path.endswith("/files"):
            return self._json(200, {"id": f"file-{time.time_ns()}", "object": "file", "bytes": len(raw), "created_at": 1,
                                    "filename": "image", "purpose": "user_data", "status": "processed"})
        body = json.loads(raw)
        if self.path.endswith("/embeddings"):
            rows = [{"object": "embedding", "index": i, "embedding": embedding(text)} for i, text in enumerate(body["input"])]
            return self._json(200, {"object": "list", "model": body.get("model", "fake"), "data": rows,
                                    "usage": {"prompt_tokens": 1, "total_tokens": 1}})
        if not self.path.endswith("/chat/completions"):
            return self._json(404, {"error": {"message": "契约测试没有模拟这个接口"}})
        scenario, done, context = pick(body.get("messages", []))
        if scenario == "fail":
            return self._json(400, {"error": {"message": "contract failure", "type": "invalid_request_error"}})
        final, call = decision(scenario, done, context)
        offered = {tool["function"]["name"] for tool in body.get("tools") or []}
        planned, executed = scripts(body.get("messages", []), offered)
        if "submit_decision" in offered:
            final, call = "", {"tool_name": "submit_decision", "arguments": {"action": "continue", "reason": "契约测试"}}
        elif planned:
            final, call = (final if scenario in {"cite", "show"} else "契约回复：tool", None) if executed >= len(planned) else ("", with_latest(planned[executed], context))
        deltas, reason = self._deltas(bool(body.get("tools")), scenario, final, call)
        if not body.get("stream"):
            message = {"role": "assistant", "content": "".join(d.get("content") or "" for d in deltas)}
            return self._json(200, {"id": "contract", "object": "chat.completion", "created": 0,
                "model": body.get("model", "fake"), "choices": [{"index": 0, "message": message, "finish_reason": reason}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}})
        self._stream(body.get("model", "fake"), deltas, reason, 0.2 if scenario in SLOW else 0.0)

    @staticmethod
    def _deltas(native: bool, scenario: str, final: str, call: dict | None) -> tuple[list[dict], str]:
        if native and call:
            function = {"name": call["tool_name"], "arguments": json.dumps(call["arguments"], ensure_ascii=False)}
            return [{"tool_calls": [{"index": 0, "id": f"call_{time.time_ns()}", "type": "function", "function": function}]}], "tool_calls"
        if native:
            content = final
        else:
            content = json.dumps({
                "think": "契约测试", "is_finished": call is None, "finish_reason": "" if call else "done", "final": final,
                "tool_calls": [{**call, "reasoning": "契约测试"}] if call else [],
            }, ensure_ascii=False)
        if scenario in SLOW and not call:
            return [{"content": "。"} for _ in range(SLOW[scenario])] + [{"content": content}], "stop"
        size = max(1, len(content) // 4)
        return [{"content": content[i:i + size]} for i in range(0, len(content), size)], "stop"

    def _stream(self, model: str, deltas: list[dict], reason: str, delay: float) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

        def chunk(delta, finish=None):
            data = {"id": "contract", "object": "chat.completion.chunk", "created": 0, "model": model,
                    "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
            self.wfile.write(f"data: {json.dumps(data, ensure_ascii=False)}\n\n".encode())
            self.wfile.flush()

        try:
            for delta in deltas:
                chunk(delta)
                time.sleep(delay)
            chunk({}, reason)
            self.wfile.write(b"data: [DONE]\n\n")
        except (BrokenPipeError, ConnectionResetError):
            pass  # 取消用例会主动断开


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", type=int, default=18080)
    ThreadingHTTPServer(("127.0.0.1", parser.parse_args().port), Handler).serve_forever()
