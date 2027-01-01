// Package task 是任务业务：选择智能体，启动、跟踪和控制任务。
//
// 一条消息启动一个任务，对应 agent_flow 里的一次运行。
package task

import (
	"slices"
	"strings"

	"agenthub/internal/infra/interfaces"
	"agenthub/internal/shared/clock"
)

const promptPreview = 200

// Run 是一个任务。
type Run struct {
	data interfaces.RunRecord
	// closedAt 是运行结束事件的时间，没有收到时为 0。
	closedAt clock.Seconds
	// replaces 是消息之前的任务编号。
	replaces string
}

// draft 是新建任务的内容。
type draft struct {
	id, conversationID, messageID, ownerID string
	mode, text                             string
	memoryWrite                            bool
	knowledge                              interfaces.KnowledgeScope
	lineup                                 Lineup
}

func newRun(d draft, now clock.Seconds) *Run {
	return &Run{data: interfaces.RunRecord{
		ID: d.id, ConversationID: d.conversationID, MessageID: d.messageID, OwnerID: d.ownerID, Mode: d.mode,
		Prompt: clip(d.text, promptPreview), LeadAgentID: d.lineup.LeadID, AvailableAgents: d.lineup.Available,
		RequiredAgents: d.lineup.Required, MemoryWrite: d.memoryWrite, Knowledge: d.knowledge, Status: interfaces.RunPending,
		Agents: []interfaces.CardRecord{}, CreatedAt: now, UpdatedAt: now,
	}}
}

// ID 返回编号。
func (r *Run) ID() string { return r.data.ID }

// ConversationID 返回所在的会话。
func (r *Run) ConversationID() string { return r.data.ConversationID }

// MessageID 返回启动任务的消息。
func (r *Run) MessageID() string { return r.data.MessageID }

// OwnerID 返回启动任务的用户。
func (r *Run) OwnerID() string { return r.data.OwnerID }

// WorkspaceID 返回使用的工作目录，启动之前可能为空。
func (r *Run) WorkspaceID() string { return r.data.WorkspaceID }

// LeadAgentID 返回主智能体。
func (r *Run) LeadAgentID() string { return r.data.LeadAgentID }

// Mode 返回执行方式。
func (r *Run) Mode() string { return r.data.Mode }

// Status 返回状态。
func (r *Run) Status() string { return r.data.Status }

// Final 返回最后的回答。
func (r *Run) Final() string { return r.data.Final }

// Active 判断任务是否还在进行。
func (r *Run) Active() bool { return active(r.data.Status) }

func active(status string) bool {
	return status == interfaces.RunPending || status == interfaces.RunRunning
}

// ReaderID 返回能读到新消息的运行编号。正在取消时为空，新消息留给下一轮。
func (r *Run) ReaderID() string {
	if r.data.CancelRequested {
		return ""
	}
	return r.data.ID
}

// apply 把一条运行事件合并到任务，返回界面是否需要更新。
func (r *Run) apply(e runEvent) bool {
	switch {
	case e.Name == EventStarted:
		r.data.Status = interfaces.RunRunning
		return true
	case e.Name == eventTaskUpdated:
		r.applyTask(e)
		return true
	case e.isPlan():
		r.applyPlan(e)
		return true
	}
	return e.AgentID != "" && r.applyCard(e)
}

func (r *Run) applyTask(e runEvent) {
	if e.text("status") == interfaces.RunRunning {
		r.data.Status = interfaces.RunRunning
	}
	if health, ok := e.Payload["execution_health"].(map[string]any); ok {
		r.data.Health = health
	}
}

func (r *Run) applyPlan(e runEvent) {
	if plan, ok := e.Payload["plan"].(map[string]any); ok && len(plan) > 0 {
		r.data.Plan = plan
	}
	step, _ := e.Payload["step"].(map[string]any)
	executor, _ := step["executor_id"].(string)
	title, _ := step["title"].(string)
	if e.Name == eventStepStarted && executor != "" {
		r.card(executor).Step = clip(strings.TrimSpace(title), maxStep)
	}
}

// restart 清空由事件得到的内容，准备从头接收。
func (r *Run) restart() { r.data.Agents, r.data.Cursor = nil, "" }

// requestCancel 记录用户要求取消。
func (r *Run) requestCancel() { r.data.CancelRequested = true }

// stopped 判断任务是不是失败或取消了。
func (r *Run) stopped() bool {
	return r.data.Status == interfaces.RunFailed || r.data.Status == interfaces.RunCancelled
}

// neverLaunched 判断任务是否在启动之前就被取消。
func (r *Run) neverLaunched() bool { return !r.data.Launched && r.data.CancelRequested }

// settle 用运行结果结束任务，并关闭还显示为进行中的卡片。
func (r *Run) settle(s interfaces.RunSnapshot, now clock.Seconds) {
	d := &r.data
	d.Status, d.Final, d.Error, d.ErrorCode = s.Status, s.Final, s.Error, s.ErrorCode
	d.CancelRequested = d.CancelRequested || s.CancelRequested
	if d.CancelRequested && d.Status == interfaces.RunFailed {
		d.Status = interfaces.RunCancelled // 取消之后才出现的失败，对用户来说就是已经取消
	}
	if len(s.Plan) > 0 {
		d.Plan = s.Plan
	}
	d.Health, d.StartedAt, d.FinishedAt = s.Health, s.StartedAt, s.FinishedAt
	if d.FinishedAt == 0 {
		d.FinishedAt = now
	}
	for i := range d.Agents {
		(*card)(&d.Agents[i]).settle(d.Status)
	}
}

func clip(text string, limit int) string {
	runes := []rune(text)
	if len(runes) <= limit {
		return text
	}
	return string(runes[:limit]) + "…"
}

func present[T any](values []T) []T {
	if values == nil {
		return []T{}
	}
	return slices.Clone(values)
}
