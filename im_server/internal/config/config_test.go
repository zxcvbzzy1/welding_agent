package config

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"
)

const token = "0123456789abcdef0123456789abcdef"

const valid = `
env: dev
http: {listen: "127.0.0.1:8010"}
agent_flow: {address: "127.0.0.1:50051", token: "` + token + `"}
mongo: {url: "mongodb://127.0.0.1", database: im_test}
redis: {url: "redis://127.0.0.1/0", key_prefix: "agenthub-dev:im"}
auth: {session_ttl: 168h}
storage: {root: ./data}
`

func TestParseValid(t *testing.T) {
	cfg, err := parse(strings.NewReader(valid))
	require.NoError(t, err)
	assert.Equal(t, 7*24*time.Hour, cfg.Auth.SessionTTL)
	assert.Equal(t, "im_test", cfg.Mongo.Database)
	assert.Empty(t, cfg.Plugins.Disabled, "插件默认全部启用")
}

func TestParseDisabledPlugins(t *testing.T) {
	cfg, err := parse(strings.NewReader(valid + `plugins: {disabled: ["favorite"]}`))
	require.NoError(t, err)
	assert.Equal(t, []string{"favorite"}, cfg.Plugins.Disabled)
}

func TestParseCustomKeyPrefix(t *testing.T) {
	cfg, err := parse(strings.NewReader(strings.Replace(valid, "agenthub-dev:im", "my-team:im", 1)))
	require.NoError(t, err)
	assert.Equal(t, "my-team:im", cfg.Redis.KeyPrefix)
}

func TestLoadResolvesPathsFromTheConfigFile(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "im_server.yaml")
	require.NoError(t, os.WriteFile(path, []byte(valid), 0o600))
	cfg, err := Load(path)
	require.NoError(t, err)
	assert.Equal(t, filepath.Join(dir, "data"), cfg.Storage.Root)
	assert.Empty(t, cfg.AgentFlow.TLSCA)
}

func TestParseRejects(t *testing.T) {
	cases := map[string]struct{ old, replacement, want string }{
		"环境名":      {"env: dev", "env: test", "env 必须是"},
		"缺少环境":     {"env: dev", "", "env 必须是"},
		"令牌太短":     {token, "short", "agent_flow.token"},
		"键前缀为空":    {"agenthub-dev:im", "", "redis.key_prefix"},
		"键前缀只有空格":  {"agenthub-dev:im", "  ", "redis.key_prefix"},
		"Redis 为空": {"redis://127.0.0.1/0", "", "redis.url"},
		"写错字段名":    {"database:", "databse:", "databse"},
	}
	for name, tc := range cases {
		t.Run(name, func(t *testing.T) {
			_, err := parse(strings.NewReader(strings.Replace(valid, tc.old, tc.replacement, 1)))
			require.ErrorContains(t, err, tc.want)
			assert.NotContains(t, err.Error(), token)
		})
	}
}

// 示例文件只缺少必须由用户填写的两项，不能有写错的字段。
func TestExampleOnlyMissesSecrets(t *testing.T) {
	file, err := os.Open("../../../config/im_server.example.yaml")
	require.NoError(t, err)
	defer func() { _ = file.Close() }()
	_, err = parse(file)
	require.Error(t, err)
	assert.Len(t, strings.Split(err.Error(), "\n"), 2)
	assert.ErrorContains(t, err, "agent_flow.token")
	assert.ErrorContains(t, err, "redis.url")
}
