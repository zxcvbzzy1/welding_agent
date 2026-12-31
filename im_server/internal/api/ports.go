// Package api 提供 HTTP 接口：解析请求、鉴权，并把业务错误转成状态码。
//
// 只涉及一个业务的请求直接调用业务服务，跨业务的请求调用 flow。
package api

import (
	"context"
	"encoding/json"
	"io"
	"iter"

	"agenthub/internal/domain"
	"agenthub/internal/domain/agent"
	"agenthub/internal/domain/asset"
	"agenthub/internal/domain/chat"
	"agenthub/internal/domain/identity"
	"agenthub/internal/domain/notification"
	"agenthub/internal/domain/task"
	"agenthub/internal/flow"
)

// AuthService 是鉴权接口需要的业务能力。
type AuthService interface {
	Register(ctx context.Context, in identity.Registration) (identity.Login, error)
	Login(ctx context.Context, login, password string) (identity.Login, error)
	Authenticate(ctx context.Context, token string) (*identity.User, error)
	Logout(ctx context.Context, token string) error
}

// Pinger 检查一个外部依赖是否可用。
type Pinger interface {
	Ping(ctx context.Context) error
}

// Flows 是跨业务的流程。
type Flows interface {
	ConversationFlows
	MessageFlows
	TaskFlows
	PermissionFlows
	EditFlows
	TrainingFlows
	MemoryFlows
}

// ConversationFlows 修改和删除会话，并订阅事件。
type ConversationFlows interface {
	CreateConversation(ctx context.Context, userID string, draft chat.ConversationDraft) (chat.ConversationView, error)
	UpdateConversation(ctx context.Context, userID, id string, changes chat.ConversationChanges) (chat.ConversationView, error)
	DeleteConversation(ctx context.Context, userID, id string) error
	ImportWorkspace(ctx context.Context, userID, conversationID string, files []agent.ImportFile) (chat.ConversationView, error)
	Subscribe(ctx context.Context, userID, conversationID, cursor string) (iter.Seq2[notification.Frame, error], error)
	DeleteAgent(ctx context.Context, userID, agentID string) error
}

// MessageFlows 发送和查询消息，管理收藏，删除附件。
type MessageFlows interface {
	PostMessage(ctx context.Context, userID string, draft chat.MessageDraft) (chat.MessageView, error)
	ListMessages(ctx context.Context, userID, conversationID, beforeID string, limit int) (flow.MessagePage, error)
	// WithdrawMessage 撤回还没有送达的消息，返回它的内容。
	WithdrawMessage(ctx context.Context, userID, messageID string) (chat.MessageView, error)
	RecordAction(ctx context.Context, userID, messageID, kind string, payload map[string]any) (chat.ActionView, error)
	RateMessage(ctx context.Context, userID, messageID, rating string) (chat.MessageView, error)
	CreateFavorite(ctx context.Context, userID, conversationID, title, content string) (chat.FavoriteView, error)
	FavoriteMessage(ctx context.Context, userID, messageID, title string) (chat.FavoriteView, error)
	UpdateFavorite(ctx context.Context, userID, id string, changes chat.FavoriteChanges) (chat.FavoriteView, error)
	DeleteFavorite(ctx context.Context, userID, id string) error
	DeleteFile(ctx context.Context, userID, id string) (asset.FileView, error)
}

// TaskFlows 启动任务，提交对提问的回答，并按方案创建智能体和会话。
type TaskFlows interface {
	StartTask(ctx context.Context, userID string, start flow.Start) (flow.Started, error)
	Regenerate(ctx context.Context, userID, conversationID, messageID, mode string) (task.RunView, error)
	ListTasks(ctx context.Context, userID, conversationID string) ([]*task.Run, error)
	AnswerQuestion(ctx context.Context, userID, runID, questionID string, answers []task.Answer, fileIDs []string) (flow.Answered, error)
	ConfirmCreation(ctx context.Context, userID, runID, itemID string, plan task.Plan) (*task.Creation, error)
}

// PermissionFlows 查看和撤销会话里已经允许的操作。
type PermissionFlows interface {
	ListPermissions(ctx context.Context, userID, conversationID string) (task.Permissions, error)
	UpdatePermissions(ctx context.Context, userID, conversationID string, changes task.PermissionChanges) (task.Permissions, error)
	RevokePermission(ctx context.Context, userID, conversationID, permissionID string) error
}

// EditFlows 处理任务产生的文件修改。
type EditFlows interface {
	ApplyEdit(ctx context.Context, userID, runID, editID string) (map[string]any, error)
	SaveText(ctx context.Context, userID, runID, path, content, baseSHA string) (map[string]any, error)
}

// TrainingFlows 导出训练数据。conversationID 不为空时导出整个会话。
type TrainingFlows interface {
	PreviewTrainingExport(ctx context.Context, userID, conversationID string, query task.TrainingQuery) (map[string]any, error)
	ExportTrainingData(ctx context.Context, userID, conversationID string, query task.TrainingQuery) (io.ReadCloser, error)
}

// MemoryFlows 查询带有会话名称的记忆。
type MemoryFlows interface {
	ListMemories(ctx context.Context, userID string, filter agent.MemoryFilter) (map[string]any, error)
	GetMemory(ctx context.Context, userID, blockID string) (map[string]any, error)
	GetMemorySource(ctx context.Context, userID, sourceID string) (map[string]any, error)
	TestRecall(ctx context.Context, userID, query string, settings map[string]any) (map[string]any, error)
	ListMemoryConversations(ctx context.Context, userID string) ([]map[string]string, error)
}

// ConversationService 查询会话。
type ConversationService interface {
	Get(ctx context.Context, userID, id string) (*chat.Conversation, error)
	List(ctx context.Context, userID string) ([]chat.Summary, error)
	Activity(ctx context.Context, userID string) ([]chat.Activity, error)
}

// TaskService 查看和控制任务。
type TaskService interface {
	Get(ctx context.Context, userID, id string) (*task.Run, error)
	ListActive(ctx context.Context, userID string) (running, recent []*task.Run, err error)
	Cancel(ctx context.Context, userID, id string) (*task.Run, error)
	Events(ctx context.Context, userID, id, agentID string) ([]domain.RunEvent, error)
	Watch(ctx context.Context, userID, id, agentID, cursor string) (iter.Seq2[task.StreamItem, error], error)
	ContextUsage(ctx context.Context, userID, id string) ([]map[string]any, error)
	ContextSnapshot(ctx context.Context, userID, id, agentID string) (map[string]any, error)
	Confirmations(ctx context.Context, userID, id string) ([]map[string]any, error)
	Resolve(ctx context.Context, userID, id, confirmationID string, approved bool, reason string) (map[string]any, error)
	Remember(ctx context.Context, userID, id, confirmationID string) (map[string]any, error)
}

// FavoriteService 查询收藏。
type FavoriteService interface {
	List(ctx context.Context, userID, conversationID string) ([]*chat.Favorite, error)
}

// FileService 上传和下载附件。
type FileService interface {
	Upload(ctx context.Context, userID, name, mimeType string, content io.Reader) (*asset.File, error)
	List(ctx context.Context, userID, before string, limit int) (items []*asset.File, more bool, err error)
	Download(ctx context.Context, userID, id string) (*asset.File, io.ReadCloser, error)
}

// ArtifactService 管理上传的产物。
type ArtifactService interface {
	Upload(ctx context.Context, userID, name, contentType string, content []byte) (*asset.Artifact, error)
	List(ctx context.Context, userID string) ([]*asset.Artifact, error)
	Open(ctx context.Context, userID, id string) (*asset.Artifact, io.ReadCloser, error)
	Bundle(ctx context.Context, userID string, items []asset.Inline) ([]byte, error)
}

// AgentService 查询和修改智能体，以及它们的工具设置。
type AgentService interface {
	List(ctx context.Context, userID string) ([]agent.Agent, error)
	Get(ctx context.Context, userID, id string) (agent.Agent, error)
	Create(ctx context.Context, userID string, draft agent.Draft) (agent.Agent, error)
	Update(ctx context.Context, userID, id string, changes agent.Changes) (agent.Agent, error)
	ListContexts(ctx context.Context, userID string) ([]map[string]any, error)
	ListTools(ctx context.Context) ([]agent.Tool, error)
	ToolConfig(ctx context.Context, userID, agentID string) (map[string]any, error)
	UpdateToolConfig(ctx context.Context, userID, agentID string, config map[string]any) (map[string]any, error)
}

// ContextService 管理上下文来源的顺序和开关。
type ContextService interface {
	Layout(ctx context.Context, userID, agentID string) (agent.ContextLayout, error)
	SaveLayout(ctx context.Context, userID, agentID string, choices []agent.ContextChoice) (agent.ContextLayout, error)
	ResetLayout(ctx context.Context, userID, agentID string) (agent.ContextLayout, error)
}

// SkillService 管理技能。
type SkillService interface {
	List(ctx context.Context) ([]agent.Skill, error)
	Get(ctx context.Context, id string) (agent.Skill, error)
	Create(ctx context.Context, userID string, skill agent.Skill) (agent.Skill, error)
	Update(ctx context.Context, userID string, skill agent.Skill) (agent.Skill, error)
	Copy(ctx context.Context, userID, id string) (agent.Skill, error)
	Delete(ctx context.Context, userID, id string) error
}

// KnowledgeService 管理自己的知识库和资料。
type KnowledgeService interface {
	List(ctx context.Context, userID string) ([]agent.KnowledgeBase, error)
	Create(ctx context.Context, userID, name, description string) (agent.KnowledgeBase, error)
	Update(ctx context.Context, userID, id string, changes agent.KnowledgeChanges) (agent.KnowledgeBase, error)
	Delete(ctx context.Context, userID, id string) error
	Search(ctx context.Context, userID, id, query string) (agent.KnowledgeResult, error)
	Documents(ctx context.Context, userID, id string) ([]agent.KnowledgeDocument, error)
	Upload(ctx context.Context, userID, id, name string, content io.Reader) (agent.KnowledgeUpload, error)
	DeleteDocument(ctx context.Context, ref agent.KnowledgeRef) error
	Retry(ctx context.Context, ref agent.KnowledgeRef) (agent.KnowledgeDocument, error)
	Preview(ctx context.Context, ref agent.KnowledgeRef, start, limit int) (agent.KnowledgePreview, error)
	Download(ctx context.Context, ref agent.KnowledgeRef) (string, io.ReadCloser, error)
}

// DeploymentService 管理自己的部署。
type DeploymentService interface {
	List(ctx context.Context, ownerID string) ([]agent.Deployment, error)
	Stop(ctx context.Context, ownerID, id string) (agent.Deployment, error)
	Restart(ctx context.Context, ownerID, id string) (agent.Deployment, error)
	KeepAlive(ctx context.Context, ownerID, id string) error
	Download(ctx context.Context, ownerID, id string) (io.ReadCloser, error)
}

// WeldingService 读取自己的点云和机械臂仿真。
type WeldingService interface {
	PointCloud(ctx context.Context, ownerID, id string) (string, io.ReadCloser, error)
	Simulation(ctx context.Context, ownerID, id string) (json.RawMessage, error)
}

// PerformanceService 查询模型性能。
type PerformanceService interface {
	GetModelPerformance(ctx context.Context, userID, period string, utcOffsetMinutes int) (map[string]any, error)
}

// MemoryService 管理长期记忆、整理批次和设置。
type MemoryService interface {
	DeleteMemory(ctx context.Context, userID, blockID string) (map[string]any, error)
	GetMemoryDocument(ctx context.Context, userID string) (map[string]any, error)
	ListMemoryBatches(ctx context.Context, userID string, page, pageSize int) (map[string]any, error)
	GetMemoryBatch(ctx context.Context, userID, batchID string) (map[string]any, error)
	RetryMemoryBatch(ctx context.Context, userID, batchID string) (map[string]any, error)
	DeleteMemoryBatch(ctx context.Context, userID, batchID string) (map[string]any, error)
	GetRetrievalSettings(ctx context.Context, userID string) (map[string]any, error)
	UpdateRetrievalSettings(ctx context.Context, userID string, settings map[string]any) (map[string]any, error)
	GetProcessingSettings(ctx context.Context, userID string) (map[string]any, error)
	UpdateProcessingSettings(ctx context.Context, userID string, settings map[string]any) (map[string]any, error)
}
