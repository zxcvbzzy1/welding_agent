// Package agentflow 通过 gRPC 调用 Python 服务，并把结果转换成接口层的数据。
package agentflow

import (
	"context"
	"crypto/tls"
	"crypto/x509"
	"errors"
	"fmt"
	"net"
	"os"
	"time"

	"google.golang.org/grpc"
	"google.golang.org/grpc/credentials"
	"google.golang.org/grpc/credentials/insecure"
	healthpb "google.golang.org/grpc/health/grpc_health_v1"
	"google.golang.org/grpc/keepalive"

	pb "agenthub/gen/agentflow/v1"
)

const (
	maxMessage       = 32 << 20
	keepaliveTime    = 30 * time.Second
	keepaliveTimeout = 10 * time.Second
	defaultTimeout   = 5 * time.Second
	longTimeout      = 60 * time.Second
)

// longMethods 需要调用模型、停止进程或返回大量内容。
var longMethods = map[string]bool{
	pb.KnowledgeService_DeleteKnowledgeBase_FullMethodName:  true,
	pb.KnowledgeService_SearchKnowledge_FullMethodName:      true,
	pb.MemoryService_TestRecall_FullMethodName:              true,
	pb.MemoryService_DeleteMemory_FullMethodName:            true,
	pb.MemoryService_DeleteMemoryBatch_FullMethodName:       true,
	pb.RunService_ListRunEvents_FullMethodName:              true,
	pb.RunService_DeleteRun_FullMethodName:                  true,
	pb.TrainingService_PreviewTrainingExport_FullMethodName: true,
	pb.WorkspaceService_DeleteWorkspace_FullMethodName:      true,
	pb.WorkspaceService_StopDeployment_FullMethodName:       true,
	pb.WorkspaceService_RestartDeployment_FullMethodName:    true,
}

// retryPolicy 只重试读取，以及重复执行结果相同的操作。
const retryPolicy = `{"methodConfig":[{"name":[
{"service":"agentflow.v1.RunService","method":"GetRun"},
{"service":"agentflow.v1.RunService","method":"StartRun"},
{"service":"agentflow.v1.RunService","method":"CancelRun"},
{"service":"agentflow.v1.RunService","method":"ListRunEvents"},
{"service":"agentflow.v1.RunService","method":"GetContextUsage"},
{"service":"agentflow.v1.RunService","method":"GetContextSnapshot"},
{"service":"agentflow.v1.RunService","method":"RateRun"},
{"service":"agentflow.v1.RunService","method":"ListConfirmations"},
{"service":"agentflow.v1.CatalogService","method":"ListAgents"},
{"service":"agentflow.v1.CatalogService","method":"GetAgent"},
{"service":"agentflow.v1.CatalogService","method":"ListContexts"},
{"service":"agentflow.v1.CatalogService","method":"GetContextLayout"},
{"service":"agentflow.v1.CatalogService","method":"UpdateContextLayout"},
{"service":"agentflow.v1.CatalogService","method":"ResetContextLayout"},
{"service":"agentflow.v1.CatalogService","method":"ListTools"},
{"service":"agentflow.v1.CatalogService","method":"GetToolConfig"},
{"service":"agentflow.v1.KnowledgeService","method":"ListKnowledgeBases"},
{"service":"agentflow.v1.KnowledgeService","method":"ListKnowledgeDocuments"},
{"service":"agentflow.v1.KnowledgeService","method":"ListKnowledgeChunks"},
{"service":"agentflow.v1.KnowledgeService","method":"SearchKnowledge"},
{"service":"agentflow.v1.MetricsService","method":"GetModelPerformance"},
{"service":"agentflow.v1.PermissionService","method":"ApproveForConversation"},
{"service":"agentflow.v1.PermissionService","method":"ListPermissions"},
{"service":"agentflow.v1.PermissionService","method":"UpdatePermissions"},
{"service":"agentflow.v1.PermissionService","method":"RevokePermission"},
{"service":"agentflow.v1.PermissionService","method":"CopyPermissions"},
{"service":"agentflow.v1.PermissionService","method":"DeletePermissions"},
{"service":"agentflow.v1.SkillService","method":"ListSkills"},
{"service":"agentflow.v1.SkillService","method":"GetSkill"},
{"service":"agentflow.v1.TrainingService","method":"PreviewTrainingExport"},
{"service":"agentflow.v1.WorkspaceService","method":"ListMissingInputFiles"},
{"service":"agentflow.v1.WorkspaceService","method":"ListDeployments"}],
"retryPolicy":{"maxAttempts":3,"initialBackoff":"0.2s","maxBackoff":"1s","backoffMultiplier":2,
"retryableStatusCodes":["UNAVAILABLE"]}}]}`

// Options 是连接配置。CAFile 为空时不使用 TLS，只允许连接本机。
type Options struct {
	Address string
	Token   string
	CAFile  string
}

// Client 是 agent_flow 的客户端，连接断开后自动重连。
type Client struct {
	conn        *grpc.ClientConn
	runs        pb.RunServiceClient
	catalog     pb.CatalogServiceClient
	knowledge   pb.KnowledgeServiceClient
	memories    pb.MemoryServiceClient
	metrics     pb.MetricsServiceClient
	permissions pb.PermissionServiceClient
	skills      pb.SkillServiceClient
	workspaces  pb.WorkspaceServiceClient
	training    pb.TrainingServiceClient
	welding     pb.WeldingServiceClient
	health      healthpb.HealthClient
}

// Dial 创建客户端。不等待连接成功，agent_flow 可以晚一点启动。
func Dial(options Options) (*Client, error) {
	transport, err := transportCredentials(options)
	if err != nil {
		return nil, err
	}
	conn, err := grpc.NewClient(options.Address,
		grpc.WithTransportCredentials(transport),
		grpc.WithPerRPCCredentials(bearer{token: options.Token, secure: options.CAFile != ""}),
		grpc.WithDefaultServiceConfig(retryPolicy),
		grpc.WithDefaultCallOptions(grpc.MaxCallRecvMsgSize(maxMessage), grpc.MaxCallSendMsgSize(maxMessage)),
		grpc.WithKeepaliveParams(keepalive.ClientParameters{Time: keepaliveTime, Timeout: keepaliveTimeout}),
		grpc.WithChainUnaryInterceptor(unaryInterceptor),
	)
	if err != nil {
		return nil, fmt.Errorf("create agent_flow client: %w", err)
	}
	return &Client{
		conn: conn, runs: pb.NewRunServiceClient(conn), catalog: pb.NewCatalogServiceClient(conn),
		knowledge: pb.NewKnowledgeServiceClient(conn), memories: pb.NewMemoryServiceClient(conn), metrics: pb.NewMetricsServiceClient(conn),
		permissions: pb.NewPermissionServiceClient(conn),
		skills:      pb.NewSkillServiceClient(conn), workspaces: pb.NewWorkspaceServiceClient(conn),
		training: pb.NewTrainingServiceClient(conn), welding: pb.NewWeldingServiceClient(conn), health: healthpb.NewHealthClient(conn),
	}, nil
}

func transportCredentials(options Options) (credentials.TransportCredentials, error) {
	if options.CAFile == "" {
		if !isLoopback(options.Address) {
			return nil, errors.New("agent_flow 不在本机时必须配置 agent_flow.tls_ca")
		}
		return insecure.NewCredentials(), nil
	}
	pem, err := os.ReadFile(options.CAFile)
	if err != nil {
		return nil, fmt.Errorf("read agent_flow.tls_ca: %w", err)
	}
	pool := x509.NewCertPool()
	if !pool.AppendCertsFromPEM(pem) {
		return nil, errors.New("agent_flow.tls_ca 不是有效的 PEM 证书")
	}
	return credentials.NewTLS(&tls.Config{RootCAs: pool, MinVersion: tls.VersionTLS12}), nil
}

func isLoopback(address string) bool {
	host, _, err := net.SplitHostPort(address)
	if err != nil {
		return false
	}
	ip := net.ParseIP(host)
	return host == "localhost" || ip != nil && ip.IsLoopback()
}

// Ping 检查 agent_flow 是否可用。
func (c *Client) Ping(ctx context.Context) error {
	response, err := c.health.Check(ctx, &healthpb.HealthCheckRequest{})
	if err != nil {
		return fmt.Errorf("check agent_flow: %w", err)
	}
	if response.GetStatus() != healthpb.HealthCheckResponse_SERVING {
		return errors.New("agent_flow is not serving")
	}
	return nil
}

// Close 关闭连接。
func (c *Client) Close(context.Context) error {
	if err := c.conn.Close(); err != nil {
		return fmt.Errorf("close agent_flow client: %w", err)
	}
	return nil
}

func unaryInterceptor(ctx context.Context, method string, request, reply any, conn *grpc.ClientConn,
	invoke grpc.UnaryInvoker, options ...grpc.CallOption) error {
	timeout := defaultTimeout
	if longMethods[method] {
		timeout = longTimeout
	}
	ctx, cancel := context.WithTimeout(ctx, timeout)
	defer cancel()
	return translate(invoke(ctx, method, request, reply, conn, options...))
}

type bearer struct {
	token  string
	secure bool
}

func (b bearer) GetRequestMetadata(context.Context, ...string) (map[string]string, error) {
	return map[string]string{"authorization": "Bearer " + b.token}, nil
}

func (b bearer) RequireTransportSecurity() bool { return b.secure }
