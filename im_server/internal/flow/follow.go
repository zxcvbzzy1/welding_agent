package flow

import (
	"context"
	"errors"

	"agenthub/internal/domain"
	"agenthub/internal/domain/task"
	"agenthub/internal/shared/event"
)

// Tracker 是后台执行的任务流程：启动、跟踪，并在结束后保存回复。
type Tracker struct{ *Flows }

// NewTracker 创建任务跟踪流程。任务结束后会用 flows 启动下一轮。
func NewTracker(flows *Flows) *Tracker { return &Tracker{Flows: flows} }

// Follow 跟踪一个任务直到结束。返回错误时由后台重试，会从保存的游标继续，重复执行没有影响。
func (t *Tracker) Follow(ctx context.Context, runID string) error {
	c := domain.NewCtx(ctx, "", domain.Request{RunID: runID})
	if err := run(c, step("读取任务", t.Tasks.LoadUnfinished)); err != nil || c.Task.Run == nil {
		return err
	}
	c.User = domain.User{ID: c.Task.Run.OwnerID()}
	c.Request.ConversationID, c.Request.MessageID = c.Task.Run.ConversationID(), c.Task.Run.MessageID()

	settled, err := t.Tasks.SettleCancelled(c)
	if err != nil {
		return err //nolint:wrapcheck // 错误里已经写明步骤
	}
	if settled {
		return t.finish(c)
	}
	settled, err = t.start(c)
	if err != nil {
		return err
	}
	if settled {
		return t.finish(c)
	}
	t.resumeQueue(c)
	if err := run(c,
		step("跟踪任务", func(c *domain.Ctx) error { return t.Tasks.Follow(c, func() error { return t.handle(c) }) }),
		step("读取结果", t.Tasks.Collect),
	); err != nil {
		return err
	}
	return t.finish(c)
}

// start 启动任务，已经启动过时只重新连接。settled 表示任务因为无法启动而结束。
func (t *Tracker) start(c *domain.Ctx) (settled bool, err error) {
	if t.Tasks.Started(c) {
		return false, run(c, step("补发取消", t.Tasks.SendCancel))
	}
	err = run(c,
		step("读取会话", t.Conversations.Load),
		step("读取消息", t.Messages.Load),
		step("创建工作目录", t.Workspaces.CreateForRun),
		step("保存工作目录", t.Conversations.SaveWorkspace),
		step("整理内容", t.Messages.Prepare),
		step("读取固定上下文", t.Tasks.LoadContext),
		step("读取同组会话", t.Conversations.LoadPeers),
		step("上传附件", func(c *domain.Ctx) error { return t.Files.Send(c, c.Chat.FileIDs) }),
		step("启动任务", t.Tasks.Launch),
	)
	if err != nil {
		if err = t.Tasks.LaunchFailed(c, err); err != nil {
			return false, err //nolint:wrapcheck // 返回原来的错误
		}
		return true, nil
	}
	return false, run(c, step("补发取消", t.Tasks.SendCancel))
}

// handle 处理一条运行事件。
func (t *Tracker) handle(c *domain.Ctx) error {
	return run(c,
		step("更新消息状态", t.Messages.FollowRun),
		step("更新排队的消息", func(c *domain.Ctx) error { return t.Messages.Delivered(c, c.Task.Event) }),
		step("保存运行中的消息", t.writeProgress),
		step("同步提问", t.Tasks.SyncInteraction),
		step("处理派发请求", t.serveDispatch),
		step("更新子会话卡片", t.followDispatch),
		step("转发事件", t.Tasks.Report),
		step("发布事件", t.Events.Publish),
		step("直接创建", t.createUnattended), // 会更新卡片，要等卡片发布以后
	)
}

// writeProgress 保存智能体在运行中发给用户的消息，放进它引用的产物。
func (t *Tracker) writeProgress(c *domain.Ctx) error {
	if c.Task.Event.Name != event.MessageSent {
		return nil
	}
	events, err := t.Tasks.RunEvents(c)
	if err != nil {
		return err //nolint:wrapcheck // 错误里已经写明步骤
	}
	return t.Messages.WriteProgress(c, c.Task.Event, task.ArtifactsOf(events)) //nolint:wrapcheck // 同上
}

// finish 保存回复并发布结束事件，最后才把任务标记为结束，中途失败时会重新执行。
func (t *Tracker) finish(c *domain.Ctx) error {
	publish := step("发布事件", t.Events.Publish)
	if err := run(c,
		step("核对消息", t.checkMessages),
		step("读取产物", t.Tasks.LoadArtifacts),
		step("保存回复", t.Messages.WriteReply),
		publish,
		step("关闭提问", t.Tasks.CloseInteractions),
		publish,
		step("更新消息状态", t.Messages.FollowRun),
		step("通知任务结束", t.Tasks.Closed),
		publish,
		step("送回结果", t.returnResults),
		publish,
		step("保存任务", t.Tasks.Save),
		step("推送任务状态", t.Tasks.Broadcast),
		publish,
	); err != nil {
		return err
	}
	t.resumeQueue(c)
	return nil
}

// checkMessages 在任务结束时用完整的事件核对消息，避免断线时漏掉智能体读到的和发出的消息。
func (t *Tracker) checkMessages(c *domain.Ctx) error {
	awaiting, err := t.Messages.Awaiting(c)
	if err != nil || !awaiting && !t.Tasks.Disconnected(c) {
		return err //nolint:wrapcheck // 错误里已经写明步骤
	}
	events, err := t.Tasks.RunEvents(c)
	if err != nil {
		return err //nolint:wrapcheck // 同上
	}
	artifacts := task.ArtifactsOf(events)
	for _, e := range events {
		if err := errors.Join(t.Messages.Delivered(c, e), t.Messages.WriteProgress(c, e, artifacts)); err != nil {
			return err //nolint:wrapcheck // 同上
		}
	}
	return nil
}

// resumeQueue 在任务启动、重新连接和结束后处理排队的消息。失败不影响任务，由定时检查重试。
func (t *Tracker) resumeQueue(c *domain.Ctx) {
	if err := t.advanceQueue(c, c.Request.ConversationID); err != nil && c.Err() == nil {
		t.Logger.WarnContext(c, "advance message queue failed, will retry", "run_id", c.Request.RunID, "error", err)
	}
}
