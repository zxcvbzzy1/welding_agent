// Package config 从 YAML 文件读取并校验 im_server 的配置。
package config

import (
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"strings"
	"time"

	"go.yaml.in/yaml/v3"
)

const minTokenLen = 32

// Config 是 im_server 的全部配置，启动后不再改变。
type Config struct {
	Env       string    `yaml:"env"`
	HTTP      HTTP      `yaml:"http"`
	AgentFlow AgentFlow `yaml:"agent_flow"`
	Mongo     Mongo     `yaml:"mongo"`
	Redis     Redis     `yaml:"redis"`
	Auth      Auth      `yaml:"auth"`
	Storage   Storage   `yaml:"storage"`
	Plugins   Plugins   `yaml:"plugins"`
}

// HTTP 是对外接口的配置。AllowedOrigins 为空时只允许同源访问。
type HTTP struct {
	Listen         string   `yaml:"listen"`
	AllowedOrigins []string `yaml:"allowed_origins"`
}

// AgentFlow 是 Python 服务的 gRPC 地址和令牌。TLSCA 是签发对方证书的 CA，不在同一台机器时必填。
type AgentFlow struct {
	Address string `yaml:"address"`
	Token   string `yaml:"token"`
	TLSCA   string `yaml:"tls_ca"`
}

// Mongo 是聊天业务的数据库。
type Mongo struct {
	URL      string `yaml:"url"`
	Database string `yaml:"database"`
}

// Redis 是事件推送使用的 Redis。KeyPrefix 可以自己取，共用一个库的各套部署和服务不能相同。
type Redis struct {
	URL       string `yaml:"url"`
	KeyPrefix string `yaml:"key_prefix"`
}

// Auth 是登录会话的配置。
type Auth struct {
	SessionTTL time.Duration `yaml:"session_ttl"`
}

// Storage 是附件和上传产物的保存位置。
type Storage struct {
	Root string `yaml:"root"`
}

// Plugins 是插件的开关，默认全部启用。
type Plugins struct {
	Disabled []string `yaml:"disabled"`
}

// Load 读取并校验配置文件。写错字段名会直接报错。
func Load(path string) (Config, error) {
	file, err := os.Open(path) //nolint:gosec // 路径由启动参数指定
	if err != nil {
		return Config{}, fmt.Errorf("open config: %w", err)
	}
	defer func() { _ = file.Close() }()
	cfg, err := parse(file)
	if err != nil {
		return Config{}, fmt.Errorf("config %s: %w", path, err)
	}
	base, err := filepath.Abs(filepath.Dir(path))
	if err != nil {
		return Config{}, fmt.Errorf("config directory: %w", err)
	}
	cfg.locate(base)
	return cfg, nil
}

// locate 让相对路径以配置文件所在目录为准，与启动时的当前目录无关。
func (c *Config) locate(base string) {
	for _, path := range []*string{&c.Storage.Root, &c.AgentFlow.TLSCA} {
		if *path != "" && !filepath.IsAbs(*path) {
			*path = filepath.Join(base, *path)
		}
	}
}

func parse(r io.Reader) (Config, error) {
	decoder := yaml.NewDecoder(r)
	decoder.KnownFields(true)
	var cfg Config
	if err := decoder.Decode(&cfg); err != nil {
		return Config{}, fmt.Errorf("parse yaml: %w", err)
	}
	if err := cfg.validate(); err != nil {
		return Config{}, err
	}
	return cfg, nil
}

func (c Config) validate() error {
	var errs []error
	if c.Env != "dev" && c.Env != "prod" {
		errs = append(errs, errors.New("env 必须是 dev 或 prod"))
	}
	required := []struct{ name, value string }{
		{"http.listen", c.HTTP.Listen},
		{"agent_flow.address", c.AgentFlow.Address},
		{"mongo.url", c.Mongo.URL},
		{"mongo.database", c.Mongo.Database},
		{"redis.url", c.Redis.URL},
		{"redis.key_prefix", c.Redis.KeyPrefix},
		{"storage.root", c.Storage.Root},
	}
	for _, field := range required {
		if strings.TrimSpace(field.value) == "" {
			errs = append(errs, fmt.Errorf("%s 不能为空", field.name))
		}
	}
	if len(c.AgentFlow.Token) < minTokenLen {
		errs = append(errs, fmt.Errorf("agent_flow.token 至少 %d 个字符", minTokenLen))
	}
	if c.Auth.SessionTTL < time.Minute {
		errs = append(errs, errors.New("auth.session_ttl 至少 1m"))
	}
	return errors.Join(errs...)
}
