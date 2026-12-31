package asset

import (
	"archive/zip"
	"bytes"
	"context"
	"fmt"
	"io"
	"path"
	"strings"

	"agenthub/internal/kernel"
	"agenthub/internal/shared/fault"
)

const (
	maxBundleItems = 200
	maxDeployment  = 200 << 20
)

// Inline 是消息里的一个产物，内容来自前端提交的卡片数据。
type Inline struct {
	Type         string `json:"type"`
	Title        string `json:"title"`
	Content      string `json:"content"`
	After        string `json:"after"`
	HTML         string `json:"html"`
	URL          string `json:"url"`
	Format       string `json:"format"`
	MimeType     string `json:"mime_type"`
	DeploymentID string `json:"deployment_id"`
	PointCloudID string `json:"point_cloud_id"`
	SimulationID string `json:"simulation_id"`
}

// Exporter 把一种产物写进压缩包。没有对应的类型时保存成文字文件。
type Exporter interface {
	Name() string
	Export(ctx context.Context, entry *Entry) error
}

// Exporters 是产物导出的扩展点。
var Exporters = kernel.NewPoint[Exporter]("asset.exporter")

// Bundle 把消息里的产物打成一个压缩包。
func (s *ArtifactService) Bundle(ctx context.Context, userID string, items []Inline) ([]byte, error) {
	if len(items) == 0 {
		return nil, fault.Invalid("没有可打包的产物")
	}
	if len(items) > maxBundleItems {
		return nil, fault.Invalid("一次最多打包 200 个产物")
	}
	exporters := map[string]Exporter{}
	for _, one := range kernel.All(s.deps.Registry, Exporters) {
		exporters[one.Name()] = one
	}
	var buffer bytes.Buffer
	writer, used := zip.NewWriter(&buffer), map[string]bool{}
	for index, item := range items {
		entry := &Entry{Inline: item, index: index, userID: userID, service: s, writer: writer, used: used}
		var err error
		if exporter, found := exporters[item.Type]; found {
			err = exporter.Export(ctx, entry)
		} else {
			err = entry.AddText()
		}
		if err != nil {
			return nil, err //nolint:wrapcheck // Entry 的方法已经写明出错的步骤
		}
	}
	if err := writer.Close(); err != nil {
		return nil, fmt.Errorf("close archive: %w", err)
	}
	return buffer.Bytes(), nil
}

// Entry 是压缩包里的一个产物，提供写入文件和读取内容的方法。
type Entry struct {
	Inline

	index   int
	userID  string
	service *ArtifactService
	writer  *zip.Writer
	used    map[string]bool
}

// FileName 返回产物的文件名：优先用标题，没有时用「类型-序号」。标题里没有扩展名时补上 extension。
func (e *Entry) FileName(fallback, extension string) string {
	name := fmt.Sprintf("%s-%d", fallback, e.index)
	if strings.TrimSpace(e.Title) != "" {
		name = CleanName(strings.Map(func(r rune) rune {
			if strings.ContainsRune(`:*?"<>|`, r) {
				return '_'
			}
			return r
		}, e.Title))
	}
	if strings.Contains(name, ".") || extension == "" {
		return name
	}
	return name + "." + extension
}

// LinkName 返回只保存链接时的文件名。
func (e *Entry) LinkName(kind string) string { return fmt.Sprintf("%s-%d.url.txt", kind, e.index) }

func (e *Entry) unique(name string) string {
	if e.used[name] {
		name = fmt.Sprintf("%d_%s", e.index, name)
	}
	e.used[name] = true
	return name
}

// Add 写入一个文件，重名时加上序号。
func (e *Entry) Add(name string, content io.Reader) error { return e.write(e.unique(name), content) }

func (e *Entry) write(name string, content io.Reader) error {
	target, err := e.writer.Create(name)
	if err != nil {
		return fmt.Errorf("create archive entry: %w", err)
	}
	if _, err := io.Copy(target, content); err != nil {
		return fmt.Errorf("write archive entry: %w", err)
	}
	return nil
}

// AddText 把文字内容或链接保存成文字文件。
func (e *Entry) AddText() error {
	text := e.Content
	if text == "" {
		text = e.URL
	}
	return e.Add(e.FileName("artifact", "txt"), strings.NewReader(text))
}

// AddUpload 写入链接指向的上传产物。链接不是上传产物，或者产物已经不存在时返回 false。
func (e *Entry) AddUpload(ctx context.Context) (bool, error) {
	_, id, found := strings.Cut(e.URL, URLPrefix)
	if end := strings.IndexAny(id, "/?#"); end >= 0 {
		id = id[:end]
	}
	if !found || id == "" {
		return false, nil
	}
	artifact, content, err := e.service.Open(ctx, e.userID, id)
	if fault.Is(err, fault.KindNotFound) {
		return false, nil
	}
	if err != nil {
		return false, err
	}
	defer func() { _ = content.Close() }()
	return true, e.Add(artifact.Name(), content)
}

// AddDeployment 把部署的文件放进以标题命名的目录。部署已经不存在或没有文件时返回 false。
func (e *Entry) AddDeployment(ctx context.Context) (bool, error) {
	if e.DeploymentID == "" {
		return false, nil
	}
	content, err := e.service.deps.Deployments.DownloadDeployment(ctx, e.userID, e.DeploymentID)
	if fault.Is(err, fault.KindNotFound) {
		return false, nil
	}
	if err != nil {
		return false, fmt.Errorf("download deployment: %w", err)
	}
	defer func() { _ = content.Close() }()
	raw, err := io.ReadAll(io.LimitReader(content, maxDeployment+1))
	if fault.Is(err, fault.KindNotFound) {
		return false, nil
	}
	if err != nil {
		return false, fmt.Errorf("read deployment: %w", err)
	}
	if len(raw) > maxDeployment {
		return false, fault.New(fault.KindTooLarge, "部署的文件过大，请单独下载")
	}
	source, err := zip.NewReader(bytes.NewReader(raw), int64(len(raw)))
	if err != nil {
		return false, fmt.Errorf("open deployment archive: %w", err)
	}
	folder := e.unique(e.FileName("deploy", ""))
	for _, file := range source.File {
		if err := e.copy(path.Join(folder, file.Name), file); err != nil {
			return false, err
		}
	}
	return len(source.File) > 0, nil
}

func (e *Entry) copy(name string, file *zip.File) error {
	content, err := file.Open()
	if err != nil {
		return fmt.Errorf("open archive entry: %w", err)
	}
	defer func() { _ = content.Close() }()
	return e.write(name, content)
}
