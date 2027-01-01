package chat

import (
	"context"
	"fmt"
	"strings"

	"agenthub/internal/domain"
	"agenthub/internal/shared/clock"
	"agenthub/internal/shared/event"
	"agenthub/internal/shared/ident"
)

// 这里是智能体在任务进行中发给用户的消息。它们和最终回复分开保存，任务停止或失败以后仍然保留。

// WriteProgress 处理一条运行事件：智能体给用户发消息时，保存到会话里，时间是发出的时间。重复处理没有影响。
// artifacts 是到目前为止的产物，消息里引用了的才显示。
func (s *MessageService) WriteProgress(c *domain.Ctx, e domain.RunEvent, artifacts []domain.Artifact) error {
	if e.Name != event.MessageSent {
		return nil
	}
	task := c.Task.Run
	if task == nil {
		return domain.Missing("Task.Run")
	}
	parts := s.Compose(strings.TrimSpace(TextOf(e.Payload, "text")), artifacts).Parts
	if len(parts) == 0 {
		return nil
	}
	replyTo, err := s.answered(c, task.ID(), e.CreatedAt)
	if err != nil {
		return err
	}
	message, created, err := s.SaveSystem(c, SystemDraft{
		ID: ident.Derive("run-message", e.ID), ConversationID: task.ConversationID(), SenderType: SenderAgent,
		SenderID: task.LeadAgentID(), RunID: task.ID(), ReplyTo: replyTo, Status: StatusFinished, CreatedAt: e.CreatedAt,
		Parts: parts, Metadata: map[string]any{"source": SourceProgress},
	})
	if err != nil {
		return err
	}
	if created {
		if err := s.deps.Conversations.Touch(c, task.ConversationID(), e.CreatedAt); err != nil {
			return fmt.Errorf("touch conversation: %w", err)
		}
	}
	s.Announce(c, message, createdID(message))
	return nil
}

// answered 返回智能体在 at 发出的消息答复的是哪一条：上次发消息以后，正好读到用户的一条新消息时才能确定，否则为空。
func (s *MessageService) answered(ctx context.Context, runID string, at clock.Seconds) (string, error) {
	messages, err := s.ListByRun(ctx, runID)
	if err != nil {
		return "", err
	}
	var last clock.Seconds
	for _, one := range messages {
		if one.Source() == SourceProgress && one.data.CreatedAt < at {
			last = max(last, one.data.CreatedAt)
		}
	}
	var found []string
	for _, one := range messages {
		read := one.data.CreatedAt
		if one.data.Status == StatusDelivered && !one.automatic() && read > last && read <= at {
			found = append(found, one.ID())
		}
	}
	if len(found) != 1 {
		return "", nil
	}
	return found[0], nil
}
