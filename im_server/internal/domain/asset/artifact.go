package asset

import (
	"bytes"
	"context"
	"fmt"
	"io"
	"log/slog"
	"time"

	"agenthub/internal/infra/interfaces"
	"agenthub/internal/kernel"
	"agenthub/internal/shared/clock"
)

// MaxArtifact 是上传产物的大小上限。
const MaxArtifact = 20 << 20

const listLimit = 200

// Artifact 是用户上传的产物，例如头像。
type Artifact struct{ data interfaces.ArtifactRecord }

// Name 返回文件名。
func (a *Artifact) Name() string { return a.data.Name }

// ContentType 返回内容的类型。
func (a *Artifact) ContentType() string { return a.data.ContentType }

// ArtifactDeps 是产物服务的依赖，全部来自 infra 的统一接口。
type ArtifactDeps struct {
	Artifacts   interfaces.ArtifactRepository
	Blobs       interfaces.BlobStore
	Deployments interfaces.DeploymentGateway
	Welding     interfaces.WeldingPreviews
	IDs         interfaces.IDGenerator
	Registry    *kernel.Registry
	Now         func() time.Time
	Logger      *slog.Logger
}

// ArtifactService 管理上传的产物，并把消息里的产物打包。
type ArtifactService struct{ deps ArtifactDeps }

// NewArtifactService 创建产物服务。
func NewArtifactService(deps ArtifactDeps) *ArtifactService { return &ArtifactService{deps: deps} }

// Upload 保存产物。
func (s *ArtifactService) Upload(ctx context.Context, userID, name, contentType string, content []byte) (*Artifact, error) {
	id := s.deps.IDs.NewID()
	size, _, err := s.deps.Blobs.Save(ctx, id, bytes.NewReader(content), MaxArtifact)
	if err != nil {
		return nil, fmt.Errorf("save artifact: %w", err)
	}
	artifact := &Artifact{data: interfaces.ArtifactRecord{ID: id, OwnerID: userID, Name: CleanName(name),
		ContentType: contentType, Size: size, CreatedAt: clock.From(s.deps.Now())}}
	if err := s.deps.Artifacts.Create(ctx, artifact.data); err != nil {
		if cleanup := s.deps.Blobs.Delete(context.WithoutCancel(ctx), id); cleanup != nil {
			s.deps.Logger.ErrorContext(ctx, "remove orphan artifact failed", "artifact_id", id, "error", cleanup)
		}
		return nil, fmt.Errorf("create artifact: %w", err)
	}
	return artifact, nil
}

// List 返回自己上传的产物，新的在前。
func (s *ArtifactService) List(ctx context.Context, userID string) ([]*Artifact, error) {
	records, err := s.deps.Artifacts.ListOwned(ctx, userID, listLimit)
	if err != nil {
		return nil, fmt.Errorf("list artifacts: %w", err)
	}
	items := make([]*Artifact, 0, len(records))
	for _, record := range records {
		items = append(items, &Artifact{data: record})
	}
	return items, nil
}

// Open 打开自己上传的产物。
func (s *ArtifactService) Open(ctx context.Context, userID, id string) (*Artifact, io.ReadCloser, error) {
	record, err := s.deps.Artifacts.FindOwned(ctx, id, userID)
	if err != nil {
		return nil, nil, fmt.Errorf("find artifact: %w", err)
	}
	content, err := s.deps.Blobs.Open(ctx, id)
	if err != nil {
		return nil, nil, fmt.Errorf("open artifact: %w", err)
	}
	return &Artifact{data: record}, content, nil
}
