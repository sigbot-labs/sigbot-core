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

Redis uses the standard Bitnami redis-cluster chart and the same pinned image as Authguard. Bootstrap supplies existing Secrets. Controller also vendors the standard etcd chart for EtcdDiscovery. Before upgrading an existing Redis deployment, plan an explicit data/topology migration; do not attach Redis 8 data to Redis 7 or replace volumes automatically.

AWS/GCP/Vault use `bootstrap/setup-secret-{aws,gcp,vault}.sh` with the same canonical payload from `bootstrap/sigbot-secret.env.example`; optional Kubernetes mirroring does not create another values tree. Authguard has its own payload/bootstrap; pass `--authguard-secret-file` to the Kubernetes bootstrap when appropriate. Never commit populated env files.

Tenant namespaces combine `sigbot.controller.workerNamespacePrefix` (default `sigbot-t`) with the complete tenant UUID. List identities in `sigbot.controller.tenantIds` and provision their namespaces and token-free `sigbot-worker` ServiceAccounts before Helm installation; the chart grants scoped Roles/RoleBindings only in those namespaces. Provision each tenant's runtime Secret/ConfigMap and log PVC separately; platform/other-tenant credentials are not copied. Worker registration must use that exact namespace. Cross-namespace API calls use FQDNs and explicit namespace selectors. Use `helm template` to render either chart for review. Full deployment verification is owned by the use-case runner.

The formal chart enables `middleware.{postgres,redis,emqx,minio,jaeger,prometheus}.enabled` plus `timescaledb.enabled`, `pgvector.enabled` and `grafana.enabled` by default. Set a middleware flag to `false` to retain an existing deployment and configure its `external` connection values. PostgreSQL and Redis also accept independently provisioned credential Secret references. Case deployment code only supplies overrides; it does not own a second middleware chart.

Business storage uses the stock Bitnami PostgreSQL chart image. TimescaleDB uses its upstream chart and official image. An independent PostgreSQL chart instance runs the [official pgvector image](https://github.com/pgvector/pgvector#docker) under the `pgvector` alias. It reuses standard chart templates while keeping credentials, volumes and extension initialization separate from business PostgreSQL.

<a id="authguard"></a>

## AuthGuard deployment

Sigbot pins AuthGuard 6.2.0 and the matching Rust and Python SDK revision. The wrapper at `deploy/helm/authguard-server` packages the upstream chart as `authguard.server`.

| Deployment | `authguard.server.enabled` | `authguard.integration.enabled` |
| --- | --- | --- |
| Standalone (default) | false | false |
| Bundled IAM | true | true |
| Shared IAM | false | true |

Standalone uses its own workspace settings and routes. Set `sigbot.api.standalone.{tokenSecretName,tenantId,environment,principalId}` and supply `SIGBOT_STANDALONE_TOKEN` in that Secret to authenticate to the API. A standalone Datafeed uses the configured local API credential.

For either IAM mode, use the corresponding overlay under `deploy/helm/sigbot/overlays` and configure the trusted HTTPS issuer, Application ID and environment. The API Secret supplies `AUTHGUARD__AUTHZ__SCOPE_DELIVERY__DIRECT_CONTEXT_HMAC_KEY` and `AUTHGUARD__SDK__AUTHZ__TOKEN_PUBLIC_KEY_BASE64`. Each workload gets its own OIDC client and mounted PKCS#8 key for `private_key_jwt`.

- **Bundled IAM.** Bootstrap separate AuthN, AuthZ and storage Secrets. Register the exact application hosts and HTTPS return URIs under `authguard.server.authguard.backend-apps`. Edit the runtime YAML from the pinned Chart and supply it with `--set-file authguard.server.authguard.authguard-config=PATH`. Set the canonical issuer, enable re-signing and `authz.policy`, and register the UI's S256 PKCE client. A first-party UI uses its Application ID as client ID and the issuer's exact `/auth/oidc/callback`. The AuthZ role Secret contains the re-signing key and `AG_AUTHZ_CANONICAL_TOKEN_PUBLIC_KEY_BASE64`. Attach AuthGuard Web and AuthN to the business TLS Gateway. The chart-local theme is attached through `authguard.server.theme.files` and `global.authguard.themeRevision`.
- **Shared IAM.** Coordinate the Application, OIDC clients, policy and RoleBindings with the IAM operator. Check issuer discovery, backend TLS and the live SecurityPolicy on the Sigbot routes. Use approved platform routes or configure `authguard.integration.upstreams` for the Web, AuthN and AuthZ Service backends with their trust policies and any cross-namespace grants. For a separate issuer origin, register the business origin's exact `/oidc/callback` and allow that origin for token exchange. Sigbot holds the USER access token in memory. Logout clears that token and uses the issuer's logout endpoint when advertised.

Import business policies using authenticated `PUT /api/v1/policy`. Sigbot uses `urn:iam:default:sigbot:<tenant-uuid>:<router-relative-path>` and checks the signed operation and tenant. Use exact HTTP methods and narrow paths. Bind the workload's trusted `project_id` to its Workflow UUID when access should be limited to that workflow. The employee Profile uses the user's own session and grants.

Access Management replaces the workspace body while keeping the business header mounted. The ESM remotes share React 19.3.0 and scope their styles in Shadow DOM. The `/auth/management/api/*` route rewrites to AuthZ. The `/api/*` routes stay with Sigbot. Management credentials remain in host memory. Increment `secrets.revision` when rotating business credentials.

E2E generates its own mock domain (`sigbot.e2e.test`), certificates and users, with browser-local DNS mapping. It needs no production domain, hosts-file change or pre-existing browser session.

Configure scraping through the upstream `prometheus.serverFiles.prometheus.yml.scrape_configs` values. `grafana.enabled` exposes Controller plus nine component dashboards. Management listeners stay private. [Storage/bootstrap boundaries](../architecture/overview.md#deployment-contracts) remain distinct from tenant middleware.

Use `make e2e-docker` / `make e2e-k8s` for acceptance. Consult the [dated evidence and gaps](../development/handover.md#acceptance).

API templates live under `templates/api/`, split into config, bootstrap, storage, workload, network and gateway layers. YAML filenames start with `http-` or `a2a-`. Each Web workload, Service and HTTPRoute is a separate resource file. HTTP and A2A have separate routes and A2A discovery remains public. Business ingress uses Envoy Gateway/HTTPRoute exclusively.

AuthGuard Redis uses the archived `docker.io/bitnamilegacy/redis-cluster:7.0.14-debian-11-r3` image. The Aliyun profile uses the full tag.
