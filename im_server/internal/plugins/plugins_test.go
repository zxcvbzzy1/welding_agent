package plugins_test

import (
	"archive/zip"
	"bytes"
	"io"
	"testing"

	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"

	"agenthub/internal/domain/asset"
	"agenthub/internal/domain/chat"
	"agenthub/internal/domain/task"
	"agenthub/internal/infra/fake"
	"agenthub/internal/kernel"
	"agenthub/internal/plugins"
)

func bundle(t *testing.T, service *asset.ArtifactService, items ...asset.Inline) map[string]string {
	t.Helper()
	raw, err := service.Bundle(t.Context(), "u", items)
	require.NoError(t, err)
	archive, err := zip.NewReader(bytes.NewReader(raw), int64(len(raw)))
	require.NoError(t, err)
	files := map[string]string{}
	for _, file := range archive.File {
		content, err := file.Open()
		require.NoError(t, err)
		text, err := io.ReadAll(content)
		require.NoError(t, err)
		files[file.Name] = string(text)
	}
	return files
}

func newArtifacts(t *testing.T, disabled ...string) *asset.ArtifactService {
	t.Helper()
	w, registry := fake.New(), kernel.NewRegistry()
	w.Flow.Previews = map[string]string{"u/cloud": "ply", "u/sim": "{}", "other/secret": "x"}
	require.NoError(t, registry.Load(plugins.Builtin(plugins.Deps{}), disabled))
	return asset.NewArtifactService(asset.ArtifactDeps{Artifacts: w.Artifacts, Blobs: w.Blobs, Deployments: w.Flow, Welding: w.Flow,
		IDs: w.IDs, Registry: registry, Now: w.Clock.Now, Logger: w.Logger})
}

func TestExport(t *testing.T) {
	cases := []struct {
		item          asset.Inline
		name, content string
	}{
		{asset.Inline{Type: "document", Title: "说明", Content: "正文", Format: "md"}, "说明.md", "正文"},
		{asset.Inline{Type: "document", MimeType: "application/json", Content: "{}"}, "document-0.json", "{}"},
		{asset.Inline{Type: "document", Title: "a/b:c.txt", Content: "x"}, "a_b_c.txt", "x"},
		{asset.Inline{Type: "diff", After: "新"}, "diff-0.diff", "新"},
		{asset.Inline{Type: "web", URL: "http://x"}, "web-0.url.txt", "http://x"},
		{asset.Inline{Type: "web", Title: "页", HTML: "<p>"}, "页.html", "<p>"},
		{asset.Inline{Type: "image", URL: "data:image/svg+xml;base64,PHN2Zz4="}, "image-0.svg", "<svg>"},
		{asset.Inline{Type: "image", URL: "http://x/a.png"}, "image-0.url.txt", "http://x/a.png"},
		{asset.Inline{Type: "deploy", Title: "站点", URL: "http://x"}, "站点.txt", "http://x"},
		{asset.Inline{Type: "point_cloud", URL: "/a", PointCloudID: "cloud"}, "cloud.ply", "ply"},
		{asset.Inline{Type: "point_cloud", URL: "/a", PointCloudID: "secret"}, "point-cloud-0.url.txt", "/a"},
		{asset.Inline{Type: "point_cloud", URL: "http://x/a.ply"}, "point-cloud-0.url.txt", "http://x/a.ply"},
		{asset.Inline{Type: "robot_simulation", URL: "/s", SimulationID: "sim"}, "sim.json", "{}"},
		{asset.Inline{Type: "robot_simulation", URL: "/s", SimulationID: "secret"}, "robot-simulation-0.url.txt", "/s"},
		{asset.Inline{Type: "unknown", Content: "x"}, "artifact-0.txt", "x"},
	}
	service := newArtifacts(t)
	for _, c := range cases {
		assert.Equal(t, map[string]string{c.name: c.content}, bundle(t, service, c.item))
	}
}

func TestExportUploadedImage(t *testing.T) {
	service := newArtifacts(t)
	_, err := service.Upload(t.Context(), "u", "头像.png", "image/png", []byte("png"))
	require.NoError(t, err)
	image := asset.Inline{Type: "image", URL: "http://host" + asset.URLPrefix + "id-001?x=1"}
	assert.Equal(t, map[string]string{"头像.png": "png", "1_头像.png": "png"}, bundle(t, service, image, image))
}

func TestDisabledPluginsProvideNothing(t *testing.T) {
	service := newArtifacts(t, "artifact")
	assert.Equal(t, map[string]string{"说明.txt": "正文"},
		bundle(t, service, asset.Inline{Type: "document", Title: "说明", Content: "正文", Format: "md"}))

	registry := kernel.NewRegistry()
	require.NoError(t, registry.Load(plugins.Builtin(plugins.Deps{}), []string{"content", "artifact", "mode", "question", "creation", "favorite"}))
	assert.Empty(t, kernel.All(registry, chat.ContentTypes))
	assert.Empty(t, kernel.All(registry, task.Modes))
	assert.Empty(t, kernel.All(registry, task.Interactions))
	assert.Empty(t, kernel.All(registry, task.ContextSources))
	assert.Error(t, kernel.NewRegistry().Load(plugins.Builtin(plugins.Deps{}), []string{"plan"}), "名称写错要报错")
}
