# Deployment

[中文](deployment_CN.md) · [Documentation index](../index.md) · [Troubleshooting](troubleshooting.md)

## Prerequisites

- Run commands from the repository root with Python 3.12/PyYAML, Docker Compose v2 or Helm 3/kubectl and a reachable target. Source builds additionally require the [development toolchain](../development/build-and-test.md).
- Supply actual Gateway/Application hostnames, TLS/HTTPS return URIs, Authguard policies and private Secret files. Keep browser `/auth/login`, `/auth/account/security` and `POST /auth/logout` on the same-origin Authguard route. [Identity requirements](../architecture/platform/api/api.md#iam) apply to HTTP, A2A and generated MCP.
- Provision the remote Worker's isolated network or namespace, runtime Secrets, ServiceAccount/egress rules and persistent log storage before enabling a Run. Register matching tenant-scoped `cluster_info` through the API. [Controller](../architecture/platform/controller/controller.md) owns subsequent component/middleware reconciliation.
- Use `make image-source` to inspect registry selection. Examples use `IN_CN_GFW=false` / `IMAGE_SOURCE=global`; choose `true` / `aliyun` for the CN profile. `use-cases/marketpulse-autonomy-quantification/util/images.py` is the only image catalog. Set `HTTPS_PROXY=http://127.0.0.1:8800` when required; new images must use the configured jump-host mirror-pull workflow, such as `~/mirror-pull.sh <image>`.

<a id="docker"></a>

## Docker Compose

Before first deployment, copy `deploy/docker/.env.example` to `deploy/docker/.env`, set its real Secret/image values privately and restrict permissions to `600`. Prepare Authguard/Gateway separately; Compose health does not establish an authenticated browser session.

Run this block after configuration is ready:

```bash
set -eu
make build-image IN_CN_GFW=false VERSION=1.0.0
make docker-up IN_CN_GFW=false
make docker-logs
```

`build-image` builds the PyO3 runtime and Web image. Override `SIGBOT_IMAGE`/`SIGBOT_WEB_IMAGE` for an approved registry. Rootful Podman can set `CONTAINER_CLI='sudo -n --preserve-env podman'` with a Compose v2 provider. Builds propagate proxy/version/commit and bounded Cargo jobs.

Compose starts control-plane PostgreSQL/Redis, applies migrations, then starts API, independent Controller and Web. EMQX, MinIO, Jaeger and Prometheus are standard product middleware. The default Compose profiles enable all product middleware; Makefile loads the example defaults before the private env-file. Change `COMPOSE_PROFILES` and connection variables in that private file to reuse external services. All nine data-plane components require a registered Worker and are dynamically started by Controller. The pre-created labelled Docker network/env-file must match that Worker; there is no default-bridge fallback. `make docker-down` stops the fixture and retains volumes, including the `business-postgres-v1` PostgreSQL data volume.

<a id="kubernetes"></a>

## Kubernetes and Helm

Prepare real values and private Secret files before running this block; replace the two example paths. Bootstrap failure aborts installation.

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

Redis Cluster uses the upstream CloudPirates chart and the official Redis image. Let Helm finish its post-install initialization hook before checking application rollouts; `--wait` would otherwise make application readiness block the dependency initialization hook. Recovery reconnects persisted members without resetting their IDs, slots or data.

AWS/GCP/Vault use `bootstrap/setup-secret-{aws,gcp,vault}.sh` with the same canonical payload from `bootstrap/sigbot-secret.env.example`; optional Kubernetes mirroring does not create another values tree. Authguard has its own payload/bootstrap; pass `--authguard-secret-file` to the Kubernetes bootstrap when appropriate. Never commit populated env files.

Tenant namespaces combine `sigbot.controller.workerNamespacePrefix` (default `sigbot-t`) with the complete tenant UUID. List identities in `sigbot.controller.tenantIds` and provision their namespaces and token-free `sigbot-worker` ServiceAccounts before Helm installation; the chart grants scoped Roles/RoleBindings only in those namespaces. Provision each tenant's runtime Secret/ConfigMap and log PVC separately; platform/other-tenant credentials are not copied. Worker registration must use that exact namespace. Cross-namespace API calls use FQDNs and explicit namespace selectors. Use `helm template` to render either chart for review. Full deployment verification is owned by the use-case runner.

The formal chart enables `middleware.{postgres,redis,emqx,minio,jaeger,prometheus}.enabled` plus `timescaledb.enabled`, `pgvector.enabled` and `grafana.enabled` by default. Set a middleware flag to `false` to retain an existing deployment and configure its `external` connection values. PostgreSQL and Redis also accept independently provisioned credential Secret references. Case deployment code only supplies overrides; it does not own a second middleware chart.

Business storage uses the stock Bitnami PostgreSQL chart image. TimescaleDB uses its upstream chart and official image. An independent PostgreSQL chart instance runs the [official pgvector image](https://github.com/pgvector/pgvector#docker) under the `pgvector` alias. It reuses standard chart templates while keeping credentials, volumes and extension initialization separate from business PostgreSQL.

<a id="authguard"></a>

## Deployment settings

Authguard is an independent middleware dependency enabled by default. `authguard.enabled=true` installs real AuthN, AuthZ, Web, Envoy Gateway and dedicated PostgreSQL/Redis services with the platform release, in its release namespace (`sigbot-system` by default). Its credentials have a separate `--authguard-secret-file` bootstrap; API adapters reference the AuthZ signing Secret. Only an explicitly external Authguard uses `authguard.enabled=false` and Bootstrap `--external-authguard`, with operator-supplied Gateway, verifier and Secret configuration.

Configure `sigbot.api.gateway.hostnames`, `authguard.authguard.authn.applications` and AuthN/Web routes for one origin. Gateway routes `/auth/login`, `/auth/account/security` and theme assets to Authguard Web, authentication protocols to AuthN, and the account menu's `Access Management` link (`/principals`) to the real IAM Principal/Policy pages. IAM APIs retain their own management credential requirement; a login cookie alone grants no administrative access.

For a platform-owned TLS Gateway, enable `sigbot.api.gateway.{enabled,create}`, configure `tlsSecretName`, `className` and `name`, disable `authguard.envoy_gateway.ext_authz.gateway.create`, and use the same Gateway name for Authguard routes. Keep `create=false` when attaching to an existing Gateway. Customize Hosted Login through chart-local `authguard.theme.files` and `global.authguard.{themeConfigMap,themeRevision}`; the default `files/authguard-theme/sigbot.css` is scoped to the `sigbot` Application. Increment `themeRevision` when changing these immutable theme assets. Authguard 2.3.2 Web publishes /auth/assets/authguard-remoteEntry.js with revalidation; the same entry supplies independent profile items. Host callbacks own settings/navigation/logout, and menu-only Shadow styles preserve the compact ZH/EN and icon presentation;
the Sigbot Vite host loads its ESM modules lazily using singleton React 19.3.0.
Access Management replaces the workspace body with the remote management sidebar/pages while
the business header stays mounted. Remote CSS is scoped in Shadow DOM. The /auth/management/api/*
route rewrites to the independent AuthZ API; /api/* stays with Sigbot.
Language/theme are controlled props; management credentials remain in host memory.
Theme packs use .authguard-root[data-application-theme='sigbot'] and --authguard-* variables.
Increment `secrets.revision` when rotating business credentials.

E2E generates its own mock domain (`sigbot.e2e.test`), certificates and users, with browser-local DNS mapping. It needs no production domain, hosts-file change or pre-existing browser session.

Configure scraping through the upstream `prometheus.serverFiles.prometheus.yml.scrape_configs` values; `grafana.enabled` exposes Controller plus nine component dashboards. Management listeners stay private. [Storage/bootstrap boundaries](../architecture/overview.md#deployment-contracts) remain distinct from tenant middleware.

Use `make e2e-docker` / `make e2e-k8s` for acceptance. Consult the [dated evidence and gaps](../development/handover.md#acceptance); successful rendering or a healthy platform does not prove a full tenant Run or Hosted Login flow.

API templates live under `templates/api/`, split into config, bootstrap, storage, workload, network and gateway layers. YAML filenames start with `http-` or `a2a-`; each Web workload, Service and HTTPRoute is a separate resource file. HTTP and A2A have separate protected routes and A2A discovery remains public. Business ingress uses Envoy Gateway/HTTPRoute exclusively; the legacy `sigbot.api.ingress` values and Ingress template are removed.

The Redis recovery asset is a symlink to the Controller-owned script, packaged into its ConfigMap for platform Redis. Business Redis uses the CloudPirates chart/official Redis image; Authguard uses Bitnami Redis independently. The shared redis-cli orchestration is required for cluster-wide address changes while preserving node IDs, slots and data.

Authguard Redis remains the same Bitnami 7.0.14 Debian 11 r3 build, now pinned to the publicly available `docker.io/bitnamilegacy/redis-cluster:7.0.14-debian-11-r3` archive tag. The former short `bitnami/redis-cluster:7.0.14` tag is unavailable; the full tag is also used by the Aliyun profile. This is an archived vendor build, so a future Redis lifecycle/security upgrade is separate from this topology cleanup.
