package fake

import (
	"context"
	"errors"
	"io"
	"iter"
	"maps"
	"slices"
	"strings"

	"agenthub/internal/infra/interfaces"
	"agenthub/internal/shared/fault"
)

// AgentFlow 代替 agent_flow 服务。测试先设置要返回的内容，再检查收到的调用。
type AgentFlow struct {
	interfaces.AgentCatalog
	interfaces.WorkspaceGateway
	interfaces.DeploymentGateway

	Agents []interfaces.AgentRecord
	// Stream 是运行事件，StreamErr 让事件流在最后断开。
	Stream    []interfaces.StreamItem
	StreamErr error
	Result    interfaces.RunSnapshot
	StartErr  error
	EventsErr error // 让 ListRunEvents 失败
	DeleteErr error
	// CreateErr 和 ResolveErr 让创建智能体和处理审批失败。
	CreateErr  error
	ResolveErr error
	Questions  map[string]map[string]any

	Started    []interfaces.StartRequest
	Decisions  []interfaces.Decision
	Cancelled  []string
	Deleted    []string
	Uploaded   []string
	Workspaces map[string]bool
	Written    map[string]string
	Ratings    map[string]string
	Exports    []interfaces.TrainingQuery
	// Remembered 是在会话里记住的审批，Permissions 是每个会话的审批设置，
	// Released 是修改设置时进行中的任务。
	Remembered  []string
	Released    []string
	Permissions map[string]interfaces.Permissions
	// Sent 是交给运行的消息；SendErr 让发送失败；Read 是智能体已经读到的消息。
	Sent    []interfaces.RunMessage
	SendErr error
	Read    map[string]bool
	// Previews 是点云和仿真的内容，键是「用户/编号」。
	Previews map[string]string
}

// NewAgentFlow 创建只有内置智能体的 agent_flow。
func NewAgentFlow() *AgentFlow {
	return &AgentFlow{Questions: map[string]map[string]any{}, Workspaces: map[string]bool{}, Written: map[string]string{},
		Ratings: map[string]string{}, Permissions: map[string]interfaces.Permissions{}, Read: map[string]bool{},
		Agents: []interfaces.AgentRecord{{ID: "default_executor", Type: "executor"}, {ID: "default_planner", Type: "planner"},
			{ID: "helper", Type: "executor"}}}
}

// ListAgents 实现 interfaces.AgentCatalog。
func (f *AgentFlow) ListAgents(context.Context, string) ([]interfaces.AgentRecord, error) {
	return f.Agents, nil
}

// CreateAgent 实现 interfaces.AgentCatalog。编号相同时返回已有的智能体。
func (f *AgentFlow) CreateAgent(_ context.Context, userID string, draft interfaces.AgentDraft) (interfaces.AgentRecord, error) {
	if f.CreateErr != nil {
		return interfaces.AgentRecord{}, f.CreateErr
	}
	for _, one := range f.Agents {
		if one.ID == draft.ID {
			return one, nil
		}
	}
	created := interfaces.AgentRecord{ID: draft.ID, Name: draft.Name, Type: draft.Type, RolePrompt: draft.RolePrompt,
		Metadata: draft.Metadata, OwnerID: userID, ToolNames: draft.Tools.Names}
	f.Agents = append(f.Agents, created)
	return created, nil
}

// DeleteAgent 实现 interfaces.AgentCatalog。
func (f *AgentFlow) DeleteAgent(_ context.Context, _, id string) error {
	f.Agents = slices.DeleteFunc(f.Agents, func(one interfaces.AgentRecord) bool { return one.ID == id })
	return nil
}

// StartRun 实现 interfaces.RunGateway。
func (f *AgentFlow) StartRun(_ context.Context, request interfaces.StartRequest) error {
	f.Started = append(f.Started, request)
	return f.StartErr
}

// GetRun 实现 interfaces.RunGateway。
func (f *AgentFlow) GetRun(context.Context, string) (interfaces.RunSnapshot, error) {
	return f.Result, nil
}

// CancelRun 实现 interfaces.RunGateway。
func (f *AgentFlow) CancelRun(_ context.Context, id string) error {
	f.Cancelled = append(f.Cancelled, id)
	return nil
}

// DeleteRun 实现 interfaces.RunGateway。
func (f *AgentFlow) DeleteRun(_ context.Context, id string) error {
	if f.DeleteErr != nil {
		return f.DeleteErr
	}
	f.Deleted = append(f.Deleted, id)
	return fault.NotFound("运行不存在")
}

// SendRunMessage 实现 interfaces.RunGateway。编号相同的只接收一次。
func (f *AgentFlow) SendRunMessage(_ context.Context, _ string, message interfaces.RunMessage) error {
	if f.SendErr != nil {
		return f.SendErr
	}
	if !slices.ContainsFunc(f.Sent, func(old interfaces.RunMessage) bool { return old.ID == message.ID }) {
		f.Sent = append(f.Sent, message)
	}
	return nil
}

// WithdrawRunMessage 实现 interfaces.RunGateway。
func (f *AgentFlow) WithdrawRunMessage(_ context.Context, _, messageID string) (bool, error) {
	return !f.Read[messageID], f.SendErr
}

// RateRun 实现 interfaces.RunGateway。
func (f *AgentFlow) RateRun(_ context.Context, id, _, rating string) error {
	f.Ratings[id] = rating
	return nil
}

// PreviewTrainingExport 实现 interfaces.TrainingExports。
func (f *AgentFlow) PreviewTrainingExport(_ context.Context, _ string, query interfaces.TrainingQuery) (map[string]any, error) {
	f.Exports = append(f.Exports, query)
	return map[string]any{"rows": len(query.RunIDs)}, nil
}

// ExportTrainingData 实现 interfaces.TrainingExports。
func (f *AgentFlow) ExportTrainingData(_ context.Context, _ string, query interfaces.TrainingQuery) (io.ReadCloser, error) {
	f.Exports = append(f.Exports, query)
	return io.NopCloser(strings.NewReader("zip")), nil
}

// WatchRun 实现 interfaces.RunGateway。
func (f *AgentFlow) WatchRun(context.Context, string, string, string) iter.Seq2[interfaces.StreamItem, error] {
	return func(yield func(interfaces.StreamItem, error) bool) {
		for _, item := range f.Stream {
			item.Event.Payload = maps.Clone(item.Event.Payload)
			if !yield(item, nil) {
				return
			}
		}
		if f.StreamErr != nil {
			yield(interfaces.StreamItem{}, f.StreamErr)
		}
	}
}

// ListRunEvents 实现 interfaces.RunGateway。
func (f *AgentFlow) ListRunEvents(context.Context, string) ([]interfaces.RunEvent, error) {
	events := []interfaces.RunEvent{}
	for _, item := range f.Stream {
		if item.Kind == interfaces.StreamEvent {
			events = append(events, item.Event)
		}
	}
	return events, f.EventsErr
}

// GetContextUsage 实现 interfaces.RunGateway。
func (f *AgentFlow) GetContextUsage(context.Context, string) ([]map[string]any, error) {
	return nil, nil
}

// GetContextSnapshot 实现 interfaces.RunGateway。
func (f *AgentFlow) GetContextSnapshot(_ context.Context, runID, agentID string) (map[string]any, error) {
	return map[string]any{"run_id": runID, "agent_id": agentID}, nil
}

// ListConfirmations 实现 interfaces.ConfirmationGateway。
func (f *AgentFlow) ListConfirmations(context.Context, string) ([]map[string]any, error) {
	return slices.Collect(maps.Values(f.Questions)), nil
}

// ResolveConfirmation 实现 interfaces.ConfirmationGateway。
func (f *AgentFlow) ResolveConfirmation(_ context.Context, _, id string, decision interfaces.Decision) (map[string]any, error) {
	if f.ResolveErr != nil {
		return nil, f.ResolveErr
	}
	f.Decisions = append(f.Decisions, decision)
	item := f.Questions[id]
	delete(f.Questions, id)
	return item, nil
}

// AnswerQuestion 实现 interfaces.ConfirmationGateway。只有第一次回答有效。
func (f *AgentFlow) AnswerQuestion(_ context.Context, _, id string, answers []interfaces.QuestionReply,
	files []interfaces.InputFile) (map[string]any, error) {
	item, found := f.Questions[id]
	if !found {
		return nil, fault.NotFound("提问不存在")
	}
	if item["answer"] != nil {
		return item, nil
	}
	replies, attachments := []any{}, []any{}
	for _, one := range answers {
		replies = append(replies, map[string]any{"question": one.QuestionID, "selected_options": one.Selected, "text": one.Text})
	}
	for _, one := range files {
		attachments = append(attachments, map[string]any{"file_id": one.FileID})
	}
	item["status"], item["answer"] = "answered", map[string]any{"answers": replies, "attachments": attachments}
	return item, nil
}

// Upload 实现 interfaces.InputFileGateway。
func (f *AgentFlow) Upload(_ context.Context, _ string, files []interfaces.FileRecord) error {
	for _, one := range files {
		f.Uploaded = append(f.Uploaded, one.ID)
	}
	return nil
}

// DeleteInputFile 实现 interfaces.InputFileGateway。
func (f *AgentFlow) DeleteInputFile(context.Context, string, string) error { return f.DeleteErr }

// CreateWorkspace 实现 interfaces.WorkspaceGateway。
func (f *AgentFlow) CreateWorkspace(_ context.Context, _, path string) (string, error) {
	if path == "/missing" {
		return "", fault.Invalid("目录不存在")
	}
	id := "managed"
	if path != "" {
		id = "custom"
	}
	f.Workspaces[id] = true
	return id, nil
}

// DeleteWorkspace 实现 interfaces.WorkspaceGateway。
func (f *AgentFlow) DeleteWorkspace(_ context.Context, _, id string) error {
	if !f.Workspaces[id] {
		return fault.NotFound("工作目录不存在")
	}
	delete(f.Workspaces, id)
	return nil
}

// WriteFile 实现 interfaces.WorkspaceGateway。
func (f *AgentFlow) WriteFile(_ context.Context, ref interfaces.WorkspaceRef, path string, content io.Reader) error {
	raw, err := io.ReadAll(content)
	f.Written[ref.ID+"/"+path] = string(raw)
	return err //nolint:wrapcheck // 测试替身
}

// ErrDisconnected 用来模拟事件流断开。
var ErrDisconnected = errors.New("connection reset")
