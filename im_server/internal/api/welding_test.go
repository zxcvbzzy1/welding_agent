package api

import (
	"log/slog"
	"net/http"
	"testing"

	"github.com/stretchr/testify/assert"

	"agenthub/internal/domain/agent"
	"agenthub/internal/infra/fake"
)

// 登录的用户是 u1，别人的点云和仿真按不存在处理。
func TestWeldingPreviews(t *testing.T) {
	flow := fake.NewAgentFlow()
	flow.Previews = map[string]string{"u1/cloud": "ply", "u1/sim": `{"simulation_id":"sim"}`, "u1/bad": "{", "u2/secret": "{}"}
	router := NewRouter(Deps{Auth: stubAuth{}, Logger: slog.New(slog.DiscardHandler), Welding: agent.NewWeldingService(flow)})

	rec := call(router, http.MethodGet, "/api/im/point-clouds/cloud", "bearer good", "")
	assert.Equal(t, http.StatusOK, rec.Code)
	assert.Equal(t, "ply", rec.Body.String())
	assert.Equal(t, "attachment; filename=cloud.ply", rec.Header().Get("Content-Disposition"))
	assert.Equal(t, "nosniff", rec.Header().Get("X-Content-Type-Options"))
	rec = call(router, http.MethodGet, "/api/im/robot-simulations/sim", "bearer good", "")
	assert.Equal(t, http.StatusOK, rec.Code)
	assert.JSONEq(t, `{"item":{"simulation_id":"sim"}}`, rec.Body.String())
	for path, code := range map[string]int{
		"/api/im/point-clouds/secret": http.StatusNotFound, "/api/im/robot-simulations/secret": http.StatusNotFound,
		"/api/im/robot-simulations/bad": http.StatusInternalServerError,
	} {
		assert.Equal(t, code, call(router, http.MethodGet, path, "bearer good", "").Code, path)
	}
}
