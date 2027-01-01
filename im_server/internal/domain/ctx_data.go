package domain

import "agenthub/internal/shared/clock"

// User 是发起流程的用户。
type User struct{ ID string }

// Request 是流程的输入。
type Request struct {
	ConversationID string
	MessageID      string
	RunID          string
	// Mode 是用户指定的执行方式，为空时使用会话的设置。
	Mode string
}

// ChatData 由 chat 写入。
type ChatData struct {
	Conversation Conversation
	Message      Message
	// Prompt 是发给智能体的问题，包括被回复和引用的内容；History 是之前的消息。
	Prompt  string
	History []Turn
	// Question 是用户自己写的内容，不包括引用。
	Question string
	// FileIDs 是这次要用到的附件。
	FileIDs []string
	// AgentIDs 是需要确认用户能否使用的智能体。
	AgentIDs []string
	// Directory 是需要登记的已有目录。
	Directory string
	// Saved 是已经保存的消息编号。
	Saved map[string]bool
	// Peers 是同一组里的其他会话。来源会话和它派发的子会话是一组。
	Peers []Peer
	// Unused 是删除会话以后没有会话再使用的工作目录。
	Unused []string
}

// TaskData 由 task 写入。
type TaskData struct {
	Run Run
	// Event 是正在处理的运行事件。
	Event RunEvent
	// StatusChanged 表示任务的状态刚刚改变；Changed 表示界面上的任务需要更新。
	StatusChanged bool
	Changed       bool
	// Artifacts 是运行过程中创建的产物。
	Artifacts []Artifact
	// Item 是 agent_flow 返回的提问或审批记录。
	Item map[string]any
}

// AssetData 由 asset 写入。
type AssetData struct {
	Files []File
	// Held 表示附件已经占用，但消息还没有保存。
	Held bool
	// Inputs 是已经传给 agent_flow 的附件。
	Inputs []InputFile
	// MessageIDs 是需要确认是否已经保存的消息，清理附件时使用。
	MessageIDs []string
}

// AgentData 由 agent 写入。
type AgentData struct {
	// Visible 是用户能使用的智能体。
	Visible []VisibleAgent
	// DirectoryID 是登记已有目录得到的编号；WorkspaceID 是刚创建的工作目录。
	DirectoryID string
	WorkspaceID string
}

// Conversation 是其他业务能看到的会话。
type Conversation interface {
	ID() string
	OwnerID() string
	LeadAgentID() string
	MemberAgentIDs() []string
	Mode() string
	MemoryWrite() bool
	// Knowledge 是可以查的知识库，mode 是 all、selected 或 off。
	Knowledge() (mode string, baseIDs []string)
	// WorkspaceID 是当前使用的工作目录；ManagedID 是系统创建的目录，没有创建时为空。
	WorkspaceID() string
	ManagedID() string
	// Dispatched 表示由来源会话的主智能体派发，任务的结果要送回来源会话。
	Dispatched() bool
}

// Peer 是同一组里的另一个会话。Lead 表示它是派发当前会话的来源会话。
type Peer struct {
	ID    string
	Title string
	Lead  bool
}

// Message 是其他业务能看到的消息。
type Message interface {
	ID() string
	ConversationID() string
	Text() string
	Mentions() []string
	RunID() string
	// Source 是系统代发时的来源，用户自己发送的为空。
	Source() string
}

// Run 是其他业务能看到的任务。
type Run interface {
	ID() string
	ConversationID() string
	MessageID() string
	OwnerID() string
	WorkspaceID() string
	LeadAgentID() string
	Mode() string
	Status() string
	Active() bool
	Final() string
}

// Turn 是历史里的一条内容，Role 是 user 或 assistant。
type Turn struct {
	Role    string
	Content string
}

// File 是附件的说明。Status 是附件当前的状态。
type File struct {
	ID       string
	Name     string
	MimeType string
	Size     int64
	Status   string
}

// InputFile 是发给智能体的附件。
type InputFile struct {
	FileID string
	SHA256 string
}

// VisibleAgent 是用户能使用的一个智能体。
type VisibleAgent struct {
	ID   string
	Type string
}

// Artifact 是运行过程中创建的一个产物，Data 是产物卡片的内容。Ref 是智能体在回答里引用它的编号，旧的事件里没有。
type Artifact struct {
	Ref       string
	EventID   string
	RunID     string
	AgentID   string
	CreatedAt clock.Seconds
	Data      map[string]any
}

// RunEvent 是运行过程中的一条事件，也是接口返回的格式。
type RunEvent struct {
	ID          string         `json:"event_id"`
	RunID       string         `json:"run_id"`
	Name        string         `json:"name"`
	AgentID     string         `json:"agent_id"`
	ExecutionID string         `json:"execution_id"`
	Payload     map[string]any `json:"payload"`
	CreatedAt   clock.Seconds  `json:"created_at"`
}
