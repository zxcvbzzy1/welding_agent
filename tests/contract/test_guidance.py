"""任务进行中发消息：智能体在下一次调用模型之前读到，来不及读的成为下一轮。"""
from __future__ import annotations

import pytest
from client import API, script, wait_until

WORK = script(("bash", {"command": "sleep 2"}))
MANY = script(*[("bash", {"command": "sleep 1"})] * 2)


@pytest.fixture
def working(user, chat):
    """正在执行一条命令的任务，返回启动它的响应。"""
    def start(text=WORK, name="tool.called", **fields):
        started = user.say(chat, text, **fields)
        with user.run_stream(started["item"]["run_id"]) as stream:
            stream.wait(name)
        return started
    return start


def ids(user, chat) -> list[str]:
    return [message["message_id"] for message in user.messages(chat)["items"]]


def delivered(user, run_id) -> list[str]:
    return [e["payload"]["message_id"] for e in user.run_events(run_id) if e["name"] == "user.message.delivered"]


def test_messages_are_read_during_the_run(user, chat, working):
    first = working()
    run_id = first["item"]["run_id"]
    with user.events(chat) as stream:
        stream.wait("stream.ready")
        said = [user.say(chat, f"[[recall]] MEMO-{name}", client_message_id=name + first["message"]["message_id"])
                for name in ("one", "two", "three")]
        assert [(s["queued"], s["item"]["run_id"], s["message"]["status"]) for s in said] == [(True, run_id, "queued")] * 3
        one, two, three = [s["message"]["message_id"] for s in said]
        assert user.ok(user.withdraw(two))["item"]["content_parts"][0]["text"] == "[[recall]] MEMO-two"
        assert stream.wait("message.deleted")[2]["payload"]["message_id"] == two
        # 重复提交返回原来的消息
        again = user.say(chat, "[[recall]] MEMO-one", client_message_id="one" + first["message"]["message_id"])
        assert again["message"]["message_id"] == one
        assert user.answer_of(chat, run_id) == "记得：MEMO-one、MEMO-three"
        stream.wait("message.created", lambda d: d["payload"]["message"]["status"] == "delivered")
    assert delivered(user, run_id) == [one, three]
    items = user.messages(chat)["items"]
    assert [m["message_id"] for m in items[:3]] == [first["message"]["message_id"], one, three]
    assert (items[3]["sender_type"], len(items)) == ("agent", 4)
    assert [(m["status"], m["run_id"]) for m in items[1:3]] == [("delivered", run_id)] * 2
    assert user.withdraw(one).status_code == 409


def test_agent_answers_during_the_run(user, chat, working):
    first = working()
    run_id = first["item"]["run_id"]
    with user.events(chat) as stream:
        stream.wait("stream.ready")
        guide = user.say(chat, script(("send_message", {"text": "好的 MEMO-answer"}), ("bash", {"command": "sleep 2"})))
        answer = stream.wait("message.created", lambda d: d["payload"]["message"]["sender_type"] == "agent")[2]["payload"]["message"]
        assert user.task(run_id)["status"] == "running"  # 答复以后任务还在继续
    assert answer["content_parts"] == [{**answer["content_parts"][0], "type": "text", "text": "好的 MEMO-answer"}]
    assert (answer["metadata"]["source"], answer["run_id"], answer["reply_to"]) == ("agent_message", run_id, guide["message"]["message_id"])
    user.answer_of(chat, run_id)
    items = user.messages(chat)["items"]
    assert [m["message_id"] for m in items[:3]] == [first["message"]["message_id"], guide["message"]["message_id"], answer["message_id"]]
    assert len(items) == 4
    # 下一轮能看到自己说过的话
    later = user.say(chat, "[[recall]]")["item"]["run_id"]
    assert "MEMO-answer" in user.answer_of(chat, later)


def test_guidance_stays_in_history_and_regenerate(user, other, chat, working):
    first = working()
    guide = user.say(chat, "[[recall]] MEMO-guide")["message"]["message_id"]
    user.answer_of(chat, first["item"]["run_id"])
    assert user.regenerate(chat, guide).status_code == 400
    run_id = user.ok(user.regenerate(chat, first["message"]["message_id"]))["item"]["run_id"]
    assert "MEMO-guide" in user.answer_of(chat, run_id) or user.message(chat, guide)["run_id"] == run_id
    assert user.message(chat, guide)["status"] == "delivered"
    after = user.say(chat, "[[recall]]")
    assert user.answer_of(chat, after["item"]["run_id"]) == "记得：MEMO-guide"
    assert other.withdraw(guide).status_code == 404


def test_message_waits_for_approval(user, chat, working):
    first = working(script(("bash", {"command": "rm -f missing"})), "human.confirmation.requested")
    run_id = first["item"]["run_id"]
    message_id = user.say(chat, "[[recall]] MEMO-wait")["message"]["message_id"]
    [item] = user.questions(run_id)
    assert (item["status"], user.message(chat, message_id)["status"]) == ("pending", "queued")
    user.ok(user.resolve(item, False))
    assert user.answer_of(chat, run_id) == "记得：MEMO-wait"
    assert user.message(chat, message_id)["status"] == "delivered"


def test_planner_reads_messages_between_steps(user, chat, agent, working):
    steps = [{"step_id": "1", "title": "第一步", "instruction": WORK, "executor_id": agent},
             {"step_id": "2", "title": "第二步", "instruction": "[[echo]]", "executor_id": agent, "depends_on": ["1"]}]
    first = working(script(("submit_plan", {"steps": steps})), "plan.step.started", mode="plan")
    run_id = first["item"]["run_id"]
    message_id = user.say(chat, "MEMO-plan")["message"]["message_id"]
    user.answer_of(chat, run_id)
    assert delivered(user, run_id) == [message_id]
    assert [step["status"] for step in user.task(run_id)["plan"]["steps"]] == ["done", "done"]


def test_unread_messages_become_the_next_round(user, chat, working):
    first = working("[[linger]]", "llm.delta")
    second, third = user.say(chat, "[[recall]] MEMO-second"), user.say(chat, "[[recall]] MEMO-third")
    assert second["queued"] and third["queued"]
    assert user.answer_of(chat, first["item"]["run_id"]).endswith("契约回复：linger")
    message = user.wait_status(chat, second["message"]["message_id"], "finished")
    assert message["run_id"] != first["item"]["run_id"]
    assert "MEMO-second" in user.answer_of(chat, message["run_id"])
    wait_until(lambda: not user.active_runs(), "全部任务结束")
    last = user.message(chat, third["message"]["message_id"])
    assert last["status"] in ("delivered", "finished")
    order = [m["message_id"] for m in user.messages(chat)["items"] if m["sender_type"] == "user"]
    assert order == [first["message"]["message_id"], second["message"]["message_id"], third["message"]["message_id"]]
    assert [m["sender_type"] for m in user.messages(chat)["items"]][:3] == ["user", "agent", "user"]


def test_unread_messages_are_not_sent_after_cancel(user, chat, working):
    first = working("[[slow]]", "llm.delta")
    unread = user.say(chat, "[[recall]] MEMO-unread")["message"]["message_id"]
    user.ok(user.cancel_run(first["item"]["run_id"]))
    # 点了停止以后发送的消息是新的一轮
    after = user.say(chat, "[[recall]] MEMO-after")["message"]["message_id"]
    message = user.wait_status(chat, after, "finished")
    assert user.answer_of(chat, message["run_id"]) == "记得：MEMO-after"
    assert (user.message(chat, unread)["status"], user.message(chat, unread)["run_id"]) == ("undelivered", "")
    # 重新发送
    again = user.ok(user.start_reply(chat, unread))
    assert not again["queued"] and again["message"]["message_id"] == unread
    assert user.answer_of(chat, again["item"]["run_id"]) == "记得：MEMO-after、MEMO-unread"
    assert ids(user, chat)[-2] == unread


def test_undelivered_message_can_be_removed(user, chat, working):
    first = working("[[slow]]", "llm.delta")
    unread = user.say(chat, "不要了")["message"]["message_id"]
    user.ok(user.cancel_run(first["item"]["run_id"]))
    user.wait_status(chat, unread, "undelivered")
    user.ok(user.withdraw(unread))
    assert unread not in ids(user, chat)
    assert user.http.post(f"{API}/messages/{unread}/withdraw").status_code == 404


def test_one_active_run_per_conversation(user, chat, working):
    first = working(MANY)
    assert user.regenerate(chat, first["message"]["message_id"]).status_code == 409
    another = user.send(chat, "[[recall]] MEMO-other")
    started = user.ok(user.start_reply(chat, another["message_id"]))
    assert started["queued"] and started["item"]["run_id"] == first["item"]["run_id"]
    assert user.answer_of(chat, first["item"]["run_id"]) == "记得：MEMO-other"


def test_messages_keep_the_order_of_sending(user, chat):
    said = [user.say(chat, "[[echo]]")] + [user.say(chat, f"[[echo]] 第 {i} 条") for i in range(8)]
    # 最后一条处理完时，前面的也都处理完了
    wait_until(lambda: user.message(chat, said[-1]["message"]["message_id"])["status"] in ("delivered", "finished")
               and not user.active_runs(), "全部消息处理完")
    items = [m for m in user.messages(chat)["items"] if m["sender_type"] == "user"]
    assert [m["message_id"] for m in items] == [s["message"]["message_id"] for s in said]
    assert {m["status"] for m in items} <= {"delivered", "finished"}
