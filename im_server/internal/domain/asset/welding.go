package asset

import (
	"context"
	"fmt"
	"io"

	"agenthub/internal/shared/fault"
)

// AddPointCloud 写入展示过的点云。没有编号或已经不存在时返回 false。
func (e *Entry) AddPointCloud(ctx context.Context) (bool, error) {
	return e.addPreview(ctx, e.PointCloudID, e.service.deps.Welding.DownloadPointCloud)
}

// AddSimulation 写入机械臂仿真的数据。没有编号或已经不存在时返回 false。
func (e *Entry) AddSimulation(ctx context.Context) (bool, error) {
	return e.addPreview(ctx, e.SimulationID, e.service.deps.Welding.DownloadRobotSimulation)
}

func (e *Entry) addPreview(ctx context.Context, id string,
	open func(ctx context.Context, ownerID, id string) (string, io.ReadCloser, error)) (bool, error) {
	if id == "" {
		return false, nil
	}
	name, content, err := open(ctx, e.userID, id)
	if fault.Is(err, fault.KindNotFound) {
		return false, nil
	}
	if err != nil {
		return false, fmt.Errorf("download preview: %w", err)
	}
	defer func() { _ = content.Close() }()
	return true, e.Add(CleanName(name), content)
}
