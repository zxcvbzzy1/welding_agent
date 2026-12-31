package agentflow

import (
	"context"
	"io"

	"google.golang.org/grpc"

	pb "agenthub/gen/agentflow/v1"
)

// named 是带文件名的分块下载，第一条响应是文件名。
type named interface {
	chunk
	GetName() string
}

// openNamed 先读文件名，文件不存在时在这里返回错误。
func openNamed[Res any, Ptr interface {
	*Res
	named
}](ctx context.Context, open func(context.Context) (grpc.ServerStreamingClient[Res], error)) (string, io.ReadCloser, error) {
	ctx, cancel := context.WithCancel(ctx)
	stream, err := open(ctx)
	if err != nil {
		cancel()
		return "", nil, translate(err)
	}
	first, err := stream.Recv()
	if err != nil {
		cancel()
		return "", nil, translate(err)
	}
	content, err := newDownload[Res, Ptr](stream, cancel, idleTimeout)
	return Ptr(first).GetName(), content, err
}

// DownloadPointCloud 下载展示过的点云，返回文件名和 PLY 内容。
func (c *Client) DownloadPointCloud(ctx context.Context, ownerID, id string) (string, io.ReadCloser, error) {
	return openNamed(ctx, func(ctx context.Context) (grpc.ServerStreamingClient[pb.DownloadPointCloudResponse], error) {
		return c.welding.DownloadPointCloud(ctx, &pb.DownloadPointCloudRequest{OwnerId: ownerID, PointCloudId: id})
	})
}

// DownloadRobotSimulation 下载机械臂仿真，返回文件名和 JSON 内容。
func (c *Client) DownloadRobotSimulation(ctx context.Context, ownerID, id string) (string, io.ReadCloser, error) {
	return openNamed(ctx, func(ctx context.Context) (grpc.ServerStreamingClient[pb.DownloadRobotSimulationResponse], error) {
		return c.welding.DownloadRobotSimulation(ctx, &pb.DownloadRobotSimulationRequest{OwnerId: ownerID, SimulationId: id})
	})
}
