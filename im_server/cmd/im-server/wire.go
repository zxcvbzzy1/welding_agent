package main

import (
	"fmt"
	"log/slog"
	"time"

	"agenthub/internal/api"
	"agenthub/internal/config"
	"agenthub/internal/domain/agent"
	"agenthub/internal/domain/asset"
	"agenthub/internal/domain/chat"
	"agenthub/internal/domain/identity"
	"agenthub/internal/domain/notification"
	"agenthub/internal/domain/task"
	"agenthub/internal/flow"
	"agenthub/internal/infra/agentflow"
	"agenthub/internal/infra/mongo"
	"agenthub/internal/infra/redis"
	"agenthub/internal/infra/security"
	"agenthub/internal/kernel"
	"agenthub/internal/plugins"
	"agenthub/internal/worker"
)

// launchWindow 是 agent_flow 不可用时，任务最多等待多久。
const launchWindow = time.Minute

// wire 把 infra 的实现交给各个业务，再组成流程、接口和后台。只有这里能看到具体的实现。
func wire(cfg config.Config, c connections, logger *slog.Logger) (*worker.Worker, api.Deps, error) {
	ids, now, registry := security.UUIDs{}, time.Now, kernel.NewRegistry()
	users, err := identity.NewService(identity.Deps{Users: mongo.NewUsers(c.mongo), Sessions: mongo.NewSessions(c.mongo),
		Hasher: security.Argon2id{}, Tokens: security.Tokens{}, IDs: ids, Now: now, TTL: cfg.Auth.SessionTTL})
	if err != nil {
		return nil, api.Deps{}, fmt.Errorf("build identity service: %w", err)
	}
	services := newServices(c, registry, logger)
	if err := registry.Load(plugins.Builtin(plugins.Deps{Messages: services.Messages, Favorites: services.Favorites,
		Files: services.Files}), cfg.Plugins.Disabled); err != nil {
		return nil, api.Deps{}, fmt.Errorf("load plugins: %w", err)
	}
	// 后台跟踪任务，任务结束时又可能启动下一轮，所以流程先创建，后台创建好以后才会收到任务。
	var background *worker.Worker
	flows := flow.New(services, flow.DispatchFunc(func(runID string) { background.Dispatch(runID) }))
	background = worker.New(worker.Deps{Follower: flow.NewTracker(flows), Unfinished: mongo.NewRuns(c.mongo),
		Leases: redis.NewLeases(c.redis), Logger: logger})
	background.Schedule(
		worker.Job{Name: "resend-events", Run: services.Events.Resend},
		worker.Job{Name: "sweep-files", Run: flows.SweepFiles},
		worker.Job{Name: "delete-conversations", Run: flows.ResumeDeletions},
		worker.Job{Name: "advance-queues", Run: flows.ResumeQueues},
	)
	return background, api.Deps{
		Auth: users, Flows: flows, Conversations: services.Conversations, Tasks: services.Tasks,
		Favorites: services.Favorites, Files: services.Files,
		Artifacts: asset.NewArtifactService(asset.ArtifactDeps{Artifacts: mongo.NewArtifacts(c.mongo), Blobs: c.artifacts,
			Deployments: c.flow, Welding: c.flow, IDs: ids, Registry: registry, Now: now, Logger: logger}),
		Agents: services.Agents, Contexts: agent.NewContextService(c.flow),
		Skills: agent.NewSkillService(c.flow), Knowledge: agent.NewKnowledgeService(c.flow, c.flow),
		Deployments: agent.NewDeploymentService(c.flow), Welding: agent.NewWeldingService(c.flow),
		Memory: services.Memories, Performance: agent.NewPerformanceService(c.flow), Logger: logger,
		Checks: map[string]api.Pinger{"mongo": c.mongo, "redis": c.redis, "agent_flow": c.flow},
	}, nil
}

// newServices 创建流程要用到的各个业务。业务之间互相看不到。
func newServices(c connections, registry *kernel.Registry, logger *slog.Logger) flow.Services {
	ids, now := security.UUIDs{}, time.Now
	chats := chat.Deps{Conversations: mongo.NewConversations(c.mongo), Messages: mongo.NewMessages(c.mongo),
		Favorites: mongo.NewFavorites(c.mongo), IDs: ids, Registry: registry, Now: now, DefaultMode: task.ModeReact}
	return flow.Services{
		Conversations: chat.NewConversationService(chats),
		Messages:      chat.NewMessageService(chats),
		Favorites:     chat.NewFavoriteService(chats),
		Tasks: task.NewService(task.Deps{Runs: mongo.NewRuns(c.mongo), Gateway: c.flow, Confirmations: c.flow, Permissions: c.flow,
			Training: c.flow, IDs: ids, Registry: registry, Now: now, Logger: logger, LaunchWindow: launchWindow}),
		Files: asset.NewFileService(asset.FileDeps{Files: mongo.NewFiles(c.mongo), Links: mongo.NewFileLinks(c.mongo),
			Blobs: c.files, Remote: agentflow.NewInputFiles(c.flow, c.files), IDs: ids, Now: now, Logger: logger}),
		Agents:     agent.NewService(c.flow, c.flow),
		Workspaces: agent.NewWorkspaceService(c.flow),
		Memories:   agent.NewMemoryService(c.flow, c.flow, c.flow),
		Events: notification.NewService(notification.Deps{Events: mongo.NewEvents(c.mongo), Stream: redis.NewStream(c.redis),
			IDs: ids, Now: now, Logger: logger}),
		Leases: redis.NewLeases(c.redis),
		Logger: logger,
	}
}
