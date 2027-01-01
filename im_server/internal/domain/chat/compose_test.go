package chat

import (
	"strings"
	"testing"

	"github.com/stretchr/testify/assert"

	"agenthub/internal/domain"
	"agenthub/internal/kernel"
)

type artifactType struct{ textContent }

func (artifactType) Name() string { return PartArtifact }

func (artifactType) Note(part Part) string { return "[产物] " + part.Title }

func newComposer() *MessageService {
	registry := kernel.NewRegistry()
	kernel.Add[ContentType](registry, ContentTypes, artifactType{})
	return NewMessageService(Deps{Registry: registry})
}

func created(ref, title string) domain.Artifact {
	return domain.Artifact{Ref: ref, Data: map[string]any{"type": "document", "title": title}}
}

// layout 把内容写成容易比较的文字，产物写成 <标题>。
func layout(parts []Part) string {
	var items []string
	for _, part := range parts {
		if part.Type == PartArtifact {
			items = append(items, "<"+part.Title+">")
		} else {
			items = append(items, part.Text)
		}
	}
	return strings.Join(items, "|")
}

func TestCompose(t *testing.T) {
	artifacts := []domain.Artifact{created("a1", "甲"), created("b2", "乙")}
	for _, c := range []struct{ name, text, parts, rest string }{
		{"单独一行", "开头\n\n{{artifact:a1}}\n\n结尾", "开头|<甲>|结尾", "<乙>"},
		{"没有引用", "只有文字", "只有文字", "<甲>|<乙>"},
		{"没有文字", "{{artifact:b2}}", "<乙>", "<甲>"},
		{"空格和反引号", "看：\n  `{{ artifact: a1 }}`\r\n完", "看：|<甲>|完", "<乙>"},
		{"同一行多个", "{{artifact:b2}} {{artifact:a1}}", "<乙>|<甲>", ""},
		{"写在句子里", "先看{{artifact:a1}}，\n再看`{{artifact:b2}}`。\n\n结尾", "先看甲，\n再看乙。|<甲>|<乙>|结尾", ""},
		{"写在表格里", "| 文件 |\n| --- |\n| {{artifact:a1}} |\n| 其他 |", "| 文件 |\n| --- |\n| 甲 |\n| 其他 ||<甲>", "<乙>"},
		{"重复引用", "{{artifact:a1}}\n\n再看：\n{{artifact:a1}}", "<甲>|再看：\n甲", "<乙>"},
		{"编号不存在", "开头\n{{artifact:zz}}\n结尾{{artifact:zz}}", "开头\n结尾", "<甲>|<乙>"},
		{"代码块", "```\n{{artifact:a1}}\n```\n~~~~md\n~~~\n{{artifact:b2}}\n~~~~", "```\n{{artifact:a1}}\n```\n~~~~md\n~~~\n{{artifact:b2}}\n~~~~", "<甲>|<乙>"},
		{"说明写法的代码", "写成 `{{artifact:编号}}` 或 `{{artifact:x}}`", "写成 `{{artifact:编号}}` 或 `{{artifact:x}}`", "<甲>|<乙>"},
		{"列表里的缩进", "- 一\n\n    {{artifact:a1}}\n\n    说明\n- 二\n    - 三", "- 一|<甲>|说明\n- 二\n    - 三", "<乙>"},
	} {
		result := newComposer().Compose(c.text, artifacts)
		assert.Equal(t, c.parts, layout(result.Parts), c.name)
		assert.Equal(t, c.rest, layout(result.Rest), c.name)
	}
}

func TestComposeKeepsTheLatestVersion(t *testing.T) {
	deploy := func(ref, title string) domain.Artifact {
		return domain.Artifact{Ref: ref, Data: map[string]any{"type": "deploy", "title": title, "deployment_id": "d"}}
	}
	result := newComposer().Compose("{{artifact:a1}}\n{{artifact:b2}}", []domain.Artifact{deploy("a1", "旧"), deploy("b2", "新")})
	assert.Equal(t, "<新>|新", layout(result.Parts))
	assert.Empty(t, result.Rest)
}

func TestComposeWithoutTheArtifactPlugin(t *testing.T) {
	result := NewMessageService(Deps{Registry: kernel.NewRegistry()}).Compose("好\n\n{{artifact:a1}}", []domain.Artifact{created("a1", "甲")})
	assert.Equal(t, "好", layout(result.Parts))
	assert.Empty(t, result.Rest)
}
