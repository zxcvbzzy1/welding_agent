package chat

import (
	"context"
	"fmt"
	"strings"

	"agenthub/internal/domain"
	"agenthub/internal/infra/interfaces"
	"agenthub/internal/shared/event"
	"agenthub/internal/shared/fault"
	"agenthub/internal/shared/ident"
)

// 这里是消息和任务配合的部分：为任务准备内容，让消息状态跟随任务，保存智能体的回复。

const (
	historyLimit   = 100
	referenceLimit = 2000
	emptyReply     = "已完成"
)

// Load 读取要启动任务的消息，并确认它可以启动。会话要先读取。
func (s *MessageService) Load(c *domain.Ctx) error {
	conversation, err := ConversationOf(c)
	if err != nil {
		return err
	}
	message, err := s.get(c, c.Request.MessageID)
	if err != nil {
		return err
	}
	if message.ConversationID() != conversation.ID() {
		return fault.NotFound("消息不存在")
	}
	c.Chat.Message = message
	return message.runnable()
}

// Assign 把新任务关联到消息。消息已经被另一个请求启动时，重新读取消息并结束流程。
func (s *MessageService) Assign(c *domain.Ctx) error {
	message, err := MessageOf(c)
	if err != nil {
		return err
	}
	if c.Task.Run == nil {
		return domain.Missing("Task.Run")
	}
	runID, status := c.Task.Run.ID(), c.Task.Run.Status()
	previous, waited := message.RunID(), message.waiting()
	to := interfaces.Placement{RunID: runID, Status: status, CreatedAt: s.arrival(message)}
	assigned, err := s.deps.Messages.AssignRun(c, message.ID(), previous, to)
	if err != nil {
		return fmt.Errorf("assign run: %w", err)
	}
	if assigned {
		message.follow(runID, status)
		if !waited {
			return s.carry(c, previous, runID)
		}
		message.data.CreatedAt = to.CreatedAt
		s.Announce(c, message, stateID(message))
		return nil
	}
	saved, err := s.get(c, message.ID())
	if err != nil {
		return err
	}
	c.Chat.Message = saved
	return domain.ErrDone
}

// RemoveReplies 删除上一次任务产生的消息，准备重新生成。用户在任务进行中补充的消息会保留。
func (s *MessageService) RemoveReplies(c *domain.Ctx) error {
	message, err := MessageOf(c)
	if err != nil || message.RunID() == "" {
		return err
	}
	records, err := s.deps.Messages.ListByRun(c, message.RunID())
	if err != nil {
		return fmt.Errorf("list replies: %w", err)
	}
	for _, record := range records {
		if record.ID == message.ID() || record.Status == StatusDelivered {
			continue
		}
		if err := s.deps.Messages.Delete(c, record.ID); err != nil {
			return fmt.Errorf("delete reply: %w", err)
		}
	}
	return nil
}

// Regenerated 通知前端去掉上一次的回复。
func (s *MessageService) Regenerated(c *domain.Ctx) error {
	message, err := MessageOf(c)
	if err != nil || message.RunID() == "" {
		return err
	}
	c.Emit(event.Event{Name: event.MessageRegenerated, ConversationID: message.ConversationID(), MessageID: message.ID(),
		Payload: map[string]any{"message_id": message.ID(), "previous_run_id": message.RunID()}})
	return nil
}

// Prepare 整理启动任务的内容：之前的消息、被回复和引用的消息，以及用到的附件。
// 重新执行时，还包括上一次任务进行中补充的消息。
func (s *MessageService) Prepare(c *domain.Ctx) error {
	message, err := MessageOf(c)
	if err != nil {
		return err
	}
	records, err := s.deps.Messages.ListBefore(c, message.data, historyLimit)
	if err != nil {
		return fmt.Errorf("list history: %w", err)
	}
	for _, old := range s.restoreAll(records) {
		if turn, useful := old.turn(); useful {
			c.Chat.History = append(c.Chat.History, turn)
		}
	}
	if err := s.PrepareText(c); err != nil {
		return err
	}
	c.Chat.Question = message.Text()
	supplements, err := s.supplements(c, message.RunID())
	if err != nil {
		return err
	}
	for _, one := range supplements {
		text, files, err := s.quoted(c, one)
		if err != nil {
			return err
		}
		c.Chat.Prompt += "\n\n" + supplementTitle + "\n" + text
		c.Chat.Question += "\n\n" + one.Text()
		c.Chat.FileIDs = append(c.Chat.FileIDs, files...)
	}
	return nil
}

// PrepareText 整理一条消息自己的内容：文字、被回复和引用的消息，以及用到的附件。
func (s *MessageService) PrepareText(c *domain.Ctx) error {
	message, err := MessageOf(c)
	if err != nil {
		return err
	}
	c.Chat.Prompt, c.Chat.FileIDs, err = s.quoted(c, message)
	return err
}

// quoted 返回消息的文字，前面加上被回复和引用的内容，以及这些消息用到的附件。
func (s *MessageService) quoted(ctx context.Context, message *Message) (text string, fileIDs []string, err error) {
	fileIDs = message.FileIDs()
	var blocks []string
	for _, ref := range []struct{ label, id string }{{"回复", message.data.ReplyTo}, {"引用", message.data.QuoteOf}} {
		source, err := s.reference(ctx, message, ref.id)
		if err != nil {
			return "", nil, err
		}
		if source == nil {
			continue
		}
		fileIDs = append(fileIDs, source.FileIDs()...)
		if text := clip(source.contextText()); text != "" {
			blocks = append(blocks, fmt.Sprintf("【%s %s】\n%s", ref.label, source.senderName(), text))
		}
	}
	if len(blocks) == 0 {
		return message.Text(), fileIDs, nil
	}
	return strings.Join(blocks, "\n\n") + "\n\n【本条消息】\n" + message.Text(), fileIDs, nil
}

// reference 读取被回复或引用的消息，已经删除或不在同一个会话时返回 nil。
func (s *MessageService) reference(ctx context.Context, message *Message, id string) (*Message, error) {
	if id == "" {
		return nil, nil
	}
	source, err := s.get(ctx, id)
	if fault.Is(err, fault.KindNotFound) || err == nil && source.ConversationID() != message.ConversationID() {
		return nil, nil
	}
	return source, err
}

func clip(text string) string {
	runes := []rune(text)
	if len(runes) <= referenceLimit {
		return text
	}
	return string(runes[:referenceLimit]) + "\n…（引用内容已截断）"
}

// FollowRun 在任务状态变化后更新消息的状态。
func (s *MessageService) FollowRun(c *domain.Ctx) error {
	if c.Task.Run == nil {
		return domain.Missing("Task.Run")
	}
	if !c.Task.StatusChanged {
		return nil
	}
	if err := s.deps.Messages.SetRunStatus(c, c.Task.Run.MessageID(), c.Task.Run.ID(), c.Task.Run.Status()); err != nil {
		return fmt.Errorf("set message status: %w", err)
	}
	return nil
}

// replyID 由任务推导回复的编号，重复保存时使用已有的消息。
func replyID(runID string) string { return ident.Derive("run-reply", runID) }

// WriteReply 在任务完成后保存智能体的回复。失败和取消的任务没有回复。
func (s *MessageService) WriteReply(c *domain.Ctx) error {
	task := c.Task.Run
	if task == nil {
		return domain.Missing("Task.Run")
	}
	if task.Status() != interfaces.RunFinished {
		return nil
	}
	content := s.Compose(strings.TrimSpace(task.Final()), c.Task.Artifacts)
	if len(content.Parts) == 0 {
		content.Parts = []Part{{Type: PartText, Text: emptyReply}}
	}
	rest, err := s.unplacedParts(c, task.ID(), content.Rest)
	if err != nil {
		return err
	}
	now := s.deps.now()
	reply, created, err := s.SaveSystem(c, SystemDraft{
		ID: replyID(task.ID()), ConversationID: task.ConversationID(), SenderType: SenderAgent,
		SenderID: task.LeadAgentID(), RunID: task.ID(), ReplyTo: task.MessageID(), Status: StatusFinished, CreatedAt: now,
		Parts:    append(content.Parts, rest...),
		Metadata: map[string]any{"source": SourceReply, "reply_to": task.MessageID(), "mode": task.Mode()},
	})
	if err != nil {
		return err
	}
	if created {
		if err := s.deps.Conversations.Touch(c, task.ConversationID(), now); err != nil {
			return fmt.Errorf("touch conversation: %w", err)
		}
	}
	s.Announce(c, reply, createdID(reply))
	return nil
}

// Find 返回指定编号的消息，没有时返回 nil。
func (s *MessageService) Find(ctx context.Context, id string) (*Message, error) {
	message, err := s.get(ctx, id)
	if fault.Is(err, fault.KindNotFound) {
		return nil, nil
	}
	return message, err
}

// SaveSystem 按固定编号保存系统写入的消息。已经保存过时返回已有的消息，created 为 false。
func (s *MessageService) SaveSystem(c *domain.Ctx, draft SystemDraft) (message *Message, created bool, err error) {
	saved, err := s.Find(c, draft.ID)
	if err != nil || saved != nil {
		return saved, false, err
	}
	message = newSystemMessage(draft, s.deps.types())
	err = s.deps.Messages.Insert(c, message.data)
	if fault.Is(err, fault.KindConflict) {
		message, err = s.get(c, draft.ID)
		return message, false, err
	}
	if err != nil {
		return nil, false, fmt.Errorf("insert system message: %w", err)
	}
	return message, true, nil
}

// ReplaceMetadata 替换消息的附加信息。
func (s *MessageService) ReplaceMetadata(ctx context.Context, message *Message, metadata map[string]any) error {
	if err := s.deps.Messages.SetMetadata(ctx, message.ID(), metadata); err != nil {
		return fmt.Errorf("set message metadata: %w", err)
	}
	message.data.Metadata = metadata
	return nil
}

// ListByRun 返回一个任务的全部消息，包括启动它的用户消息。
func (s *MessageService) ListByRun(ctx context.Context, runID string) ([]*Message, error) {
	records, err := s.deps.Messages.ListByRun(ctx, runID)
	if err != nil {
		return nil, fmt.Errorf("list run messages: %w", err)
	}
	return s.restoreAll(records), nil
}
