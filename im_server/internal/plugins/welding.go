package plugins

import (
	"context"
	"strings"

	"agenthub/internal/domain/asset"
)

// pointCloudArtifact 导出点云文件，相机服务上的点云保存链接。
type pointCloudArtifact struct{}

func (pointCloudArtifact) Name() string { return "point_cloud" }

func (pointCloudArtifact) Export(ctx context.Context, e *asset.Entry) error {
	if done, err := e.AddPointCloud(ctx); done || err != nil {
		return err
	}
	return e.Add(e.LinkName("point-cloud"), strings.NewReader(e.URL))
}

// simulationArtifact 导出机械臂仿真的 JSON。
type simulationArtifact struct{}

func (simulationArtifact) Name() string { return "robot_simulation" }

func (simulationArtifact) Export(ctx context.Context, e *asset.Entry) error {
	if done, err := e.AddSimulation(ctx); done || err != nil {
		return err
	}
	return e.Add(e.LinkName("robot-simulation"), strings.NewReader(e.URL))
}
