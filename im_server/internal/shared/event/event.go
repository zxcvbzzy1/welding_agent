// Package event 定义推送给前端的业务事件。
package event

import "agenthub/internal/shared/clock"

// 会话事件流里的事件名称。运行产生的事件沿用 agent_flow 的名称。
const (
	MessageCreated      = "message.created"
	MessageRegenerated  = "message.regenerated"
	MessageAction       = "message.action"
	MessageUpdated      = "message.updated"
	MessageDeleted      = "message.deleted"
	ConversationCreated = "conversation.created"
	ConversationUpdated = "conversation.updated"
	FavoriteCreated     = "favorite.created"
	FavoriteUpdated     = "favorite.updated"
	FavoriteDeleted     = "favorite.deleted"
	FileDeleted         = "file.deleted"
	RunCreated          = "run.created"
	TaskUpdated         = "task.updated"
)

// MessageDelivered 是智能体读到一条运行中的消息时产生的运行事件，不进入会话事件流。
const MessageDelivered = "user.message.delivered"

// MessageSent 是智能体在运行中给用户发消息时产生的运行事件，保存成消息后用 MessageCreated 通知前端。
const MessageSent = "agent.message.sent"

// Event 是会话里的一条业务事件。ID 相同的事件只保存一次。
type Event struct {
	ID             string         `json:"event_id"`
	Name           string         `json:"name"`
	ConversationID string         `json:"conversation_id"`
	RunID          string         `json:"run_id"`
	MessageID      string         `json:"message_id"`
	AgentID        string         `json:"agent_id"`
	AgentName      string         `json:"agent_name"`
	ExecutionID    string         `json:"execution_id"`
	Payload        map[string]any `json:"payload"`
	CreatedAt      clock.Seconds  `json:"created_at"`
	// Transient 表示只推送不保存，用于可以重新查询的状态。
	Transient bool `json:"-"`
}
