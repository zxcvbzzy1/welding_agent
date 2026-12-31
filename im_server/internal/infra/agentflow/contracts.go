package agentflow

import "agenthub/internal/infra/interfaces"

// 编译时检查：客户端实现了 infra 的统一接口。
var (
	_ interfaces.RunGateway          = (*Client)(nil)
	_ interfaces.ConfirmationGateway = (*Client)(nil)
	_ interfaces.PermissionGateway   = (*Client)(nil)
	_ interfaces.AgentCatalog        = (*Client)(nil)
	_ interfaces.ToolCatalog         = (*Client)(nil)
	_ interfaces.SkillCatalog        = (*Client)(nil)
	_ interfaces.WorkspaceGateway    = (*Client)(nil)
	_ interfaces.DeploymentGateway   = (*Client)(nil)
	_ interfaces.WeldingPreviews     = (*Client)(nil)
	_ interfaces.KnowledgeBases      = (*Client)(nil)
	_ interfaces.KnowledgeDocuments  = (*Client)(nil)
	_ interfaces.MemoryStore         = (*Client)(nil)
	_ interfaces.MemoryBatches       = (*Client)(nil)
	_ interfaces.MemorySettings      = (*Client)(nil)
	_ interfaces.ModelMetrics        = (*Client)(nil)
	_ interfaces.TrainingExports     = (*Client)(nil)
	_ interfaces.InputFileGateway    = (*InputFiles)(nil)
)
