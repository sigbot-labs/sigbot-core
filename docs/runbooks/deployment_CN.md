# 部署

[English](deployment.md) · [文档索引](../index_CN.md) · [排障](troubleshooting_CN.md)

## 前置依赖

- 在仓库根目录执行，准备 Python 3.12/PyYAML、Docker Compose v2 或 Helm 3/kubectl，以及可访问的目标环境。从源码构建另需[开发工具链](../development/build-and-test.md)。
- 配置真实 Gateway/Application 域名、TLS/HTTPS 回跳、Authguard Policy 和私有 Secret 文件。浏览器 `/auth/login`、`/auth/account/security`、`POST /auth/logout` 走同源 Authguard 路由；HTTP、A2A 和生成的 MCP 均遵循[身份契约](../architecture/platform/api/api_CN.md#iam)。
- 启用 Run 前，预置远端 Worker 隔离网络或 Namespace、Runtime Secret、ServiceAccount/Egress 和持久日志存储，通过 API 登记匹配的租户级 `cluster_info`；后续组件/中间件由 [Controller](../architecture/platform/controller/controller_CN.md) 调和。
- 用 `make image-source` 查看镜像源。示例使用 `IN_CN_GFW=false` / `IMAGE_SOURCE=global`；CN 环境改为 `true` / `aliyun`。`use-cases/marketpulse-autonomy-quantification/util/images.py` 是唯一 Catalog。需要时设置 `HTTPS_PROXY=http://127.0.0.1:8800`；新镜像通过既定跳板拉取流程，例如 `~/mirror-pull.sh <image>`。

<a id="docker"></a>

## Docker Compose

首次部署前，将 `deploy/docker/.env.example` 复制为 `deploy/docker/.env`，私下填写真实 Secret/镜像值并设权限 `600`。单独准备 Authguard/Gateway；Compose 健康不代表浏览器登录可用。

配置就绪后执行：

```bash
set -eu
make build-image IN_CN_GFW=false VERSION=1.0.0
make docker-up IN_CN_GFW=false
make docker-logs
```

`build-image` 构建 PyO3 Runtime 与 Web 镜像。其他批准的 Registry 可覆盖 `SIGBOT_IMAGE`/`SIGBOT_WEB_IMAGE`。Rootful Podman 可配置 `CONTAINER_CLI='sudo -n --preserve-env podman'` 和 Compose v2 Provider；构建传递 Proxy、Version、Commit 与受限 Cargo 并发。

Compose 启动控制面 PostgreSQL/Redis、执行迁移，再启动 API、独立 Controller 和 Web；EMQX、MinIO、Jaeger、Prometheus 属于标准产品中间件。默认 Compose profiles 开启全部产品中间件；Makefile 先加载示例默认值，再加载私有 env-file，通过私有文件的 `COMPOSE_PROFILES` 与连接变量连接自建服务。九个数据面组件依赖已登记 Worker，由 Controller 动态启动；预创建并带归属标签的 Docker 网络/env-file 必须与记录匹配，不回退默认 Bridge。`make docker-down` 停止环境并保留卷，包括 PostgreSQL 的 `business-postgres-v1`。

<a id="kubernetes"></a>

## Kubernetes 与 Helm

先准备真实 Values 和私有 Secret 文件，替换下面两个示例路径；Bootstrap 失败必须中止安装。

```bash
set -eu
export KUBECONFIG=/etc/rancher/k3s/k3s.yaml
export IMAGE_SOURCE=global
SIGBOT_SECRET_FILE=/private/sigbot-secrets.env
SIGBOT_VALUES_FILE=/path/to/actual-business-values.yaml
python3 use-cases/marketpulse-autonomy-quantification/util/images.py --source "$IMAGE_SOURCE" --format helm > /tmp/sigbot-image-values.json
make lint-helm
deploy/helm/sigbot/bootstrap/setup-secret-k8s.sh \
  --namespace sigbot-system \
  --secret-file "$SIGBOT_SECRET_FILE" \
  --bundled-authguard \
  --authguard-secret-file /private/authguard-storage.env \
  --authguard-authn-env-file /private/authguard-authn.env \
  --authguard-authz-env-file /private/authguard-authz.env
helm upgrade --install sigbot deploy/helm/sigbot \
  --namespace sigbot-system --timeout 10m \
  -f /tmp/sigbot-image-values.json -f "$SIGBOT_VALUES_FILE"
kubectl -n sigbot-system rollout status deployment/sigbot-server --timeout=10m
kubectl -n sigbot-system rollout status deployment/sigbot-controller --timeout=10m
```

Redis 使用标准 Bitnami redis-cluster Chart，固定镜像与 Authguard 对齐，Bootstrap 提供已有 Secret。另提供标准 etcd Chart 供 EtcdDiscovery 使用。既有 Redis 部署升级前需显式制定数据/拓扑迁移方案，不得将 Redis 8 数据直接挂到 Redis 7，也不得自动替换卷。

AWS/GCP/Vault 使用 `bootstrap/setup-secret-{aws,gcp,vault}.sh`，共同遵循 `bootstrap/sigbot-secret.env.example` 的 Canonical Payload；可选同步 Kubernetes Secret，不另建 Values 体系。Authguard 独立维护 Payload/Bootstrap，需要时向 Kubernetes Bootstrap 传 `--authguard-secret-file`。不要提交填好的 env 文件。

租户 Namespace 为 `sigbot.controller.workerNamespacePrefix`（默认 `sigbot-t`）加完整租户 UUID。`sigbot.controller.tenantIds` 列出要预置的身份；安装前准备对应 Namespace 和禁用 token 自动挂载的 `sigbot-worker` ServiceAccount，Chart 只对这些 Namespace 生成限定 Role/RoleBinding。每个租户的运行时 Secret/ConfigMap 和日志 PVC 仍须单独准备，不复制平台或其他租户凭据。Worker 登记的 namespace 必须完全匹配；跨 namespace API 使用 FQDN 与明确 namespace selector。可用 `helm template` 分别渲染两个 Chart；完整部署验证由 use-case runner 负责。

正式 Chart 默认开启 `middleware.{postgres,redis,emqx,minio,jaeger,prometheus}.enabled` 以及 `timescaledb.enabled`、`pgvector.enabled`、`grafana.enabled`。将对应开关设为 `false` 并配置 `external` 连接值，即可连接自建中间件；PostgreSQL、Redis 可引用独立准备的凭据 Secret。Case 仅提供覆盖值，不维护第二套中间件 Chart。

普通业务库使用 Bitnami PostgreSQL Chart 的标准镜像；TimescaleDB 使用 Timescale 上游 Chart 与官方镜像。pgvector 使用独立的 PostgreSQL Chart 实例和 [pgvector 官方镜像](https://github.com/pgvector/pgvector#docker)，通过 `pgvector` 别名与业务 PostgreSQL 分开；此实例复用标准 Chart 模板，不与业务库共享凭据、卷或扩展初始化。

<a id="authguard"></a>

## AuthGuard 部署

Sigbot 锁定 AuthGuard 6.2.0 及对应发布的 Rust、Python SDK。`deploy/helm/authguard-server` 将上游 Chart 接入 `authguard.server`。

| 模式 | `authguard.server.enabled` | `authguard.integration.enabled` |
| --- | --- | --- |
| 独立运行（默认） | false | false |
| 随应用部署 IAM | true | true |
| 使用共享 IAM | false | true |

独立模式使用工作台自己的设置和业务路由。需要访问受保护 API 时，设置 `sigbot.api.standalone.{tokenSecretName,tenantId,environment,principalId}`，并在 Secret 中提供 `SIGBOT_STANDALONE_TOKEN`。独立模式的 Datafeed 使用配置的本地 API 凭据。

两种 IAM 模式均使用 `deploy/helm/sigbot/overlays` 下相应的配置文件，并填入 HTTPS issuer、Application ID 和部署环境。业务 Secret 提供 `AUTHGUARD__AUTHZ__SCOPE_DELIVERY__DIRECT_CONTEXT_HMAC_KEY` 与 `AUTHGUARD__SDK__AUTHZ__TOKEN_PUBLIC_KEY_BASE64`。每个使用 `private_key_jwt` 的工作负载单独注册 OIDC 客户端并挂载 PKCS#8 私钥。

- **随应用部署 IAM。** 安装前分别初始化 AuthN、AuthZ 与存储 Secret。在 `authguard.server.authguard.backend-apps` 注册精确域名和 HTTPS 返回地址。从锁定 Chart 渲染出运行配置，补齐后通过 `--set-file authguard.server.authguard.authguard-config=PATH` 提供。设置 canonical issuer，启用重签和 `authz.policy`，并注册 S256 PKCE 客户端。同源客户端使用 Application ID 和 issuer 下精确的 `/auth/oidc/callback`。AuthZ Secret 持有重签私钥与 `AG_AUTHZ_CANONICAL_TOKEN_PUBLIC_KEY_BASE64`。Web 和 AuthN 绑定业务 TLS Gateway。通过 `authguard.server.theme.files` 与 `global.authguard.themeRevision` 挂载登录主题。
- **使用共享 IAM。** 由 IAM 运维方注册 Application、OIDC 客户端、Policy 和 RoleBinding。在真实 Gateway 检查 issuer discovery、TLS 信任及 SecurityPolicy。复用已批准的平台路由，或在 `authguard.integration.upstreams` 配置 Web、AuthN、AuthZ 的 Service 引用、TLS 信任及所需的跨 Namespace 授权。异源部署注册 Sigbot 的精确 HTTPS `/oidc/callback`，并允许业务 Origin 调用 token endpoint。网页仅在内存持有 USER token，退出时清除令牌，并在 discovery 提供退出端点时调用它。

业务策略通过有权限的 `PUT /api/v1/policy` 导入。Sigbot 使用 `urn:iam:default:sigbot:<tenant-uuid>:<router-relative-path>`，校验签名操作和租户。为每项操作设置精确的 HTTP 方法与路径。如果工作负载仅能访问一个 Workflow，以可信 `project_id` 约束该 Workflow UUID。员工 Profile 使用用户会话读取权限。

访问管理替换工作区主体并保留业务 Header。ESM 远程模块共享 React 19.3.0，样式通过 Shadow DOM 隔离。`/auth/management/api/*` 重写至 AuthZ，`/api/*` 继续由 Sigbot 提供。管理凭据仅在 Host 内存保留。轮换业务 Secret 时递增 `secrets.revision`。

E2E 使用 `sigbot.e2e.test` 等 mock 域名、用例生成的证书和测试身份，并局部配置浏览器解析。生产域名和生产凭据不写入用例。

Prometheus 通过上游 `prometheus.serverFiles.prometheus.yml.scrape_configs` 配置采集。`grafana.enabled` 提供 Controller 与九组件仪表盘。管理监听保持私网。[存储与 Bootstrap 边界](../architecture/overview_CN.md#deployment-contracts)与租户中间件分离。

用 `make e2e-docker` / `make e2e-k8s` 验收，并核对[带日期的证据与缺口](../development/handover.md#acceptance)。

API 模板统一放在 `templates/api/`，按 config、bootstrap、storage、workload、network、gateway 分层，YAML 文件统一以 `http-` 或 `a2a-` 开头。Web Deployment、Service、HTTPRoute 分文件。HTTP 与 A2A 使用各自路由，A2A discovery 保持公开。业务入口仅使用 Envoy Gateway/HTTPRoute。

AuthGuard Redis 使用归档镜像 `docker.io/bitnamilegacy/redis-cluster:7.0.14-debian-11-r3`，Aliyun 配置也使用完整标签。
