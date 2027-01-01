package chat

import (
	"context"
	"strings"

	"agenthub/internal/domain"
	"agenthub/internal/kernel"
)

// artifactParts 返回运行过程中创建的产物，以及每个编号对应的位置。同一个产物重复创建时保留最新的，它的编号都指向同一个位置。
// 产物插件关闭时没有产物。
func (s *MessageService) artifactParts(artifacts []domain.Artifact) (parts []Part, refs map[string]int) {
	if _, supported := s.deps.types().find(PartArtifact); !supported {
		return nil, nil
	}
	index, refs := map[string]int{}, map[string]int{}
	for _, artifact := range artifacts {
		part, key := s.artifactPart(artifact), artifactKey(artifact.Data)
		position, seen := index[key]
		if seen {
			parts[position] = part
		} else {
			position = len(parts)
			index[key] = position
			parts = append(parts, part)
		}
		refs[artifact.Ref] = position
	}
	return parts, refs
}

// unplacedParts 标记回答里没有引用的产物，前端把它们折叠在末尾。已经在运行中的消息里出现过的不再列出。
func (s *MessageService) unplacedParts(ctx context.Context, runID string, rest []Part) ([]Part, error) {
	if len(rest) == 0 {
		return nil, nil
	}
	messages, err := s.ListByRun(ctx, runID)
	if err != nil {
		return nil, err
	}
	shown := map[string]bool{}
	for _, message := range messages {
		if message.Source() != SourceProgress {
			continue
		}
		for _, part := range message.data.Parts {
			if data, ok := part.Metadata["artifact"].(map[string]any); ok {
				shown[artifactKey(data)] = true
			}
		}
	}
	var parts []Part
	for _, part := range rest {
		data, _ := part.Metadata["artifact"].(map[string]any)
		if !shown[artifactKey(data)] {
			part.Metadata["unplaced"] = true
			parts = append(parts, part)
		}
	}
	return parts, nil
}

// artifactKey 判断两次展示是不是同一个产物。
func artifactKey(data map[string]any) string {
	kind := TextOf(data, "type")
	for _, key := range []string{"deployment_id", "url"} {
		if value := TextOf(data, key); value != "" {
			return strings.Join([]string{kind, key, value}, "|")
		}
	}
	return strings.Join([]string{kind, TextOf(data, "title"), TextOf(data, "file_path"), TextOf(data, "content"),
		TextOf(data, "after"), TextOf(data, "html")}, "|")
}

func (s *MessageService) artifactPart(artifact domain.Artifact) Part {
	kind := TextOf(artifact.Data, "type")
	editable, _ := artifact.Data["editable"].(bool)
	part := Part{
		Type: PartArtifact, Title: TextOf(artifact.Data, "title"), Language: TextOf(artifact.Data, "language"),
		MimeType: TextOf(artifact.Data, "mime_type"), Metadata: map[string]any{
			"artifact": artifact.Data, "artifact_type": kind, "editable": editable,
			"artifact_source": map[string]any{"event_id": artifact.EventID, "agent_id": artifact.AgentID,
				"run_id": artifact.RunID, "created_at": artifact.CreatedAt},
		},
	}
	for _, format := range kernel.All(s.deps.Registry, ArtifactFormats) {
		if format.Name() == kind {
			format.Fill(&part, artifact.Data)
			return part
		}
	}
	part.URL = TextOf(artifact.Data, "url")
	return part
}

// TextOf 读取一个文字字段，没有或类型不对时为空。
func TextOf(data map[string]any, key string) string {
	value, _ := data[key].(string)
	return value
}
