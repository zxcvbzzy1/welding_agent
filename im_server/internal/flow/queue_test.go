package flow_test

import (
	"testing"
	"time"

	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"

	"agenthub/internal/domain/chat"
	"agenthub/internal/domain/task"
	"agenthub/internal/flow"
	"agenthub/internal/infra/fake"
	"agenthub/internal/infra/interfaces"
	"agenthub/internal/shared/clock"
	"agenthub/internal/shared/event"
	"agenthub/internal/shared/fault"
)

const readAt = clock.Seconds(1_800_000_500)

// say 在会话里发送一条消息。
func (a *app) say(t *testing.T, conversationID, content string) flow.Started {
	t.Helper()
	a.w.Clock.Advance(time.Second)
	started, err := a.StartTask(t.Context(), user, flow.Start{ConversationID: conversationID,
		Draft: chat.MessageDraft{ConversationID: conversationID, Parts: text(content), ClientID: content}})
	require.NoError(t, err)
	return started
}

func read(messageID string) interfaces.StreamItem {
	item := emit("read-"+messageID, event.MessageDelivered, map[string]any{"message_id": messageID, "text": "x"})
	item.Event.CreatedAt = readAt
	return item
}

// working 让任务执行到一半断开，期间产生 items。
func (a *app) working(t *testing.T, runID string, items ...interfaces.StreamItem) {
	t.Helper()
	a.w.Flow.Stream = append([]interfaces.StreamItem{emit("1", task.EventStarted, nil)}, items...)
	a.w.Flow.StreamErr = fake.ErrDisconnected
	require.Error(t, a.tracker.Follow(t.Context(), runID))
	a.w.Flow.StreamErr = nil
	record := a.run(t, runID)
	record.Cursor = "g/1"
	require.NoError(t, a.w.Runs.SaveProgress(t.Context(), record))
}

func (a *app) stop(t *testing.T, runID, status string, items ...interfaces.StreamItem) {
	t.Helper()
	a.w.Flow.Stream = append(items, emit("9", task.EventFailed, nil))
	a.w.Flow.Result = interfaces.RunSnapshot{Status: status}
	require.NoError(t, a.tracker.Follow(t.Context(), runID))
}

func TestMessageSentDuringARunIsQueuedAndDelivered(t *testing.T) {
	a := newApp(t)
	conversationID, first := a.start(t, text("写报告"))
	a.working(t, first.Run.ID)
	second := a.say(t, conversationID, "用中文")
	assert.True(t, second.Queued)
	assert.Equal(t, first.Run.ID, second.Run.ID)
	assert.Equal(t, []string{chat.StatusQueued, first.Run.ID}, []string{second.Message.Status, second.Message.RunID})
	require.Len(t, a.w.Flow.Sent, 1)
	assert.Equal(t, "用中文", a.w.Flow.Sent[0].Text)
	again := a.say(t, conversationID, "用中文")
	assert.Equal(t, second.Message.ID, again.Message.ID, "重复提交不产生第二条")
	assert.True(t, again.Queued)

	a.working(t, first.Run.ID, read(second.Message.ID))
	saved := a.message(t, second.Message.ID)
	assert.Equal(t, chat.StatusDelivered, saved.Status)
	assert.Equal(t, readAt, saved.CreatedAt, "排在读到它的位置")
	again = a.say(t, conversationID, "用中文")
	assert.False(t, again.Queued)
	assert.Equal(t, first.Run.ID, again.Run.ID, "已经读到的不再执行")

	a.finish(t, first.Run.ID, "好")
	assert.Len(t, a.w.Runs.All(), 1)
	assert.Len(t, a.w.Flow.Started, 1)
	again = a.say(t, conversationID, "用中文")
	assert.Equal(t, first.Run.ID, again.Run.ID)
	assert.Len(t, a.w.Runs.All(), 1)
}

func TestMessageSentBeforeLaunchIsHandedOverLater(t *testing.T) {
	a := newApp(t)
	conversationID, first := a.start(t, text("写报告"))
	a.w.Flow.SendErr = fault.NotFound("运行不存在")
	second := a.say(t, conversationID, "用中文")
	assert.True(t, second.Queued)
	assert.Empty(t, a.w.Flow.Sent)
	a.w.Flow.SendErr = nil
	a.working(t, first.Run.ID)
	require.Len(t, a.w.Flow.Sent, 1)
	assert.Empty(t, a.w.Flow.Started[0].History)
}

func TestUnreadMessagesBecomeTheNextRound(t *testing.T) {
	a := newApp(t)
	conversationID, first := a.start(t, text("一"))
	a.working(t, first.Run.ID)
	second, third := a.say(t, conversationID, "二"), a.say(t, conversationID, "三")
	a.w.Clock.Advance(time.Minute)
	a.finish(t, first.Run.ID, "回答一")

	next := a.message(t, second.Message.ID)
	assert.NotEqual(t, first.Run.ID, next.RunID)
	assert.Equal(t, interfaces.RunPending, next.Status)
	waiting := a.message(t, third.Message.ID)
	assert.Equal(t, []string{chat.StatusQueued, next.RunID}, []string{waiting.Status, waiting.RunID})
	assert.Equal(t, []string{first.Run.ID, next.RunID}, a.dispatched)

	a.working(t, next.RunID)
	request := a.w.Flow.Started[1]
	assert.Equal(t, "二", request.Prompt)
	require.Len(t, request.History, 2, "包括上一轮的回复，不包括还在排队的消息")
	assert.Equal(t, "回答一", request.History[1].Content)
	assert.Len(t, a.w.Flow.Sent, 2)
}

func TestReadMessageIsNotSentAgainWhenTheEventWasMissed(t *testing.T) {
	a := newApp(t)
	conversationID, first := a.start(t, text("一"))
	a.working(t, first.Run.ID)
	second := a.say(t, conversationID, "二")
	// 结束事件之前的内容没有收到，结束时用完整的事件核对。
	a.w.Flow.Stream = []interfaces.StreamItem{emit("9", task.EventFinished, nil), read(second.Message.ID)}
	a.w.Flow.Result = finished("好")
	require.NoError(t, a.tracker.Follow(t.Context(), first.Run.ID))
	assert.Equal(t, chat.StatusDelivered, a.message(t, second.Message.ID).Status)
	assert.Len(t, a.w.Runs.All(), 1)
}

func TestUnreadMessagesAreNotSentAfterCancel(t *testing.T) {
	a := newApp(t)
	conversationID, first := a.start(t, text("一"))
	a.working(t, first.Run.ID)
	second := a.say(t, conversationID, "二")
	_, err := a.Tasks.Cancel(t.Context(), user, first.Run.ID)
	require.NoError(t, err)
	third := a.say(t, conversationID, "三") // 点了停止以后发送的，是新的一轮
	assert.True(t, third.Queued)
	assert.Empty(t, third.Message.RunID)
	assert.Len(t, a.w.Flow.Sent, 1)
	a.stop(t, first.Run.ID, interfaces.RunCancelled)

	saved := a.message(t, second.Message.ID)
	assert.Equal(t, []string{chat.StatusUndelivered, ""}, []string{saved.Status, saved.RunID})
	next := a.message(t, third.Message.ID)
	assert.Equal(t, interfaces.RunPending, next.Status)
	a.finish(t, next.RunID, "好")
	for _, turn := range a.w.Flow.Started[1].History {
		assert.NotEqual(t, "二", turn.Content, "没有送达的消息不进入历史")
	}

	retry, err := a.StartTask(t.Context(), user, flow.Start{ConversationID: conversationID, MessageID: second.Message.ID})
	require.NoError(t, err)
	assert.False(t, retry.Queued)
	assert.Equal(t, second.Message.ID, retry.Run.MessageID)
	a.finish(t, retry.Run.ID, "好")
	history := a.w.Flow.Started[2].History
	assert.Equal(t, "好", history[len(history)-1].Content, "重新发送的消息排在最后")
}

func TestWithdrawMessage(t *testing.T) {
	a := newApp(t)
	fileID := a.upload(t)
	conversationID, first := a.start(t, text("一"))
	a.working(t, first.Run.ID)
	parts := append(text("二"), chat.Part{Type: chat.PartFile, FileID: fileID})
	second, err := a.StartTask(t.Context(), user, flow.Start{ConversationID: conversationID,
		Draft: chat.MessageDraft{ConversationID: conversationID, Parts: parts}})
	require.NoError(t, err)
	third := a.say(t, conversationID, "三")
	_, err = a.WithdrawMessage(t.Context(), "other", second.Message.ID)
	assert.True(t, fault.Is(err, fault.KindNotFound))

	withdrawn, err := a.WithdrawMessage(t.Context(), user, second.Message.ID)
	require.NoError(t, err)
	assert.Equal(t, "二", withdrawn.Parts[0].Text)
	_, err = a.w.Messages.Get(t.Context(), second.Message.ID)
	assert.True(t, fault.Is(err, fault.KindNotFound))
	assert.Empty(t, a.w.Links.Items, "附件可以重新发送或删除")
	assert.Contains(t, a.w.Events.Names(), event.MessageDeleted)

	a.w.Flow.Read[third.Message.ID] = true
	for _, id := range []string{third.Message.ID, first.Message.ID} {
		_, err = a.WithdrawMessage(t.Context(), user, id)
		assert.Equal(t, "智能体已经读到这条消息，不能撤回", fault.MessageOf(err))
	}
	a.w.Flow.SendErr = fault.New(fault.KindUnavailable, "智能体服务暂时不可用")
	_, err = a.WithdrawMessage(t.Context(), user, third.Message.ID)
	assert.True(t, fault.Is(err, fault.KindUnavailable), "不确定有没有读到时不删除")
	assert.Equal(t, chat.StatusQueued, a.message(t, third.Message.ID).Status)
}

func TestRegenerateKeepsDeliveredMessages(t *testing.T) {
	a := newApp(t)
	conversationID, first := a.start(t, text("写报告"))
	a.working(t, first.Run.ID)
	second := a.say(t, conversationID, "用中文")
	a.working(t, first.Run.ID, read(second.Message.ID))
	a.finish(t, first.Run.ID, "好")
	_, err := a.Regenerate(t.Context(), user, conversationID, second.Message.ID, "")
	assert.True(t, fault.Is(err, fault.KindInvalid))

	run, err := a.Regenerate(t.Context(), user, conversationID, first.Message.ID, "")
	require.NoError(t, err)
	assert.Equal(t, run.ID, a.message(t, second.Message.ID).RunID)
	a.finish(t, run.ID, "好")
	request := a.w.Flow.Started[1]
	assert.Equal(t, "写报告\n\n【后来补充的消息】\n用中文", request.Prompt)
	assert.Equal(t, "写报告\n\n用中文", request.UserQuestion)
	assert.Equal(t, chat.StatusDelivered, a.message(t, second.Message.ID).Status)
}

func TestResumeQueuesAfterRestart(t *testing.T) {
	a := newApp(t)
	conversationID, first := a.start(t, text("一"))
	a.working(t, first.Run.ID)
	second := a.say(t, conversationID, "二")
	record := a.run(t, first.Run.ID)
	record.Status = interfaces.RunFinished // 任务已经保存，还没有安排下一轮时进程退出
	require.NoError(t, a.w.Runs.SaveProgress(t.Context(), record))
	require.NoError(t, a.ResumeQueues(t.Context()))
	next := a.message(t, second.Message.ID)
	assert.Equal(t, interfaces.RunPending, next.Status)
	assert.NotEqual(t, first.Run.ID, next.RunID)
	require.NoError(t, a.ResumeQueues(t.Context()))
	assert.Len(t, a.w.Runs.All(), 2)
}

func TestQueueKeepsTheOrderOfSending(t *testing.T) {
	a := newApp(t)
	conversationID, first := a.start(t, text("一"))
	a.w.Flow.SendErr = fault.NotFound("运行不存在")
	a.say(t, conversationID, "二")
	// 任务在两次发送之间启动：前面的还没有交出去，后面的不能先交。
	a.w.Messages.BeforeInsert = func(interfaces.MessageRecord) { a.w.Flow.SendErr = nil }
	a.say(t, conversationID, "三")
	assert.Empty(t, a.w.Flow.Sent)
	a.working(t, first.Run.ID)
	require.Len(t, a.w.Flow.Sent, 2)
	assert.Equal(t, []string{"二", "三"}, []string{a.w.Flow.Sent[0].Text, a.w.Flow.Sent[1].Text})

	// 任务在处理发送请求的过程中完成：新消息仍然排在前面的消息之后。
	a.w.Messages.BeforeInsert = func(interfaces.MessageRecord) {
		record := a.run(t, first.Run.ID)
		record.Status = interfaces.RunFinished
		require.NoError(t, a.w.Runs.SaveProgress(t.Context(), record))
	}
	assert.True(t, a.say(t, conversationID, "四").Queued)
	require.NoError(t, a.ResumeQueues(t.Context()))
	started := a.w.Runs.All()
	require.Len(t, started, 2)
	assert.Equal(t, "二", started[1].Prompt)
}

func sent(id, content string, at clock.Seconds) interfaces.StreamItem {
	item := emit(id, event.MessageSent, map[string]any{"text": content})
	item.Event.CreatedAt = at
	return item
}

func TestAgentAnswersDuringTheRun(t *testing.T) {
	a := newApp(t)
	conversationID, first := a.start(t, text("写报告"))
	a.working(t, first.Run.ID)
	second := a.say(t, conversationID, "用中文")
	answer := sent("m1", " 好的，用中文。 ", readAt+1)
	a.working(t, first.Run.ID, read(second.Message.ID), answer, answer, sent("m2", "资料不全", readAt+2), sent("m3", " ", readAt+3))

	found := a.from(chat.SenderAgent)
	require.Len(t, found, 2, "重复的事件只保存一次，空的不保存")
	assert.Equal(t, text("好的，用中文。"), found[0].Parts)
	assert.Equal(t, []string{second.Message.ID, ""}, []string{found[0].ReplyTo, found[1].ReplyTo}, "只引用刚读到的那一条")
	assert.Equal(t, []any{first.Run.ID, chat.SourceProgress, readAt + 1, task.DefaultLeadID},
		[]any{found[0].RunID, found[0].Metadata["source"], found[0].CreatedAt, found[0].SenderID})

	a.stop(t, first.Run.ID, interfaces.RunCancelled)
	assert.Len(t, a.from(chat.SenderAgent), 2, "停止以后仍然保留")
	_, err := a.Regenerate(t.Context(), user, conversationID, first.Message.ID, "")
	require.NoError(t, err)
	assert.Empty(t, a.from(chat.SenderAgent))
}

func TestAgentMessagesAreRestoredAfterDisconnect(t *testing.T) {
	a := newApp(t)
	conversationID, first := a.start(t, text("一"))
	a.working(t, first.Run.ID)
	// 事件流断开后任务已经结束，中间的事件没有收到。
	a.w.Flow.Stream = []interfaces.StreamItem{emit("9", task.EventFinished, nil), sent("m1", "先说明一下", first.Message.CreatedAt+0.5)}
	a.w.Flow.Result = finished("好")
	require.NoError(t, a.tracker.Follow(t.Context(), first.Run.ID))
	require.Len(t, a.from(chat.SenderAgent), 2)

	next := a.say(t, conversationID, "二")
	a.finish(t, next.Run.ID, "好")
	history := a.w.Flow.Started[len(a.w.Flow.Started)-1].History
	var contents []string
	for _, turn := range history {
		contents = append(contents, turn.Role+"："+turn.Content)
	}
	assert.Contains(t, contents, "assistant：先说明一下")
}

func TestAgentMessageShowsTheArtifactsCreatedSoFar(t *testing.T) {
	a := newApp(t)
	_, first := a.start(t, text("写报告"))
	a.w.Flow.EventsErr = fault.New(fault.KindUnavailable, "暂时不可用")
	message := sent("m1", "先看初稿：\n\n{{artifact:r1}}", readAt)
	draft := emit("2", "artifacts.created", map[string]any{"ref": "r1", "artifact": map[string]any{"type": "document", "title": "初稿"}})
	a.working(t, first.Run.ID, draft, message)
	assert.Empty(t, a.from(chat.SenderAgent), "读不到产物时不保存，由后台重试")

	a.w.Flow.EventsErr = nil
	a.working(t, first.Run.ID, draft, message)
	found := a.from(chat.SenderAgent)
	require.Len(t, found, 1)
	require.Len(t, found[0].Parts, 2)
	assert.Equal(t, []string{chat.PartText, chat.PartArtifact}, []string{found[0].Parts[0].Type, found[0].Parts[1].Type})
}
