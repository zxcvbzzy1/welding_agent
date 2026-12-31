package plugins

import (
	"bytes"
	"context"
	"encoding/base64"
	"fmt"
	"strings"

	"agenthub/internal/domain/asset"
	"agenthub/internal/domain/chat"
	"agenthub/internal/kernel"
)

// artifactPlugin 把智能体展示的产物放进回复，并支持打包下载。关闭后回复里只有文字。
type artifactPlugin struct{}

func (artifactPlugin) Name() string { return "artifact" }

func (artifactPlugin) Register(r *kernel.Registry) {
	kernel.Add[chat.ContentType](r, chat.ContentTypes, artifactContent{})
	kernel.Add[chat.ArtifactFormat](r, chat.ArtifactFormats, documentArtifact{})
	kernel.Add[chat.ArtifactFormat](r, chat.ArtifactFormats, diffArtifact{})
	for _, one := range []asset.Exporter{documentArtifact{}, diffArtifact{}, webArtifact{}, imageArtifact{}, deployArtifact{},
		pointCloudArtifact{}, simulationArtifact{}} {
		kernel.Add(r, asset.Exporters, one)
	}
}

// artifactContent 是回复里的产物，只能由系统写入。
type artifactContent struct{}

func (artifactContent) Name() string { return chat.PartArtifact }

func (artifactContent) Check(part chat.Part) (bool, error) {
	return false, chat.UnsupportedContent(part.Type)
}

func (artifactContent) Text(chat.Part) string { return "" }

func (artifactContent) Note(part chat.Part) string {
	data, _ := part.Metadata["artifact"].(map[string]any)
	where := chat.TextOf(data, "file_path")
	if where == "" {
		where = chat.TextOf(data, "url")
	}
	if strings.HasPrefix(where, "data:") {
		where = ""
	}
	return strings.TrimSpace(fmt.Sprintf("[产物] %s %s", part.Title, where))
}

type documentArtifact struct{}

func (documentArtifact) Name() string { return "document" }

func (documentArtifact) Fill(part *chat.Part, data map[string]any) {
	part.Text = chat.TextOf(data, "content")
}

func (documentArtifact) Export(_ context.Context, e *asset.Entry) error {
	extension := e.Format
	if extension == "" {
		extension = map[string]string{"text/markdown": "md", "text/html": "html", "application/json": "json"}[e.MimeType]
	}
	if extension == "" {
		extension = "txt"
	}
	return e.Add(e.FileName("document", extension), strings.NewReader(e.Content))
}

type diffArtifact struct{}

func (diffArtifact) Name() string { return "diff" }

func (diffArtifact) Fill(part *chat.Part, data map[string]any) {
	part.Diff = chat.TextOf(data, "after")
}

func (diffArtifact) Export(_ context.Context, e *asset.Entry) error {
	text := e.After
	if text == "" {
		text = e.Content
	}
	return e.Add(e.FileName("diff", "diff"), strings.NewReader(text))
}

type webArtifact struct{}

func (webArtifact) Name() string { return "web" }

func (webArtifact) Export(_ context.Context, e *asset.Entry) error {
	if e.HTML == "" && e.URL != "" {
		return e.Add(e.LinkName("web"), strings.NewReader(e.URL))
	}
	return e.Add(e.FileName("web", "html"), strings.NewReader(e.HTML))
}

type imageArtifact struct{}

func (imageArtifact) Name() string { return "image" }

// Export 依次尝试上传的产物和内嵌的图片，都不是时保存链接。
func (imageArtifact) Export(ctx context.Context, e *asset.Entry) error {
	if done, err := e.AddUpload(ctx); done || err != nil {
		return err
	}
	header, encoded, found := strings.Cut(e.URL, ";base64,")
	if mimeType, isData := strings.CutPrefix(header, "data:"); found && isData {
		if raw, err := base64.StdEncoding.DecodeString(encoded); err == nil {
			_, extension, _ := strings.Cut(mimeType, "/")
			extension, _, _ = strings.Cut(extension, "+")
			return e.Add(e.FileName("image", extension), bytes.NewReader(raw))
		}
	}
	return e.Add(e.LinkName("image"), strings.NewReader(e.URL))
}

type deployArtifact struct{}

func (deployArtifact) Name() string { return "deploy" }

// Export 保存部署的全部文件，部署已经不存在时保存链接。
func (deployArtifact) Export(ctx context.Context, e *asset.Entry) error {
	if done, err := e.AddDeployment(ctx); done || err != nil {
		return err
	}
	return e.AddText()
}
