package agentflow

import (
	"crypto/sha256"
	"encoding/hex"
	"io"
	"net"
	"testing"

	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"
	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"

	pb "agenthub/gen/agentflow/v1"
	"agenthub/internal/shared/fault"
)

type fakeWelding struct {
	pb.UnimplementedWeldingServiceServer
}

func (fakeWelding) DownloadPointCloud(request *pb.DownloadPointCloudRequest, stream grpc.ServerStreamingServer[pb.DownloadPointCloudResponse]) error {
	if request.GetOwnerId() != "u" {
		return status.Error(codes.NotFound, "点云不存在")
	}
	sum := sha256.Sum256([]byte("ply"))
	for _, item := range []*pb.DownloadPointCloudResponse{
		{Item: &pb.DownloadPointCloudResponse_Name{Name: "a.ply"}},
		{Item: &pb.DownloadPointCloudResponse_Chunk{Chunk: []byte("ply")}},
		{Item: &pb.DownloadPointCloudResponse_Sha256{Sha256: hex.EncodeToString(sum[:])}},
	} {
		if err := stream.Send(item); err != nil {
			return err
		}
	}
	return nil
}

// DownloadRobotSimulation 的摘要不对。
func (fakeWelding) DownloadRobotSimulation(_ *pb.DownloadRobotSimulationRequest, stream grpc.ServerStreamingServer[pb.DownloadRobotSimulationResponse]) error {
	for _, item := range []*pb.DownloadRobotSimulationResponse{
		{Item: &pb.DownloadRobotSimulationResponse_Name{Name: "s.json"}},
		{Item: &pb.DownloadRobotSimulationResponse_Chunk{Chunk: []byte("{}")}},
		{Item: &pb.DownloadRobotSimulationResponse_Sha256{Sha256: "bad"}},
	} {
		if err := stream.Send(item); err != nil {
			return err
		}
	}
	return nil
}

func TestWeldingPreviews(t *testing.T) {
	listener, err := (&net.ListenConfig{}).Listen(t.Context(), "tcp", "127.0.0.1:0")
	require.NoError(t, err)
	server := grpc.NewServer()
	pb.RegisterWeldingServiceServer(server, fakeWelding{})
	go func() { _ = server.Serve(listener) }()
	t.Cleanup(server.Stop)
	client, err := Dial(Options{Address: listener.Addr().String(), Token: "secret"})
	require.NoError(t, err)
	t.Cleanup(func() { _ = client.Close(t.Context()) })

	name, content, err := client.DownloadPointCloud(t.Context(), "u", "p")
	require.NoError(t, err)
	raw, err := io.ReadAll(content)
	require.NoError(t, err)
	require.NoError(t, content.Close())
	assert.Equal(t, "a.ply", name)
	assert.Equal(t, "ply", string(raw))
	_, _, err = client.DownloadPointCloud(t.Context(), "other", "p")
	assert.True(t, fault.Is(err, fault.KindNotFound))

	_, content, err = client.DownloadRobotSimulation(t.Context(), "u", "s")
	require.NoError(t, err)
	_, err = io.ReadAll(content)
	assert.ErrorContains(t, err, "不完整")
}
