package fake

import (
	"context"
	"io"
	"strings"

	"agenthub/internal/shared/fault"
)

func (f *AgentFlow) preview(ownerID, id, extension string) (string, io.ReadCloser, error) {
	content, found := f.Previews[ownerID+"/"+id]
	if !found {
		return "", nil, fault.New(fault.KindNotFound, "预览不存在")
	}
	return id + extension, io.NopCloser(strings.NewReader(content)), nil
}

// DownloadPointCloud 返回 Previews 里的点云。
func (f *AgentFlow) DownloadPointCloud(_ context.Context, ownerID, id string) (string, io.ReadCloser, error) {
	return f.preview(ownerID, id, ".ply")
}

// DownloadRobotSimulation 返回 Previews 里的仿真。
func (f *AgentFlow) DownloadRobotSimulation(_ context.Context, ownerID, id string) (string, io.ReadCloser, error) {
	return f.preview(ownerID, id, ".json")
}
