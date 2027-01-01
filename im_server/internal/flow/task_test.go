package flow_test

import (
	"slices"
	"testing"

	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"

	"agenthub/internal/domain"
	"agenthub/internal/domain/chat"
	"agenthub/internal/domain/task"
	"agenthub/internal/flow"
	"agenthub/internal/infra/fake"
	"agenthub/internal/infra/interfaces"
	"agenthub/internal/shared/fault"
)

func finished(final string) interfaces.RunSnapshot {
	return interfaces.RunSnapshot{Status: interfaces.RunFinished, Final: final}
}

func TestStartTaskReturnsTheRunningTask(t *testing.T) {
	a := newApp(t)
	conversationID, started := a.start(t, text("好"))
	assert.Equal(t, []string{started.Run.ID}, a.dispatched)
	assert.Equal(t, started.Run.ID, started.Message.RunID)
	assert.Equal(t, interfaces.RunPending, started.Message.Status)
	assert.Equal(t, task.DefaultLeadID, started.Run.LeadAgentID)

	start := flow.Start{ConversationID: conversationID, MessageID: started.Message.ID}
	again, err := a.StartTask(t.Context(), user, start)
	require.NoError(t, err)
	assert.Equal(t, started.Run.ID, again.Run.ID)
	assert.Len(t, a.w.Runs.All(), 1)

	start.Mode = "none"
	_, err = a.StartTask(t.Context(), user, start)
	assert.Equal(t, "mode 必须是 react 或 plan", fault.MessageOf(err))
	tasks, err := a.ListTasks(t.Context(), user, conversationID)
	require.NoError(t, err)
	assert.Len(t, tasks, 1)
	_, err = a.ListTasks(t.Context(), "other", conversationID)
	assert.True(t, fault.Is(err, fault.KindNotFound))
}

func TestStartingTwiceAtTheSameTimeKeepsOneTask(t *testing.T) {
	a := newApp(t)
	conversationID := a.conversation(t, chat.ConversationDraft{})
	message, err := a.PostMessage(t.Context(), user, chat.MessageDraft{ConversationID: conversationID, Parts: text("好")})
	require.NoError(t, err)
	a.w.Messages.BeforeAssign = func(id string) {
		require.NoError(t, a.w.Runs.Insert(t.Context(), interfaces.RunRecord{ID: "winner", MessageID: id, Status: interfaces.RunPending}))
		_, err := a.w.Messages.AssignRun(t.Context(), id, "", interfaces.Placement{RunID: "winner", Status: interfaces.RunPending})
		require.NoError(t, err)
	}
	started, err := a.StartTask(t.Context(), user, flow.Start{ConversationID: conversationID, MessageID: message.ID, Mode: "plan"})
	require.NoError(t, err)
	assert.Equal(t, "winner", started.Run.ID)
	assert.Len(t, a.w.Runs.All(), 1, "没有用上的任务要删除")
	assert.Empty(t, a.dispatched)
	assert.NotContains(t, a.w.Events.Names(), "run.created")
}

func TestFollowSavesReplyBeforePublishingResult(t *testing.T) {
	a := newApp(t)
	conversationID, started := a.start(t, text("问题"))
	_, err := a.CreateFavorite(t.Context(), user, conversationID, "约定", "用中文")
	require.NoError(t, err)
	a.w.Flow.Stream, a.w.Flow.Result = finishedStream(), finished("答案")
	artifact := emit("6", "artifacts.presented", map[string]any{"artifact": map[string]any{
		"type": "document", "title": "说明", "content": "正文"}})
	a.w.Flow.Stream = append(a.w.Flow.Stream[:4:4], artifact, a.w.Flow.Stream[5])
	require.NoError(t, a.tracker.Follow(t.Context(), started.Run.ID))

	require.Len(t, a.w.Flow.Started, 1)
	request := a.w.Flow.Started[0]
	assert.Equal(t, "问题", request.Prompt)
	assert.Equal(t, "managed", request.Run.WorkspaceID, "第一次使用时创建工作目录")
	require.Len(t, request.PinnedContext, 1)
	assert.Contains(t, request.PinnedContext[0], "用中文")

	assert.Equal(t, interfaces.RunFinished, a.run(t, started.Run.ID).Status)
	assert.Equal(t, interfaces.RunFinished, a.message(t, started.Message.ID).Status)
	replies := a.from(chat.SenderAgent)
	require.Len(t, replies, 1)
	assert.Equal(t, "答案", replies[0].Parts[0].Text)
	assert.Equal(t, chat.PartArtifact, replies[0].Parts[1].Type)
	assert.Equal(t, "正文", replies[0].Parts[1].Text)
	// 模型的逐字输出不进入会话事件流；回复先于结束事件。
	assert.Equal(t, []string{"conversation.created", "message.created", "run.created", "favorite.created", task.EventStarted,
		task.EventExecutionStarted, task.EventExecutionFinished, "artifacts.presented", "message.created", task.EventFinished},
		a.w.Events.Names())
	assert.Equal(t, "task.updated", a.w.Stream.Names()[len(a.w.Stream.Names())-1])
}

func TestFollowAgainCreatesNothingTwice(t *testing.T) {
	a := newApp(t)
	_, started := a.start(t, text("好"))
	a.w.Flow.Stream, a.w.Flow.StreamErr = finishedStream()[:4], fake.ErrDisconnected
	require.Error(t, a.tracker.Follow(t.Context(), started.Run.ID), "断线要交给调用方重试")
	assert.Equal(t, interfaces.RunRunning, a.run(t, started.Run.ID).Status)
	// 重新连接后收到完整历史。
	a.w.Flow.Stream = append([]interfaces.StreamItem{{Kind: interfaces.StreamReset}}, finishedStream()...)
	a.w.Flow.StreamErr, a.w.Flow.Result = nil, finished("答案")
	require.NoError(t, a.tracker.Follow(t.Context(), started.Run.ID))
	saved := len(a.w.Events.Names())
	assert.Equal(t, 3+5, saved)
	require.NoError(t, a.tracker.Follow(t.Context(), started.Run.ID), "已经结束的任务不再处理")
	require.NoError(t, a.tracker.Follow(t.Context(), "none"), "已经删除的任务不再处理")
	assert.Len(t, a.from(chat.SenderAgent), 1)
	assert.Len(t, a.w.Events.Names(), saved)
}

func TestCancelledRunHasNoReply(t *testing.T) {
	a := newApp(t)
	_, started := a.start(t, text("好"))
	a.w.Flow.Stream = []interfaces.StreamItem{emit("1", task.EventStarted, nil), emit("2", task.EventFailed, nil)}
	a.w.Flow.Result = interfaces.RunSnapshot{Status: interfaces.RunCancelled}
	require.NoError(t, a.tracker.Follow(t.Context(), started.Run.ID))
	assert.Empty(t, a.from(chat.SenderAgent))
	assert.Equal(t, interfaces.RunCancelled, a.message(t, started.Message.ID).Status)
	payloads := a.w.Events.Payloads(task.EventFailed)
	require.Len(t, payloads, 1)
	assert.Equal(t, true, payloads[0]["cancelled"])
}

func TestCancelBeforeLaunchNeverStartsTheRun(t *testing.T) {
	a := newApp(t)
	_, started := a.start(t, text("好"))
	_, err := a.Tasks.Cancel(t.Context(), user, started.Run.ID)
	require.NoError(t, err)
	require.NoError(t, a.tracker.Follow(t.Context(), started.Run.ID))
	assert.Empty(t, a.w.Flow.Started)
	assert.Equal(t, interfaces.RunCancelled, a.run(t, started.Run.ID).Status)
	assert.Equal(t, interfaces.RunCancelled, a.message(t, started.Message.ID).Status)
}

func TestCancelRecordedWhileDisconnectedIsSentAgain(t *testing.T) {
	a := newApp(t)
	_, started := a.start(t, text("好"))
	record := a.run(t, started.Run.ID)
	record.Cursor, record.CancelRequested = "g/2", true
	require.NoError(t, a.w.Runs.MarkLaunched(t.Context(), record.ID, "w"))
	require.NoError(t, a.w.Runs.SaveProgress(t.Context(), record))
	a.w.Flow.Stream = []interfaces.StreamItem{emit("3", task.EventFailed, nil)}
	a.w.Flow.Result = interfaces.RunSnapshot{Status: interfaces.RunCancelled}
	require.NoError(t, a.tracker.Follow(t.Context(), record.ID))
	assert.Empty(t, a.w.Flow.Started, "已经启动过的不再启动")
	assert.Equal(t, []string{record.ID}, a.w.Flow.Cancelled)
}

func TestLaunchFailure(t *testing.T) {
	a := newApp(t)
	_, started := a.start(t, text("好"))
	a.w.Flow.StartErr = fault.New(fault.KindUnavailable, "智能体服务暂时不可用")
	require.Error(t, a.tracker.Follow(t.Context(), started.Run.ID), "暂时性错误需要重试")
	assert.Equal(t, interfaces.RunPending, a.run(t, started.Run.ID).Status)
	a.w.Clock.Advance(61e9)
	require.NoError(t, a.tracker.Follow(t.Context(), started.Run.ID), "等待太久后结束任务")
	assert.Equal(t, interfaces.RunFailed, a.run(t, started.Run.ID).Status)

	a = newApp(t)
	_, started = a.start(t, text("好"))
	a.w.Flow.StartErr = fault.Invalid("智能体不存在")
	require.NoError(t, a.tracker.Follow(t.Context(), started.Run.ID))
	assert.Equal(t, "智能体不存在", a.run(t, started.Run.ID).Error)
	assert.Equal(t, interfaces.RunFailed, a.message(t, started.Message.ID).Status)
}

func TestRegenerateReplacesTheReply(t *testing.T) {
	a := newApp(t)
	conversationID, started := a.start(t, text("好"))
	_, err := a.Regenerate(t.Context(), user, conversationID, started.Message.ID, "")
	assert.True(t, fault.Is(err, fault.KindConflict), "进行中的任务要先取消")
	a.w.Flow.Stream, a.w.Flow.Result = finishedStream(), finished("第一次")
	require.NoError(t, a.tracker.Follow(t.Context(), started.Run.ID))

	run, err := a.Regenerate(t.Context(), user, conversationID, started.Message.ID, "plan")
	require.NoError(t, err)
	assert.NotEqual(t, started.Run.ID, run.ID)
	assert.Equal(t, task.DefaultPlannerID, run.LeadAgentID)
	assert.Equal(t, []string{started.Run.ID}, a.w.Flow.Deleted)
	assert.Empty(t, a.from(chat.SenderAgent), "上一次的回复已经删除")
	assert.Equal(t, 1, a.w.Stream.Resets)
	assert.Len(t, a.w.Runs.All(), 1)

	a.w.Flow.Result = finished("第二次")
	require.NoError(t, a.tracker.Follow(t.Context(), run.ID))
	require.Len(t, a.from(chat.SenderAgent), 1)
	assert.Equal(t, "第二次", a.from(chat.SenderAgent)[0].Parts[0].Text)
}

func TestReplyAndQuoteAreSentWithTheMessage(t *testing.T) {
	a := newApp(t)
	fileID := a.upload(t)
	conversationID, first := a.start(t, append(text("第一条"), chat.Part{Type: chat.PartFile, FileID: fileID}))
	a.finish(t, first.Run.ID, "收到")
	a.w.Flow.Uploaded = nil
	second, err := a.StartTask(t.Context(), user, flow.Start{ConversationID: conversationID, Draft: chat.MessageDraft{
		ConversationID: conversationID, Parts: text("第二条"), ReplyTo: first.Message.ID, QuoteOf: "gone"}})
	require.NoError(t, err)
	a.finish(t, second.Run.ID, "好")
	request := a.w.Flow.Started[1]
	assert.Contains(t, request.Prompt, "【回复 用户】\n第一条\n[附件] a.txt")
	assert.Contains(t, request.Prompt, "【本条消息】\n第二条")
	assert.Equal(t, "第二条", request.UserQuestion)
	assert.Equal(t, []interfaces.InputFile{{FileID: fileID, SHA256: "sha-" + fileID}}, request.Files)
	assert.Equal(t, []string{fileID}, a.w.Flow.Uploaded)
	require.Len(t, request.History, 2)
}

func question(status string) map[string]any {
	return map[string]any{"kind": task.KindQuestion, "confirmation_id": "q", "status": status, "agent_id": "helper",
		"arguments": "很长的参数", "created_at": 1800000000.0, "questions": []any{map[string]any{"question": "用哪种颜色？"}}}
}

func TestQuestionAndAnswerBecomeMessages(t *testing.T) {
	a := newApp(t)
	_, started := a.start(t, text("好"))
	a.w.Flow.Questions["q"] = question("pending")
	a.w.Flow.Stream = []interfaces.StreamItem{emit("1", task.EventStarted, nil),
		emit("2", task.EventConfirmation, question("pending")),
		emit("3", task.EventConfirmation, map[string]any{"kind": "tool", "confirmation_id": "c", "arguments": "rm"})}
	a.w.Flow.StreamErr = fake.ErrDisconnected
	require.Error(t, a.tracker.Follow(t.Context(), started.Run.ID))
	cards := a.from(chat.SenderAgent)
	require.Len(t, cards, 1, "工具审批不产生消息")
	assert.Equal(t, "用哪种颜色？", cards[0].Parts[0].Text)
	for _, payload := range a.w.Events.Payloads(task.EventConfirmation) {
		assert.NotContains(t, payload, "arguments")
	}

	fileID := a.upload(t)
	answers := []task.Answer{{QuestionID: "用哪种颜色？", Selected: []string{"红"}, Text: "深一点"}}
	answered, err := a.AnswerQuestion(t.Context(), user, started.Run.ID, "q", answers, []string{fileID})
	require.NoError(t, err)
	assert.Equal(t, "用哪种颜色？\n回答：红；深一点", answered.Message.Parts[0].Text)
	assert.Equal(t, "a.txt", answered.Message.Parts[1].Name)
	assert.Equal(t, cards[0].ID, answered.Message.ReplyTo)
	assert.Equal(t, interfaces.FileAttached, a.fileStatus(t, fileID))
	again, err := a.AnswerQuestion(t.Context(), user, started.Run.ID, "q", []task.Answer{{Text: "蓝"}}, nil)
	require.NoError(t, err)
	assert.Equal(t, answered.Message.ID, again.Message.ID, "只有第一次回答有效")

	resolved := a.w.Flow.Questions["q"]
	a.w.Flow.Stream = append(a.w.Flow.Stream, emit("4", task.EventConfirmed, resolved), emit("5", task.EventFinished, nil))
	a.w.Flow.StreamErr, a.w.Flow.Result = nil, finished("好")
	require.NoError(t, a.tracker.Follow(t.Context(), started.Run.ID))
	assert.Len(t, a.from(chat.SenderUser), 2, "回答只保存一次")
	card := a.message(t, cards[0].ID).Metadata["question"].(map[string]any)
	assert.Equal(t, "answered", card["status"])
}

func TestUnansweredQuestionIsClosed(t *testing.T) {
	a := newApp(t)
	_, started := a.start(t, text("好"))
	a.w.Flow.Stream = []interfaces.StreamItem{emit("1", task.EventConfirmation, question("pending")), emit("2", task.EventFinished, nil)}
	a.w.Flow.Result = finished("不等了")
	require.NoError(t, a.tracker.Follow(t.Context(), started.Run.ID))
	card := a.from(chat.SenderAgent)[0].Metadata["question"].(map[string]any)
	assert.Equal(t, "cancelled", card["status"])
	assert.Equal(t, "本次执行已结束", card["reason"])
}

func TestEditsUseTheWorkspaceOfTheTask(t *testing.T) {
	a := newApp(t)
	_, started := a.start(t, text("好"))
	_, err := a.ApplyEdit(t.Context(), "other", started.Run.ID, "e")
	assert.True(t, fault.Is(err, fault.KindNotFound))
}

// created 是创建产物的事件。
func created(id, ref, title string) interfaces.StreamItem {
	return emit(id, "artifacts.document", map[string]any{"ref": ref, "artifact": map[string]any{
		"type": "document", "title": title, "content": title}})
}

func TestReplyPlacesReferencedArtifacts(t *testing.T) {
	a := newApp(t)
	_, started := a.start(t, text("好"))
	stream := finishedStream()
	a.w.Flow.Stream = slices.Concat(stream[:4:4], []interfaces.StreamItem{created("6", "a1", "甲"), created("7", "b2", "乙"),
		created("8", "c3", "丙")}, stream[5:])
	a.w.Flow.Result = finished("改动：\n\n{{artifact:b2}}\n\n完成。")
	// 运行中的消息里已经出现过的产物，不再折叠列出。
	_, _, err := a.Messages.SaveSystem(domain.NewCtx(t.Context(), user, domain.Request{}), chat.SystemDraft{ID: "progress",
		ConversationID: started.Message.ConversationID, SenderType: chat.SenderAgent, RunID: started.Run.ID,
		Parts: []chat.Part{{Type: chat.PartArtifact, Metadata: map[string]any{"artifact": map[string]any{
			"type": "document", "title": "丙", "content": "丙"}}}},
		Metadata: map[string]any{"source": chat.SourceProgress}})
	require.NoError(t, err)
	require.NoError(t, a.tracker.Follow(t.Context(), started.Run.ID))

	replies := a.from(chat.SenderAgent)
	require.Len(t, replies, 2)
	parts := replies[slices.IndexFunc(replies, func(one interfaces.MessageRecord) bool { return one.ID != "progress" })].Parts
	require.Len(t, parts, 4)
	assert.Equal(t, []string{"改动：", "乙", "完成。", "甲"}, []string{parts[0].Text, parts[1].Title, parts[2].Text, parts[3].Title})
	assert.NotContains(t, parts[1].Metadata, "unplaced")
	assert.Equal(t, true, parts[3].Metadata["unplaced"])
}
