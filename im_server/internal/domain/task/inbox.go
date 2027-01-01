package task

import (
	"context"
	"fmt"

	"agenthub/internal/domain"
	"agenthub/internal/infra/interfaces"
	"agenthub/internal/shared/fault"
)

// 这里是任务进行中收到的新消息。

// Active 返回会话里进行中的任务，没有时返回 nil。会话的归属由 flow 检查。
func (s *Service) Active(ctx context.Context, conversationID string) (*Run, error) {
	record, err := s.deps.Runs.FindActive(ctx, conversationID)
	if fault.Is(err, fault.KindNotFound) {
		return nil, nil
	}
	if err != nil {
		return nil, fmt.Errorf("find active run: %w", err)
	}
	return &Run{data: record}, nil
}

// Stopped 判断任务是不是失败或取消了。任务不存在时返回 false。
func (s *Service) Stopped(ctx context.Context, id string) (bool, error) {
	record, err := s.deps.Runs.Get(ctx, id)
	if fault.Is(err, fault.KindNotFound) {
		return false, nil
	}
	if err != nil {
		return false, fmt.Errorf("get run: %w", err)
	}
	return (&Run{data: record}).stopped(), nil
}

// SendMessage 把排队的消息交给运行，重复发送没有影响。
func (s *Service) SendMessage(c *domain.Ctx) error {
	message := c.Chat.Message
	if message == nil {
		return domain.Missing("Chat.Message")
	}
	return wrap("send run message", s.deps.Gateway.SendRunMessage(c, message.RunID(), interfaces.RunMessage{
		ID: message.ID(), Text: c.Chat.Prompt, Source: message.Source(), Files: inputFiles(c.Asset.Inputs)}))
}

// WithdrawMessage 从运行里撤回消息。智能体已经读到时返回冲突；运行还没有启动或已经结束时，不会再读到。
func (s *Service) WithdrawMessage(c *domain.Ctx) error {
	message := c.Chat.Message
	if message == nil {
		return domain.Missing("Chat.Message")
	}
	if message.RunID() == "" {
		return nil
	}
	withdrawn, err := s.deps.Gateway.WithdrawRunMessage(c, message.RunID(), message.ID())
	if fault.Is(err, fault.KindNotFound) {
		return nil
	}
	if err != nil {
		return fmt.Errorf("withdraw run message: %w", err)
	}
	if !withdrawn {
		return fault.Conflict("智能体已经读到这条消息，不能撤回")
	}
	return nil
}

// Disconnected 判断事件流是不是在运行结束之前断开，断开以后的事件没有处理过。
func (s *Service) Disconnected(c *domain.Ctx) bool {
	run, err := RunOf(c)
	return err == nil && run.data.Cursor != "" && run.closedAt == 0
}

// RunEvents 返回运行的全部事件。失败和取消的任务可能没有启动过，读取失败时返回空。
func (s *Service) RunEvents(c *domain.Ctx) ([]domain.RunEvent, error) {
	run, err := RunOf(c)
	if err != nil {
		return nil, err
	}
	items, err := s.deps.Gateway.ListRunEvents(c, run.ID())
	if err != nil && run.stopped() && c.Err() == nil {
		s.deps.Logger.WarnContext(c, "list events of stopped run failed", "run_id", run.ID(), "error", err)
		return nil, nil
	}
	if err != nil {
		return nil, fmt.Errorf("list run events: %w", err)
	}
	events := make([]domain.RunEvent, 0, len(items))
	for _, item := range items {
		events = append(events, domain.RunEvent(item))
	}
	return events, nil
}
