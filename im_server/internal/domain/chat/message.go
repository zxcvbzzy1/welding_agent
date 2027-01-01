package chat

import (
	"maps"
	"slices"
	"strings"

	"agenthub/internal/domain"
	"agenthub/internal/infra/interfaces"
	"agenthub/internal/shared/clock"
	"agenthub/internal/shared/fault"
)

// MaxAttachments 是一条消息最多携带的附件数量。
const MaxAttachments = 10

// 发送方的类型。
const (
	SenderUser  = "user"
	SenderAgent = "agent"
)

// 消息自己的状态。用户消息启动任务以后，状态跟随任务；任务进行中发送的消息见 queue.go。
const (
	StatusSent     = "sent"
	StatusFinished = "finished"
)

// 系统写入或代发的消息的来源。
const (
	SourceReply = "agent_reply"
	// SourceProgress 是智能体在任务进行中发给用户的消息。
	SourceProgress = "agent_message"
	SourceQuestion = "human_question"
	SourceAnswer   = "human_answer"
	SourceCreation = "creation"
	// SourceAssistant 是用户确认创建会话后，以用户的名义发出的第一条消息。
	SourceAssistant = "assistant"
	// SourceLead 是主智能体发给子会话的消息；SourcePeer 是子会话发给来源会话或其他子会话的消息；
	// SourceResult 是处理完以后自动送回的结果；SourceDispatch 是来源会话里的子会话卡片。
	SourceLead     = "lead_agent"
	SourcePeer     = "peer_agent"
	SourceResult   = "conversation_result"
	SourceDispatch = "dispatch"
)

// Message 是会话里的一条消息。
type Message struct {
	data  interfaces.MessageRecord
	types contents
}

// MessageDraft 是用户提交的消息。ClientID 由前端生成，重复提交时返回已有的消息。
// Source 是系统以用户的名义发送时的来源，用户自己发送的为空；Extra 是随它保存的附加信息。
type MessageDraft struct {
	ConversationID string
	Parts          []Part
	Mentions       []string
	ReplyTo        string
	QuoteOf        string
	ClientID       string
	Source         string
	Extra          map[string]any
}

// SystemDraft 是系统写入的消息，例如智能体的回复。ID 由来源推导，重复写入时使用已有的消息。
type SystemDraft struct {
	ID             string
	ConversationID string
	SenderType     string
	SenderID       string
	RunID          string
	ReplyTo        string
	Status         string
	Parts          []Part
	Metadata       map[string]any
	CreatedAt      clock.Seconds
}

func newMessage(id, senderID string, draft MessageDraft, types contents, now clock.Seconds) (*Message, error) {
	m := &Message{types: types, data: interfaces.MessageRecord{
		ID: id, ConversationID: draft.ConversationID, SenderType: SenderUser, SenderID: senderID, Parts: draft.Parts,
		Mentions: draft.Mentions, ReplyTo: draft.ReplyTo, QuoteOf: draft.QuoteOf, Status: StatusSent,
		ClientID: draft.ClientID, Metadata: map[string]any{}, CreatedAt: now, UpdatedAt: now,
	}}
	maps.Copy(m.data.Metadata, draft.Extra)
	if draft.Source != "" {
		m.data.Metadata["source"] = draft.Source
	}
	return m, m.checkContent()
}

func newSystemMessage(draft SystemDraft, types contents) *Message {
	return &Message{types: types, data: interfaces.MessageRecord{
		ID: draft.ID, ConversationID: draft.ConversationID, SenderType: draft.SenderType, SenderID: draft.SenderID,
		Parts: draft.Parts, RunID: draft.RunID, ReplyTo: draft.ReplyTo, Status: draft.Status, Metadata: draft.Metadata,
		CreatedAt: draft.CreatedAt, UpdatedAt: draft.CreatedAt,
	}}
}

// checkContent 检查用户提交的内容。附件的归属由附件业务检查。
func (m *Message) checkContent() error {
	files := map[string]bool{}
	empty := true
	for _, part := range m.data.Parts {
		filled, err := m.types.check(part)
		if err != nil {
			return err
		}
		empty = empty && !filled
		if part.Type != PartFile {
			continue
		}
		if files[part.FileID] {
			return fault.Invalid("同一条消息不能重复引用同一文件")
		}
		files[part.FileID] = true
	}
	if empty {
		return fault.Invalid("消息内容不能为空")
	}
	if len(files) > MaxAttachments {
		return fault.Invalid("每条消息最多 10 个附件")
	}
	return nil
}

// ID 返回编号。
func (m *Message) ID() string { return m.data.ID }

// ConversationID 返回所在的会话。
func (m *Message) ConversationID() string { return m.data.ConversationID }

// SenderID 返回发送方的编号。
func (m *Message) SenderID() string { return m.data.SenderID }

// RunID 返回消息所属的任务。
func (m *Message) RunID() string { return m.data.RunID }

// Mentions 返回被点名的智能体。
func (m *Message) Mentions() []string { return slices.Clone(m.data.Mentions) }

// Metadata 返回附加信息，不要直接修改。
func (m *Message) Metadata() map[string]any { return m.data.Metadata }

// Source 返回系统写入或代发的消息来源，用户自己发送的为空。
func (m *Message) Source() string {
	source, _ := m.data.Metadata["source"].(string)
	return source
}

// Text 返回消息里的文字内容。
func (m *Message) Text() string {
	return strings.TrimSpace(strings.Join(m.types.collect(m.data.Parts, ContentType.Text), "\n\n"))
}

// FileIDs 返回附件的编号。
func (m *Message) FileIDs() []string {
	var ids []string
	for _, part := range m.data.Parts {
		if part.Type == PartFile && part.FileID != "" {
			ids = append(ids, part.FileID)
		}
	}
	return ids
}

// sameAs 判断重复提交的内容是否与这条已经保存的消息一致。服务端填写的字段不比较。
func (m *Message) sameAs(other *Message) bool {
	a, b := m.data, other.data
	return a.ConversationID == b.ConversationID && a.ReplyTo == b.ReplyTo && a.QuoteOf == b.QuoteOf &&
		slices.Equal(a.Mentions, b.Mentions) && slices.EqualFunc(a.Parts, b.Parts, func(x, y Part) bool {
		return x.Type == y.Type && x.Text == y.Text && x.Diff == y.Diff && x.FileID == y.FileID
	})
}

// runnable 检查这条消息能不能启动任务。
func (m *Message) runnable() error {
	if m.data.SenderType != SenderUser {
		return fault.Invalid("只能对用户消息启动任务")
	}
	if m.Source() == SourceAnswer {
		return fault.Invalid("问答回答不能作为新任务执行")
	}
	return nil
}

// checkMentions 确认被点名的智能体用户都能使用。
func (m *Message) checkMentions(visible []domain.VisibleAgent) error {
	if id := firstHidden(m.data.Mentions, visible); id != "" {
		return fault.Invalid("被 @ 的智能体不存在: " + id)
	}
	return nil
}

// fillFiles 用附件的当前状态补全内容。已经找不到的附件保留原来的名称，并标记为删除。
func (m *Message) fillFiles(files []domain.File) {
	parts := slices.Clone(m.data.Parts)
	for i, part := range parts {
		if part.Type != PartFile {
			continue
		}
		index := slices.IndexFunc(files, func(one domain.File) bool { return one.ID == part.FileID })
		if index >= 0 {
			parts[i] = FilePart(files[index])
			continue
		}
		parts[i] = FilePart(domain.File{ID: part.FileID, Name: part.Name, MimeType: part.MimeType, Size: part.Size,
			Status: interfaces.FileDeleted})
	}
	m.data.Parts = parts
}

// FilePart 返回附件在消息里的内容。
func FilePart(file domain.File) Part {
	status := file.Status
	if status == interfaces.FilePending {
		status = interfaces.FileAttached
	}
	return Part{Type: PartFile, FileID: file.ID, Name: file.Name, MimeType: file.MimeType, Size: file.Size,
		URL: "/api/im/files/" + file.ID + "/download", Metadata: map[string]any{"file_status": status}}
}

// follow 让消息的状态跟随任务。
func (m *Message) follow(runID, status string) { m.data.RunID, m.data.Status = runID, status }

// contextText 按原来的顺序返回消息的文字，以及文件和产物的说明，用在历史和引用里。
func (m *Message) contextText() string {
	lines := m.types.collect(m.data.Parts, func(kind ContentType, part Part) string {
		return strings.TrimSpace(kind.Text(part) + "\n" + kind.Note(part))
	})
	return strings.Join(lines, "\n")
}

func (m *Message) senderName() string {
	if m.data.SenderType == SenderUser {
		return "用户"
	}
	return "智能体 " + m.data.SenderID
}

// turn 返回作为历史发给智能体的内容。取消的、没有送达的和没有文字的消息不发送。
// 送回的结果没有送达时仍然发送，智能体在下一次执行时看到它。
func (m *Message) turn() (domain.Turn, bool) {
	text := m.contextText()
	saved := m.Source() == SourceResult && m.data.Status == StatusUndelivered
	if text == "" || m.data.Status == interfaces.RunCancelled || m.waiting() && !saved {
		return domain.Turn{}, false
	}
	role := "user"
	if m.data.SenderType == SenderAgent {
		role = "assistant"
	}
	return domain.Turn{Role: role, Content: text}, true
}
