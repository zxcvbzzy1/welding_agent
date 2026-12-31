package api

import (
	"log/slog"
	"net/http"
	"time"

	"github.com/gin-contrib/cors"
	"github.com/gin-contrib/requestid"
	"github.com/gin-gonic/gin"
	sloggin "github.com/samber/slog-gin"

	"agenthub/internal/domain/agent"
	"agenthub/internal/domain/asset"
)

const maxJSONBody = 4 << 20

// Deps 是路由需要的依赖。
type Deps struct {
	Auth           AuthService
	Flows          Flows
	Conversations  ConversationService
	Tasks          TaskService
	Favorites      FavoriteService
	Files          FileService
	Artifacts      ArtifactService
	Agents         AgentService
	Contexts       ContextService
	Skills         SkillService
	Knowledge      KnowledgeService
	Deployments    DeploymentService
	Welding        WeldingService
	Memory         MemoryService
	Performance    PerformanceService
	Checks         map[string]Pinger
	Logger         *slog.Logger
	AllowedOrigins []string
	// Closing 关闭后，所有事件流连接立即结束，让服务可以退出。
	Closing <-chan struct{}
	// HeartbeatEvery 是事件流的心跳间隔，0 表示使用默认值。
	HeartbeatEvery time.Duration
}

// NewRouter 组装全部路由。只有注册、登录和健康检查不需要令牌，
// 其他路由都必须挂在 private 或 uploads 分组下。
func NewRouter(deps Deps) *gin.Engine {
	engine := gin.New()
	engine.HandleMethodNotAllowed = true
	engine.Use(requestid.New(), sloggin.New(deps.Logger), recovery(deps.Logger))
	if len(deps.AllowedOrigins) > 0 {
		engine.Use(cors.New(cors.Config{
			AllowOrigins:  deps.AllowedOrigins,
			AllowMethods:  []string{http.MethodGet, http.MethodPost, http.MethodPut, http.MethodPatch, http.MethodDelete},
			AllowHeaders:  []string{"Authorization", "Content-Type", "Last-Event-ID"},
			ExposeHeaders: []string{"X-Request-ID", "Content-Disposition"},
		}))
	}
	engine.NoRoute(func(c *gin.Context) { abort(c, http.StatusNotFound, "接口不存在") })
	engine.NoMethod(func(c *gin.Context) { abort(c, http.StatusMethodNotAllowed, "请求方法不支持") })

	h := handler{deps: deps, errs: errorWriter{logger: deps.Logger}}
	auth := authHandler{service: deps.Auth, errs: h.errs}
	engine.GET("/health", healthHandler{checks: deps.Checks, logger: deps.Logger}.get)

	public := engine.Group("/api/im", limitBody(maxJSONBody))
	public.POST("/auth/register", auth.register)
	public.POST("/auth/login", auth.login)

	private := engine.Group("/api/im", requireUser(deps.Auth, h.errs), limitBody(maxJSONBody))
	private.GET("/auth/me", auth.me)
	private.POST("/auth/logout", auth.logout)
	h.chatRoutes(private)
	h.contentRoutes(private)
	h.catalogRoutes(private)
	h.knowledgeRoutes(private.Group("/knowledge-bases"))
	h.memoryRoutes(private.Group("/memory"))

	// 上传接口各自限制大小，必须放在鉴权之后。
	uploads := engine.Group("/api/im", requireUser(deps.Auth, h.errs))
	uploads.POST("/files/upload", limitBody(asset.MaxFile+multipartExtra), h.uploadFile)
	uploads.POST("/knowledge-bases/:id/documents", limitBody(agent.MaxKnowledgeFile+multipartExtra), h.uploadKnowledge)
	uploads.POST("/artifacts/upload", limitBody(maxArtifactBody), h.uploadArtifact)
	uploads.POST("/artifacts/bundle", limitBody(maxArtifactBody), h.bundleArtifacts)
	uploads.POST("/conversations/:id/workspace/import", limitBody(maxImportBody), h.importWorkspace)
	return engine
}

func (h handler) chatRoutes(r *gin.RouterGroup) {
	r.GET("/activity", h.activity)
	r.GET("/conversations", h.listConversations)
	r.POST("/conversations", h.createConversation)
	r.GET("/conversations/:id", h.getConversation)
	r.PATCH("/conversations/:id", h.updateConversation)
	r.DELETE("/conversations/:id", h.deleteConversation)
	r.GET("/conversations/:id/events", h.conversationEvents)
	r.GET("/conversations/:id/messages", h.listMessages)
	r.POST("/conversations/:id/messages", h.postMessage)
	r.POST("/conversations/:id/messages/:message_id/regenerate", h.regenerate)
	r.GET("/conversations/:id/tasks", h.listTasks)
	r.POST("/conversations/:id/tasks", h.startTask)
	r.GET("/conversations/:id/workspace", h.getWorkspace)
	r.GET("/conversations/:id/permissions", h.listPermissions)
	r.PATCH("/conversations/:id/permissions", h.updatePermissions)
	r.DELETE("/conversations/:id/permissions/:permission_id", h.revokePermission)

	r.GET("/tasks/active", h.activeTasks)
	r.GET("/tasks/:id", h.getTask)
	r.POST("/tasks/:id/cancel", h.cancelTask)

	r.GET("/runs/:id/events", h.runEvents)
	r.GET("/runs/:id/context-usage", h.contextUsage)
	r.GET("/runs/:id/context", h.contextSnapshot)
	r.GET("/runs/:id/confirmations", h.listConfirmations)
	r.POST("/runs/:id/confirmations/:confirmation_id", h.resolveConfirmation)
	r.POST("/runs/:id/confirmations/:confirmation_id/answer", h.answerQuestion)
	r.POST("/runs/:id/confirmations/:confirmation_id/create", h.confirmCreation)
	r.POST("/runs/:id/edits/:edit_id/apply", h.applyEdit)
	r.PUT("/runs/:id/files", h.saveText)
}

func (h handler) contentRoutes(r *gin.RouterGroup) {
	r.POST("/messages/:id/actions", h.recordAction)
	r.POST("/messages/:id/favorite", h.favoriteMessage)
	r.POST("/messages/:id/withdraw", h.withdrawMessage)
	r.PUT("/messages/:id/rating", h.rateMessage)
	r.GET("/favorites", h.listFavorites)
	r.POST("/favorites", h.createFavorite)
	r.PATCH("/favorites/:id", h.updateFavorite)
	r.DELETE("/favorites/:id", h.deleteFavorite)

	r.GET("/files", h.listFiles)
	r.GET("/files/:id/download", h.downloadFile)
	r.DELETE("/files/:id", h.deleteFile)
	r.GET("/artifacts", h.listArtifacts)
	r.GET("/artifacts/:id", h.getArtifact)

	r.POST("/training-exports/preview", h.previewTrainingExport)
	r.POST("/training-exports", h.exportTrainingData)

	r.GET("/deployments", h.listDeployments)
	r.DELETE("/deployments/:id", h.stopDeployment)
	r.POST("/deployments/:id/restart", h.restartDeployment)
	r.POST("/deployments/:id/touch", h.touchDeployment)
	r.GET("/deployments/:id/download", h.downloadDeployment)
	r.GET("/point-clouds/:id", h.downloadPointCloud)
	r.GET("/robot-simulations/:id", h.getRobotSimulation)
}

func (h handler) catalogRoutes(r *gin.RouterGroup) {
	r.GET("/agents", h.listAgents)
	r.POST("/agents", h.createAgent)
	r.GET("/agents/:id", h.getAgent)
	r.PATCH("/agents/:id", h.updateAgent)
	r.DELETE("/agents/:id", h.deleteAgent)
	r.GET("/agents/:id/tool-config", h.getToolConfig)
	r.PATCH("/agents/:id/tool-config", h.updateToolConfig)
	r.GET("/agents/:id/context-layout", h.getContextLayout)
	r.PUT("/agents/:id/context-layout", h.saveContextLayout)
	r.DELETE("/agents/:id/context-layout", h.resetContextLayout)
	r.GET("/contexts", h.listContexts)
	r.GET("/tools", h.listTools)
	r.GET("/model-performance", h.modelPerformance)

	r.GET("/skills", h.listSkills)
	r.POST("/skills", h.createSkill)
	r.GET("/skills/:id", h.getSkill)
	r.PUT("/skills/:id", h.updateSkill)
	r.POST("/skills/:id/copy", h.copySkill)
	r.DELETE("/skills/:id", h.deleteSkill)
}

func (h handler) memoryRoutes(r *gin.RouterGroup) {
	r.GET("/blocks", h.listMemories)
	r.GET("/blocks/:id", h.getMemory)
	r.DELETE("/blocks/:id", h.deleteMemory)
	r.GET("/sources/:id", h.memorySource)
	r.GET("/document", h.memoryDocument)
	r.GET("/conversations", h.memoryConversations)
	r.GET("/settings", h.retrievalSettings)
	r.PUT("/settings", h.saveRetrievalSettings)
	r.POST("/recall-test", h.testRecall)
	r.GET("/processing-settings", h.processingSettings)
	r.PUT("/processing-settings", h.saveProcessingSettings)
	r.GET("/batches", h.listBatches)
	r.GET("/batches/:id", h.getBatch)
	r.POST("/batches/:id/retry", h.retryBatch)
	r.DELETE("/batches/:id", h.deleteBatch)
}

func (h handler) knowledgeRoutes(r *gin.RouterGroup) {
	r.GET("", h.listKnowledgeBases)
	r.POST("", h.createKnowledgeBase)
	r.PATCH("/:id", h.updateKnowledgeBase)
	r.DELETE("/:id", h.deleteKnowledgeBase)
	r.POST("/:id/search", h.searchKnowledge)
	r.GET("/:id/documents", h.listKnowledgeDocuments)
	r.DELETE("/:id/documents/:doc_id", h.deleteKnowledgeDocument)
	r.POST("/:id/documents/:doc_id/retry", h.retryKnowledgeDocument)
	r.GET("/:id/documents/:doc_id/chunks", h.listKnowledgeChunks)
	r.GET("/:id/documents/:doc_id/download", h.downloadKnowledgeDocument)
}
