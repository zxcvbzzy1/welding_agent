package agent

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"

	"agenthub/internal/infra/interfaces"
	"agenthub/internal/shared/fault"
)

// maxSimulation 是一次仿真数据的大小上限。
const maxSimulation = 64 << 20

// WeldingService 读取焊接工具展示过的点云和仿真。
type WeldingService struct{ previews interfaces.WeldingPreviews }

// NewWeldingService 创建焊接预览服务。
func NewWeldingService(previews interfaces.WeldingPreviews) *WeldingService {
	return &WeldingService{previews: previews}
}

// PointCloud 下载自己的点云，返回文件名和内容。
func (s *WeldingService) PointCloud(ctx context.Context, ownerID, id string) (string, io.ReadCloser, error) {
	name, content, err := s.previews.DownloadPointCloud(ctx, ownerID, id)
	return name, content, wrap("download point cloud", err)
}

// Simulation 读取自己的机械臂仿真。
func (s *WeldingService) Simulation(ctx context.Context, ownerID, id string) (json.RawMessage, error) {
	_, content, err := s.previews.DownloadRobotSimulation(ctx, ownerID, id)
	if err != nil {
		return nil, wrap("download robot simulation", err)
	}
	defer func() { _ = content.Close() }()
	raw, err := io.ReadAll(io.LimitReader(content, maxSimulation+1))
	if err != nil {
		return nil, fmt.Errorf("read robot simulation: %w", err)
	}
	if len(raw) > maxSimulation {
		return nil, fault.New(fault.KindTooLarge, "仿真数据过大")
	}
	if !json.Valid(raw) {
		return nil, errors.New("robot simulation is not valid JSON")
	}
	return raw, nil
}
