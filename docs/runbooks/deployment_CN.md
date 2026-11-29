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
  --authguard-secret-file /private/authguard-secrets.env
helm upgrade --install sigbot deploy/helm/sigbot \
  --namespace sigbot-system --timeout 10m \
  -f /tmp/sigbot-image-values.json -f "$SIGBOT_VALUES_FILE"
kubectl -n sigbot-system rollout status deployment/sigbot-server --timeout=10m
kubectl -n sigbot-system rollout status deployment/sigbot-controller --timeout=10m
```

Redis Cluster 使用 CloudPirates 上游 Chart 与 Redis 官方镜像。初始化依赖上游 post-install Job，因此先让 Helm 完成 Hook，再执行上述 rollout 检查；不要用 `--wait` 让应用就绪阻塞其依赖的初始化 Hook。集群恢复仅更新节点间连接，不重置持久化节点 ID、槽位或数据。

AWS/GCP/Vault 使用 `bootstrap/setup-secret-{aws,gcp,vault}.sh`，共同遵循 `bootstrap/sigbot-secret.env.example` 的 Canonical Payload；可选同步 Kubernetes Secret，不另建 Values 体系。Authguard 独立维护 Payload/Bootstrap，需要时向 Kubernetes Bootstrap 传 `--authguard-secret-file`。不要提交填好的 env 文件。

租户 Namespace 为 `sigbot.controller.workerNamespacePrefix`（默认 `sigbot-t`）加完整租户 UUID。`sigbot.controller.tenantIds` 列出要预置的身份；安装前准备对应 Namespace 和禁用 token 自动挂载的 `sigbot-worker` ServiceAccount，Chart 只对这些 Namespace 生成限定 Role/RoleBinding。每个租户的运行时 Secret/ConfigMap 和日志 PVC 仍须单独准备，不复制平台或其他租户凭据。Worker 登记的 namespace 必须完全匹配；跨 namespace API 使用 FQDN 与明确 namespace selector。可用 `helm template` 分别渲染两个 Chart；完整部署验证由 use-case runner 负责。

正式 Chart 默认开启 `middleware.{postgres,redis,emqx,minio,jaeger,prometheus}.enabled` 以及 `timescaledb.enabled`、`pgvector.enabled`、`grafana.enabled`。将对应开关设为 `false` 并配置 `external` 连接值，即可连接自建中间件；PostgreSQL、Redis 可引用独立准备的凭据 Secret。Case 仅提供覆盖值，不维护第二套中间件 Chart。

普通业务库使用 Bitnami PostgreSQL Chart 的标准镜像；TimescaleDB 使用 Timescale 上游 Chart 与官方镜像。pgvector 使用独立的 PostgreSQL Chart 实例和 [pgvector 官方镜像](https://github.com/pgvector/pgvector#docker)，通过 `pgvector` 别名与业务 PostgreSQL 分开；此实例复用标准 Chart 模板，不与业务库共享凭据、卷或扩展初始化。

<a id="authguard"></a>

## 部署设置

Authguard 是默认启用的独立中间件依赖：`authguard.enabled=true` 随平台 Release 安装 AuthN、AuthZ、Web、Envoy Gateway 及专属 PostgreSQL/Redis，不嵌入 Sigbot 进程，也不复制 IAM 表。上游子 Chart 与平台共用 Release Namespace（默认 `sigbot-system`）；Authguard 凭据单独由 `--authguard-secret-file` bootstrap，API Adapter 通过 Secret 引用共享 AuthZ 签名密钥。已有外部 Authguard 时才显式设置 `authguard.enabled=false`，并向 Bootstrap 传 `--external-authguard`，配置对应 Gateway、验证器及 Secret 引用。

`sigbot.api.gateway.hostnames`、`authguard.authguard.authn.applications` 和 AuthN/Web 路由配置为同源。登录 `/auth/login`、账户安全 `/auth/account/security` 与静态主题资源由 Gateway 转发到 Authguard Web；认证协议由 AuthN 处理。业务页右上角 `Access Management` 打开同源 `/principals`，IAM 的 Principal/Policy 页面和管理 API 由 Gateway 转到真实 Authguard 服务。管理 API 仍要求 Authguard 管理凭据，登录会话不自动等于管理权限。

需要平台拥有 TLS Gateway 时，设置 `sigbot.api.gateway.{enabled,create}=true`、`tlsSecretName`、`className`、`name`，并关闭上游 `authguard.envoy_gateway.ext_authz.gateway.create`，统一使用同一 Gateway 名称。接入已有 Gateway 时保持 `create=false`。主题通过 `authguard.theme.files` 指定 Chart 内的 CSS/静态文件，`global.authguard.themeConfigMap` 和 `themeRevision` 控制挂载与更新；默认 `files/authguard-theme/sigbot.css` 只影响 `sigbot` Application。修改不可变主题资源时需递增 `themeRevision`，主题配置仍独立于 IAM 逻辑。Authguard 2.3.2 官方 Web 提供 /auth/assets/authguard-remoteEntry.js；同一入口还提供独立个人菜单项，Host 回调拥有设置、导航和退出生命周期，菜单专属 Shadow 样式保持紧凑中英与图标呈现；
Sigbot 通过 ESM Module Federation 懒加载并共享 React 19.3.0 单例。访问管理替换工作区主体，
保留业务 Header；远程侧栏/页面使用 Shadow DOM 隔离，语言/主题由 Host 受控 props 同步。
/auth/management/api/* 重写至独立 AuthZ API，/api/* 继续归 Sigbot。
主题包使用 .authguard-root[data-application-theme='sigbot'] 与 --authguard-* 变量；
管理凭据仅在 Host 内存保留。轮换业务 Secret 时递增 `secrets.revision`。

E2E 使用 `sigbot.e2e.test` 等 mock 域名、用例生成的证书和测试身份，并局部配置浏览器解析；不要求真实业务域名、宿主机 hosts 修改或预存浏览器会话。生产域名和生产凭据不写入用例。

Prometheus 通过上游 `prometheus.serverFiles.prometheus.yml.scrape_configs` 配置采集；`grafana.enabled` 提供 Controller 加九组件仪表盘。管理监听保持私网。[存储与 Bootstrap 边界](../architecture/overview_CN.md#deployment-contracts)与租户中间件分离。

用 `make e2e-docker` / `make e2e-k8s` 验收，并核对[带日期的证据与缺口](../development/handover.md#acceptance)；渲染成功或平台健康不表示租户 Run 或 Hosted Login 全链通过。

API 模板统一放在 `templates/api/`，按 config、bootstrap、storage、workload、network、gateway 分层，YAML 文件统一以 `http-` 或 `a2a-` 开头。Web Deployment、Service、HTTPRoute 分文件；HTTP 与 A2A 使用各自的受保护路由，A2A discovery 保持公开。业务入口仅使用 Envoy Gateway/HTTPRoute，旧 `sigbot.api.ingress` 配置与 Ingress 模板已移除。

Redis 恢复资源是指向 Controller 所有脚本的符号链接，打包进平台 Redis 的 ConfigMap。业务 Redis 使用 CloudPirates Chart/Redis 官方镜像，Authguard 独立使用 Bitnami Redis；这个复用官方 redis-cli 的编排用于全集群地址变化后的恢复，保留节点 ID、槽位与数据，因此保留该必要资源。

Authguard Redis 保持 Bitnami 7.0.14 Debian 11 r3 构建，固定为公开可获取的归档标签 `docker.io/bitnamilegacy/redis-cluster:7.0.14-debian-11-r3`，Aliyun 配置也使用完整标签。原 `bitnami/redis-cluster:7.0.14` 短标签不可获取；归档镜像的后续生命周期/安全升级单独处理，本次不更换 Redis 版本或拓扑。
