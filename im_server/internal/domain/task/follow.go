package task

import (
	"errors"
	"fmt"
	"strings"
	"time"

	"agenthub/internal/domain"
	"agenthub/internal/infra/interfaces"
	"agenthub/internal/shared/event"
	"agenthub/internal/shared/fault"
	"agenthub/internal/shared/ident"
)

const (
	saveInterval  = time.Second
	cancelMessage = "用户中断"
	launchFailure = "任务启动失败，请稍后重试"
)

// errNotFinished 表示事件流提前断开，需要重新连接。
var errNotFinished = errors.New("run stream ended before the run finished")

// 这里是后台对任务的启动和跟踪。中途失败时可以从头再执行，会从保存的游标继续。

// LoadUnfinished 读取要跟踪的任务。任务不存在或已经结束时结束流程，Task.Run 为空。
func (s *Service) LoadUnfinished(c *domain.Ctx) error {
	record, err := s.deps.Runs.Get(c, c.Request.RunID)
	if fault.Is(err, fault.KindNotFound) || err == nil && !active(record.Status) {
		return domain.ErrDone
	}
	if err != nil {
		return fmt.Errorf("get run: %w", err)
	}
	c.Task.Run = &Run{data: record}
	return nil
}

// SettleCancelled 结束启动之前就被取消的任务，返回是否已经结束。
func (s *Service) SettleCancelled(c *domain.Ctx) (bool, error) {
	run, err := RunOf(c)
	if err != nil || !run.neverLaunched() {
		return false, err
	}
	s.settle(c, run, interfaces.RunSnapshot{Status: interfaces.RunCancelled, Error: cancelMessage})
	return true, nil
}

func (s *Service) settle(c *domain.Ctx, run *Run, snapshot interfaces.RunSnapshot) {
	run.settle(snapshot, s.now())
	c.Task.StatusChanged = true
}

// Started 判断是不是已经收到过事件，是的话只需要重新连接。
func (s *Service) Started(c *domain.Ctx) bool {
	run, err := RunOf(c)
	return err == nil && run.data.Cursor != ""
}

// Launch 在 agent_flow 里启动运行。编号固定，超时或重启后可以重复调用，不会执行两次。
func (s *Service) Launch(c *domain.Ctx) error {
	run, err := RunOf(c)
	if err != nil {
		return err
	}
	if c.Chat.Conversation == nil || c.Chat.Message == nil {
		return domain.Missing("Chat.Conversation 或 Chat.Message")
	}
	if run.data.WorkspaceID == "" {
		run.data.WorkspaceID = c.Chat.Conversation.WorkspaceID()
	}
	history := make([]interfaces.HistoryItem, 0, len(c.Chat.History))
	for _, turn := range c.Chat.History {
		history = append(history, interfaces.HistoryItem(turn))
	}
	if err := s.deps.Runs.MarkLaunched(c, run.ID(), run.data.WorkspaceID); err != nil {
		return fmt.Errorf("mark launched: %w", err)
	}
	peers, err := s.peers(c)
	if err != nil {
		return err
	}
	return wrap("start run", s.deps.Gateway.StartRun(c, interfaces.StartRequest{
		Run: run.data, Prompt: c.Chat.Prompt, UserQuestion: c.Chat.Question, History: history,
		PinnedContext: c.Pinned, Files: inputFiles(c.Asset.Inputs),
		// 子会话不能再派发，但可以和同一组的会话互相发消息。
		AllowDispatch: !c.Chat.Conversation.Dispatched(), Peers: peers,
	}))
}

// LaunchFailed 处理启动失败。暂时性错误原样返回，由后台重试；其他错误和等待太久的，直接结束任务。
func (s *Service) LaunchFailed(c *domain.Ctx, cause error) error {
	run, err := RunOf(c)
	if err != nil || c.Err() != nil {
		return cause
	}
	kind := fault.KindOf(cause)
	expired := s.now() > run.data.CreatedAt.Add(s.deps.LaunchWindow)
	if (kind == fault.KindUnavailable || kind == fault.KindTimeout || kind == fault.KindInternal) && !expired {
		return cause
	}
	s.deps.Logger.WarnContext(c, "launch run failed", "run_id", run.ID(), "error", cause)
	reason := fault.MessageOf(cause)
	if reason == "" {
		reason = launchFailure
	}
	// 请求可能已经到达，只是没有收到响应。
	if err := s.deps.Gateway.CancelRun(c, run.ID()); err != nil {
		s.deps.Logger.DebugContext(c, "cancel unlaunched run", "run_id", run.ID(), "error", err)
	}
	s.settle(c, run, interfaces.RunSnapshot{Status: interfaces.RunFailed, Error: reason})
	return nil
}

// SendCancel 补发启动过程中或断开期间记录的取消请求。
func (s *Service) SendCancel(c *domain.Ctx) error {
	latest, err := s.deps.Runs.Get(c, c.Request.RunID)
	if err != nil {
		return fmt.Errorf("reload run: %w", err)
	}
	if !latest.CancelRequested {
		return nil
	}
	if err := s.deps.Gateway.CancelRun(c, latest.ID); err != nil && !fault.Is(err, fault.KindNotFound) {
		return fmt.Errorf("cancel run: %w", err)
	}
	return nil
}

// Follow 接收运行事件，合并到任务后用 handle 处理，直到运行结束。
func (s *Service) Follow(c *domain.Ctx, handle func() error) error {
	run, err := RunOf(c)
	if err != nil {
		return err
	}
	savedAt := s.deps.Now()
	for item, err := range s.deps.Gateway.WatchRun(c, run.ID(), run.data.Cursor, "") {
		if err != nil {
			return fmt.Errorf("watch run: %w", err)
		}
		switch {
		case item.Kind == StreamReset:
			run.restart()
			continue
		case item.Kind == StreamEvent && runEvent(item.Event).terminal():
			// 结束事件要等回复保存后再发布。
			run.closedAt = item.Event.CreatedAt
			return nil
		case item.Kind == StreamEvent:
			if err := s.receive(c, run, item.Event, handle); err != nil {
				return err
			}
		}
		if item.Cursor == "" {
			continue
		}
		run.data.Cursor = item.Cursor
		// 游标保存得晚一些没有关系，重复的事件编号相同，只会保存一次。
		if now := s.deps.Now(); now.Sub(savedAt) >= saveInterval {
			if err := s.Save(c); err != nil {
				return err
			}
			savedAt = now
		}
	}
	return nil // 没有收到结束事件时，由 Collect 查询结果
}

func (s *Service) receive(c *domain.Ctx, run *Run, e interfaces.RunEvent, handle func() error) error {
	before := run.Status()
	c.Task.Event = domain.RunEvent(e)
	c.Task.Changed = run.apply(runEvent(e))
	c.Task.StatusChanged = run.Status() != before
	if c.Task.StatusChanged || c.Task.Changed && runEvent(e).confirmation() {
		if err := s.Save(c); err != nil {
			return err
		}
	}
	return handle()
}

// Save 保存任务的进度，不会清除取消标记。
func (s *Service) Save(c *domain.Ctx) error {
	run, err := RunOf(c)
	if err != nil {
		return err
	}
	run.data.UpdatedAt = s.now()
	return wrap("save run", s.deps.Runs.SaveProgress(c, run.data))
}

// Report 把运行事件变成会话的事件，并在任务变化时通知前端。
func (s *Service) Report(c *domain.Ctx) error {
	run, err := RunOf(c)
	if err != nil {
		return err
	}
	if e := runEvent(c.Task.Event); e.visible() {
		c.Emit(run.business(e))
	}
	if c.Task.Changed {
		return s.Broadcast(c)
	}
	return nil
}

// business 返回运行事件在会话里的格式。工具参数可能很大，审批时通过接口查询。
func (r *Run) business(e runEvent) event.Event {
	payload := make(map[string]any, len(e.Payload)+1)
	for key, value := range e.Payload {
		if key != "arguments" {
			payload[key] = value
		}
	}
	payload["message_id"] = r.data.MessageID
	return event.Event{
		ID: ident.Derive("run-event", e.ID), Name: e.Name, ConversationID: r.data.ConversationID, RunID: r.data.ID,
		MessageID: r.data.MessageID, AgentID: e.AgentID, AgentName: e.text("agent_name"), ExecutionID: e.ExecutionID,
		Payload: payload, CreatedAt: e.CreatedAt,
	}
}

// Broadcast 推送任务的当前状态，不保存，页面重新打开时会重新查询。
func (s *Service) Broadcast(c *domain.Ctx) error {
	run, err := RunOf(c)
	if err != nil {
		return err
	}
	view := run.View()
	view.Final = "" // 回复已经作为消息发送
	c.Emit(event.Event{Name: event.TaskUpdated, Transient: true, ConversationID: run.ConversationID(), RunID: run.ID(),
		MessageID: run.MessageID(), Payload: map[string]any{"task": view}})
	return nil
}

// Collect 读取运行结果并结束任务。运行还没有结束时返回错误，由后台重新连接。
func (s *Service) Collect(c *domain.Ctx) error {
	run, err := RunOf(c)
	if err != nil {
		return err
	}
	snapshot, err := s.deps.Gateway.GetRun(c, run.ID())
	if err != nil {
		return fmt.Errorf("get run result: %w", err)
	}
	if active(snapshot.Status) {
		return errNotFinished
	}
	s.settle(c, run, snapshot)
	return nil
}

// LoadArtifacts 读取运行过程中创建的产物，供回复引用。只有完成的任务才有回复。
func (s *Service) LoadArtifacts(c *domain.Ctx) error {
	run, err := RunOf(c)
	if err != nil || run.Status() != interfaces.RunFinished {
		return err
	}
	events, err := s.RunEvents(c)
	if err != nil {
		return err
	}
	c.Task.Artifacts = ArtifactsOf(events)
	return nil
}

// ArtifactsOf 从运行事件里找出创建的产物，先创建的在前。
func ArtifactsOf(events []domain.RunEvent) []domain.Artifact {
	var artifacts []domain.Artifact
	for _, e := range events {
		if data, ok := e.Payload["artifact"].(map[string]any); ok && strings.HasPrefix(e.Name, "artifacts.") {
			ref, _ := e.Payload["ref"].(string)
			artifacts = append(artifacts, domain.Artifact{Ref: ref, EventID: e.ID, RunID: e.RunID, AgentID: e.AgentID,
				CreatedAt: e.CreatedAt, Data: data})
		}
	}
	return artifacts
}

// Closed 发布任务的结束事件，每个任务只有一条。
func (s *Service) Closed(c *domain.Ctx) error {
	run, err := RunOf(c)
	if err != nil {
		return err
	}
	c.Emit(run.closing())
	return nil
}

func (r *Run) closing() event.Event {
	d := r.data
	payload := map[string]any{"run_id": d.ID, "message_id": d.MessageID, "status": d.Status}
	name := EventFinished
	if d.Status != interfaces.RunFinished {
		name = EventFailed
		payload["error"], payload["error_code"] = d.Error, d.ErrorCode
		payload["cancelled"] = d.Status == interfaces.RunCancelled
	}
	createdAt := d.FinishedAt
	if r.closedAt != 0 {
		createdAt = r.closedAt
	}
	return event.Event{
		ID: ident.Derive("run-closed", d.ID), Name: name, ConversationID: d.ConversationID, RunID: d.ID,
		MessageID: d.MessageID, AgentID: d.LeadAgentID, Payload: payload, CreatedAt: createdAt,
	}
}
