package interfaces

import (
	"context"
	"io"
	"iter"
	"time"

	"agenthub/internal/shared/clock"
)

// RunEvent 是运行过程中的一条事件。
type RunEvent struct {
	ID          string
	RunID       string
	Name        string
	AgentID     string
	ExecutionID string
	Payload     map[string]any
	CreatedAt   clock.Seconds
}

// StreamKind 是运行事件流里一项的类型。
type StreamKind int

// Reset 表示之前收到的内容作废；Ready 表示历史已经发完；Checkpoint 只更新游标。
const (
	StreamEvent StreamKind = iota
	StreamReset
	StreamReady
	StreamCheckpoint
)

// StreamItem 是运行事件流里的一项。
type StreamItem struct {
	Kind   StreamKind
	Cursor string
	Event  RunEvent
}

// RunSnapshot 是 agent_flow 里保存的运行结果。
type RunSnapshot struct {
	Status          string
	Final           string
	Error           string
	ErrorCode       string
	CancelRequested bool
	Plan            map[string]any
	Health          map[string]any
	StartedAt       clock.Seconds
	FinishedAt      clock.Seconds
}

// HistoryItem 是发给智能体的一条历史消息。
type HistoryItem struct {
	Role    string
	Content string
}

// InputFile 是发给智能体的文件，内容要先上传。
type InputFile struct {
	FileID string
	SHA256 string
}

// PeerConversation 是同一组里的另一个会话。Lead 表示它是派发当前会话的来源会话。
type PeerConversation struct {
	ID      string
	Title   string
	Lead    bool
	Running bool
}

// StartRequest 是启动一次运行所需的全部内容。
type StartRequest struct {
	Run           RunRecord
	Prompt        string
	UserQuestion  string
	History       []HistoryItem
	PinnedContext []string
	Files         []InputFile
	// AllowDispatch 表示主智能体可以派发子会话；Peers 是可以互相发消息的其他会话。
	AllowDispatch bool
	Peers         []PeerConversation
}

// RunMessage 是运行中发给主智能体的消息。Source 是系统代发时的来源，用户自己发送的为空。
type RunMessage struct {
	ID     string
	Text   string
	Source string
	Files  []InputFile
}

// RunGateway 控制 agent_flow 里的运行。
type RunGateway interface {
	// StartRun 启动运行，相同的编号只执行一次。
	StartRun(ctx context.Context, request StartRequest) error
	GetRun(ctx context.Context, runID string) (RunSnapshot, error)
	CancelRun(ctx context.Context, runID string) error
	DeleteRun(ctx context.Context, runID string) error
	// SendRunMessage 把用户的消息交给运行，主智能体在下一次调用模型之前读取。编号相同的只接收一次。
	SendRunMessage(ctx context.Context, runID string, message RunMessage) error
	// WithdrawRunMessage 撤回还没有读到的消息，返回 false 表示智能体已经读到。
	WithdrawRunMessage(ctx context.Context, runID, messageID string) (bool, error)
	// RateRun 保存对结果的评价：good、bad，或者空表示取消。
	RateRun(ctx context.Context, runID, ownerID, rating string) error
	// WatchRun 先返回历史，再返回实时事件，运行结束后停止。
	WatchRun(ctx context.Context, runID, cursor, agentID string) iter.Seq2[StreamItem, error]
	ListRunEvents(ctx context.Context, runID string) ([]RunEvent, error)
	GetContextUsage(ctx context.Context, runID string) ([]map[string]any, error)
	// GetContextSnapshot 返回智能体最近一次发给模型的内容，格式由 agent_flow 定义。
	GetContextSnapshot(ctx context.Context, runID, agentID string) (map[string]any, error)
}

// QuestionReply 是用户对一个问题的回答。
type QuestionReply struct {
	QuestionID string
	Selected   []string
	Text       string
}

// Decision 是用户对一个事项的决定。Result 是允许创建以后，由 im_server 完成的结果。
type Decision struct {
	Approved bool
	Reason   string
	Result   map[string]any
}

// ConfirmationGateway 处理运行中的审批和提问。
type ConfirmationGateway interface {
	ListConfirmations(ctx context.Context, runID string) ([]map[string]any, error)
	ResolveConfirmation(ctx context.Context, runID, confirmationID string, decision Decision) (map[string]any, error)
	AnswerQuestion(ctx context.Context, runID, questionID string, answers []QuestionReply, files []InputFile) (map[string]any, error)
}

// Permissions 是会话对工具审批的设置。
type Permissions struct {
	Items      []map[string]any  `json:"items"`       // 已经允许的操作
	FullAccess bool              `json:"full_access"` // 完全访问
	Tools      map[string]string `json:"tools"`       // 工具名称 → allow（不审批）或 ask（每次审批）
}

// PermissionChanges 是要修改的部分，nil 表示不变。工具的规则为空表示移出名单。
type PermissionChanges struct {
	FullAccess *bool             `json:"full_access"`
	Tools      map[string]string `json:"tools"`
}

// PermissionGateway 管理会话对工具审批的设置。
type PermissionGateway interface {
	// ApproveForConversation 允许一次操作，并在会话里记住。
	ApproveForConversation(ctx context.Context, runID, confirmationID string) (map[string]any, error)
	ListPermissions(ctx context.Context, conversationID string) (Permissions, error)
	// UpdatePermissions 的 runID 是进行中的任务，没有时为空。修改后已经允许的等待项一起通过。
	UpdatePermissions(ctx context.Context, conversationID, runID string, changes PermissionChanges) error
	RevokePermission(ctx context.Context, conversationID, permissionID string) error
	// CopyPermissions 只有第一次有效，不会覆盖新会话后来的修改。
	CopyPermissions(ctx context.Context, sourceID, targetID string) error
	DeletePermissions(ctx context.Context, conversationID string) error
}

// InputFileGateway 管理 agent_flow 里的附件副本。
type InputFileGateway interface {
	// Upload 上传 agent_flow 还没有的附件。
	Upload(ctx context.Context, ownerID string, files []FileRecord) error
	DeleteInputFile(ctx context.Context, ownerID, fileID string) error
}

// AgentRecord 是用户可以看到的智能体。
type AgentRecord struct {
	ID         string
	Name       string
	Type       string
	ContextID  string
	RolePrompt string
	Metadata   map[string]any
	OwnerID    string
	Builtin    bool
	ToolNames  []string
	ToolFields []string
	CreatedAt  clock.Seconds
	UpdatedAt  clock.Seconds
}

// ToolSelection 是智能体可以使用的工具。
type ToolSelection struct {
	Names  []string
	Fields []string
}

// AgentDraft 是新建智能体的内容。ID 为空时由 agent_flow 生成；指定时，重复创建返回已有的智能体。
type AgentDraft struct {
	ID         string
	Name       string
	Type       string
	RolePrompt string
	Metadata   map[string]any
	Tools      *ToolSelection
}

// AgentChanges 是对智能体的修改，nil 表示不变。
type AgentChanges struct {
	Name       *string
	RolePrompt *string
	Metadata   map[string]any
	Tools      *ToolSelection
}

// AgentCatalog 查询和修改智能体。
type AgentCatalog interface {
	ListAgents(ctx context.Context, userID string) ([]AgentRecord, error)
	GetAgent(ctx context.Context, userID, agentID string) (AgentRecord, error)
	CreateAgent(ctx context.Context, userID string, draft AgentDraft) (AgentRecord, error)
	UpdateAgent(ctx context.Context, userID, agentID string, changes AgentChanges) (AgentRecord, error)
	DeleteAgent(ctx context.Context, userID, agentID string) error
	ListContexts(ctx context.Context, userID string) ([]map[string]any, error)
}

// ContextSource 是一个可以调整的上下文来源。
type ContextSource struct {
	ProviderID string
	Enabled    bool
	Required   bool
	Stable     bool
}

// ContextLayout 是用户对一个智能体设置的来源顺序和开关。
type ContextLayout struct {
	Items      []ContextSource
	Customized bool
}

// ContextLayouts 读取和修改上下文来源的顺序和开关，按用户和智能体保存。
type ContextLayouts interface {
	GetContextLayout(ctx context.Context, userID, agentID string) (ContextLayout, error)
	// UpdateContextLayout 只使用 items 里的编号和开关。
	UpdateContextLayout(ctx context.Context, userID, agentID string, items []ContextSource) (ContextLayout, error)
	ResetContextLayout(ctx context.Context, userID, agentID string) (ContextLayout, error)
}

// ToolRecord 是工具目录里的一项。
type ToolRecord struct {
	Name        string
	Description string
	Field       string
	InputSchema map[string]any
}

// ToolCatalog 查询工具，并按智能体保存工具设置。
type ToolCatalog interface {
	ListTools(ctx context.Context) ([]ToolRecord, error)
	GetToolConfig(ctx context.Context, userID, agentID string) (map[string]any, error)
	UpdateToolConfig(ctx context.Context, userID, agentID string, config map[string]any) (map[string]any, error)
}

// SkillRecord 是一个技能。技能对所有人可见，只有创建者可以修改。
type SkillRecord struct {
	ID          string
	Name        string
	Description string
	Content     string
	Tags        []string
	OwnerID     string
	Builtin     bool
}

// SkillCatalog 管理技能。
type SkillCatalog interface {
	ListSkills(ctx context.Context) ([]SkillRecord, error)
	GetSkill(ctx context.Context, id string) (SkillRecord, error)
	CreateSkill(ctx context.Context, userID string, skill SkillRecord) (SkillRecord, error)
	UpdateSkill(ctx context.Context, userID string, skill SkillRecord) (SkillRecord, error)
	CopySkill(ctx context.Context, userID, id string) (SkillRecord, error)
	DeleteSkill(ctx context.Context, userID, id string) error
}

// WorkspaceRef 指向 agent_flow 里的一个工作目录。
type WorkspaceRef struct {
	ID      string
	OwnerID string
}

// WorkspaceGateway 管理工作目录和里面的文件，文件都在 agent_flow 所在的机器上。
type WorkspaceGateway interface {
	// CreateWorkspace 的 path 为空时由系统分配目录，否则登记已有目录。
	CreateWorkspace(ctx context.Context, ownerID, path string) (string, error)
	DeleteWorkspace(ctx context.Context, ownerID, workspaceID string) error
	// WriteFile 写入文件，同名文件会被替换。
	WriteFile(ctx context.Context, ref WorkspaceRef, path string, content io.Reader) error
	ApplyEdit(ctx context.Context, ref WorkspaceRef, editID string) (map[string]any, error)
	SaveText(ctx context.Context, ref WorkspaceRef, path, content, baseSHA string) (map[string]any, error)
}

// DeploymentRecord 是智能体部署的网页或服务。
type DeploymentRecord struct {
	ID        string
	RunID     string
	AgentID   string
	Kind      string
	Title     string
	URL       string
	Port      int
	Status    string
	Command   string
	Entry     string
	Error     string
	CreatedAt clock.Seconds
	LastSeen  clock.Seconds
}

// DeploymentGateway 管理自己的部署。
type DeploymentGateway interface {
	ListDeployments(ctx context.Context, ownerID string) ([]DeploymentRecord, error)
	StopDeployment(ctx context.Context, ownerID, id string) (DeploymentRecord, error)
	RestartDeployment(ctx context.Context, ownerID, id string) (DeploymentRecord, error)
	KeepAliveDeployment(ctx context.Context, ownerID, id string) error
	// DownloadDeployment 下载部署的文件，返回 ZIP。
	DownloadDeployment(ctx context.Context, ownerID, id string) (io.ReadCloser, error)
}

// WeldingPreviews 读取焊接工具展示过的点云和仿真，返回文件名和内容。不是自己的按不存在处理。
type WeldingPreviews interface {
	DownloadPointCloud(ctx context.Context, ownerID, id string) (string, io.ReadCloser, error)
	DownloadRobotSimulation(ctx context.Context, ownerID, id string) (string, io.ReadCloser, error)
}

// ModelMetrics 查询模型性能。结果由 agent_flow 定义，原样返回。
type ModelMetrics interface {
	// GetModelPerformance 的 period 是 24h、7d 或 30d，时间分组从 utcOffsetMinutes 对应时区的整点或零点开始。
	GetModelPerformance(ctx context.Context, userID, period string, utcOffsetMinutes int) (map[string]any, error)
}

// TrainingQuery 选择要导出的任务和格式。RunIDs 为空时按开始时间选择。
type TrainingQuery struct {
	Format           string
	RunIDs           []string
	Since            time.Time
	Until            time.Time
	IncludeFailed    bool
	IncludeReasoning bool
}

// TrainingExports 把任务的完整过程导出成训练数据。格式和统计结果由 agent_flow 定义。
type TrainingExports interface {
	PreviewTrainingExport(ctx context.Context, ownerID string, query TrainingQuery) (map[string]any, error)
	// ExportTrainingData 返回 ZIP。
	ExportTrainingData(ctx context.Context, ownerID string, query TrainingQuery) (io.ReadCloser, error)
}

// MemoryFilter 是记忆列表的筛选条件。
type MemoryFilter struct {
	Query          string
	Status         string
	ConversationID string
	Page           int
	PageSize       int
}

// MemoryStore 查询、试查和删除记忆。结果由 agent_flow 定义，原样返回。
type MemoryStore interface {
	ListMemories(ctx context.Context, userID string, filter MemoryFilter) (map[string]any, error)
	GetMemory(ctx context.Context, userID, blockID string) (map[string]any, error)
	DeleteMemory(ctx context.Context, userID, blockID string) (map[string]any, error)
	GetMemorySource(ctx context.Context, userID, sourceID string) (map[string]any, error)
	GetMemoryDocument(ctx context.Context, userID string) (map[string]any, error)
	ListMemoryConversations(ctx context.Context, userID string) ([]string, error)
	TestRecall(ctx context.Context, userID, query string, settings map[string]any) (map[string]any, error)
}

// MemoryBatches 查看和处理记忆的整理批次。
type MemoryBatches interface {
	ListMemoryBatches(ctx context.Context, userID string, page, pageSize int) (map[string]any, error)
	GetMemoryBatch(ctx context.Context, userID, batchID string) (map[string]any, error)
	RetryMemoryBatch(ctx context.Context, userID, batchID string) (map[string]any, error)
	DeleteMemoryBatch(ctx context.Context, userID, batchID string) (map[string]any, error)
}

// MemorySettings 读取和保存记忆的设置。
type MemorySettings interface {
	GetRetrievalSettings(ctx context.Context, userID string) (map[string]any, error)
	UpdateRetrievalSettings(ctx context.Context, userID string, settings map[string]any) (map[string]any, error)
	GetProcessingSettings(ctx context.Context, userID string) (map[string]any, error)
	UpdateProcessingSettings(ctx context.Context, userID string, settings map[string]any) (map[string]any, error)
}
