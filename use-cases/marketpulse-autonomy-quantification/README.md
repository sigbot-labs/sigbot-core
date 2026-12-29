# Marketpulse autonomy quantification E2E

This case keeps component deployments, vertical scenarios and run evidence together. Twitter, TruthSocial and OpenAI are explicit external boundaries. Datafeed, Evaluator, Strategy, Order, Wallet and Backtest run production Rust components and embedded PyO3 callbacks. `runner.py` is the only case execution entry point; the root Makefile discovers every case.

## Portable acceptance contract

The runner prepares mock DNS (`sigbot.e2e.test`), test certificates, private credentials and real Authguard users/grants. No production domain, pre-existing browser session, adjacent repository checkout, hosts-file modification or manually prepared database is required. AuthN/AuthZ/Web, Envoy, storage, caches, messaging and Sigbot components run for real. Only external social, market/policy and model APIs are explicit mocks; official exchange SDKs still execute their real transport and normalization logic. Policy HTTPS trusts the generated CA and keeps certificate validation enabled.

The Kubernetes case explicitly installs an independent Authguard middleware release; Docker uses the same Authguard runtime and a real Envoy data plane. Hosted Login, account security and the account menu's `Access Management` pages traverse that Gateway. The formal chart supplies the application theme ConfigMap. The runner registers test identities and obtains scoped internal Datafeed grants through the actual AuthZ Check API; it does not HMAC-sign fake contexts. Browser DNS mapping is process-local. `MARKETPULSE_BROWSER_STORAGE_STATE` is unnecessary.

## Run

The single `web` journey uses one fresh browser session through the HTTPS Gateway.
It checks actual Overview counts, persisted prices/news, connections, workflow events,
notification receipts, workers, five-node configuration persistence, start/stop requests
and mode mismatch rejection. AuthGuard 6.2.0 Access Management loads as an ESM Module Federation remote through
the same Envoy origin. Its Shadow DOM and MemoryRouter own the management body;
Sigbot retains its header and workspace state. Sidebar/profile entries use one route.
Paper/Live, ZH/EN, light/dark, Access Management and management credentials share the
personal menu. Credentials stay masked and in memory; login does not grant IAM rights.
No API response is intercepted. All screenshots are collected under `reports/<UTC>/web/`.
The earlier `web-full` group is merged into `web`; dated historical reports retain their
original directory layout.
Paper/Live is the first account-menu setting. It applies throughout the workspace and is
sent to the backend; Runs retain the mode frozen at launch. New tabs default to Paper.
Language and appearance are device preferences. Deployment environment is independent;
custom backend identifiers survive login and IAM navigation.

From the repository root:

```bash
make build test
make e2e-docker E2E_ARGS='--rounds 2' E2E_TIMEOUT=300
make e2e-k8s E2E_ARGS='--reuse-build' E2E_TIMEOUT=360
# Only reuse an already owned and initialized environment:
make e2e E2E_ARGS='--reuse-environment --reuse-build --rounds 2'
```

`make e2e` runs Docker then Kubernetes. `deploy/sigbot/config/matrix.json` selects 13 scenario groups for each backend, including the Redis recovery verifier within `recovery-replay`. Direct `runner.py` supports repeated/comma-separated `--scenario`, rounds, deployer, timeout, deploy, build reuse and cleanup. For a focused run:

```bash
cd use-cases/marketpulse-autonomy-quantification
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m playwright install chromium
.venv/bin/python runner.py --scenario workflow-start,market-data,decision,execution-settlement,delivery-audit,recovery-replay,web --reuse-build --timeout 300
.venv/bin/python runner.py --stop-runtime --reuse-build
```

`E2E_PYTHON` selects an existing interpreter. `PLAYWRIGHT_CHROMIUM_EXECUTABLE` reuses compatible Chromium; legacy `MARKETPULSE_CHROMIUM_PATH` remains readable. A configured executable avoids another browser download. `CONTAINER_CLI` selects local Docker/Podman, including `sudo -n podman`; `PODMAN_COMPOSE_PROVIDER` can select Compose v2. Rust integration builds use one job and clean `target/` before building if it exceeds 20 GiB. Restricted networks can use `HTTPS_PROXY=http://127.0.0.1:8800`.

## Configuration and retained data

`deploy/sigbot/config/config.yaml` contains endpoints, identity scope and credential environment references. `CaseEnvironment` loads the shared image catalog and generates local fixture credentials in private `.runtime/fixture.env` (directory 0700, file 0600). Existing fixture credentials can be supplied explicitly. Deployment rejects conflicting database passwords and unrelated remote database URLs. Scoped four-hour MQTT JWTs authenticate the case; they are separate from Authguard browser identity.

The root registry probe/`IN_CN_GFW` selects `IMAGE_SOURCE=aliyun|global`; Aliyun mode rejects foreign registry overrides. Image availability is still required. Loopback ports are PostgreSQL 15449, EMQX 18883, MinIO 19000, Kafka 19092, Web 15173, the HTTPS Gateway 18443 and external mocks 18481–18483/18487–18488. Kubernetes forwarding adds 10000. Containers have bounded resources.

The formal Chart and Compose deploy ordinary PostgreSQL, TimescaleDB and pgvector separately, with independent endpoints, credentials and volumes. Business storage uses the stock Bitnami PostgreSQL chart image. Each extension database uses its official image and its own initialization SQL: `migration/20261031000000/postgres/init.timescaledb.sql` or `init.vector.sql`. The history scenario creates disposable databases in these independent services and drops them on exit. SQLite enables built-in JSON and foreign keys, without loading dynamic extensions.

When the official MinIO registry is unavailable, the deployer downloads the official binary pinned in `E2EImagesDefinitions.minio_binary`, or uses `MARKETPULSE_MINIO_BINARY` when explicitly supplied. Deployment verifies its checksum, builds a bounded non-root carrier and records provenance. This runs real MinIO in a container; it is not an official registry image. Existing data ownership must match the runtime UID/GID.

The realtime chain uses **Paper** and the isolated UUID wallet/account in `deploy/sigbot/config/config.yaml`. Existing unrelated wallets and historical financial facts remain intact. Replay creates new Backtest wallets. Deployment `scope.env` never selects trading behavior. Opening capital enters through external FundingFact and the actual Wallet; the harness does not seed balances.

Local acceptance uses the existing default Colima VM for both Docker and Kubernetes (`colima` context). Do not create or start a separate E2E VM. Run the backends sequentially and monitor the shared host and node resources.

## Verification boundaries

| CLI scenario                | Verification                                                                                                                              |
| --------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------- |
| `infrastructure`            | Formal deployment rendering, images/SPI structure, protocol schemas and database invariants                                               |
| `workflow-configuration`    | Authenticated configuration/Run APIs, authorization, idempotency and Redis client compatibility                                           |
| `workflow-start`            | Nine real component kinds and private health; Kubernetes Controller lifecycle, tenant isolation and real CNI                              |
| `market-data`               | External boundaries, market/news ingestion, historical revisions and independent TimescaleDB/pgvector queries                             |
| `decision`                  | Market → evaluation → embedded Python decision → settlement pipeline and atomic Effects                                                   |
| `execution-settlement`      | Decisions for out-of-order/duplicate news, real matching, unknown-result reconciliation and ledger settlement                             |
| `delivery-audit`            | In-app notifications, Kafka delivery, Strategy/Rust logs and immutable S3 audit                                                           |
| `recovery-replay`           | Redis Cluster cold restart/address changes, MQTT redelivery, component recovery, two-account compensation and two isolated frozen replays |
| `web`                       | Same-origin login and real Sigbot data, connections, events, notifications, settings and IAM; no API interception                         |
| `otel-metrics`              | Prometheus run-scoped business counts and execution volume                                                                                |
| `otel-tracing`              | Actual current-run producer spans in Jaeger                                                                                               |
| `otel-logs`                 | Expected business transitions in real workload logs                                                                                       |
| `redis-recovery` | Optional focused Redis cold recovery (also covered by recovery-replay)                                         |

Realtime prices come from the explicit external market mock; the real product Paper simulator executes orders without sending funds to external venues. Pipeline injects only external news, fsyncs evidence before MQTT ACK and requires new orders, executions and balanced non-funding journals. Replay freezes actual finite history and recorded AI outputs with fixed ordering, clock and fees, then compares two isolated runs and restarts the owner. Asynchronous realtime latency is not assumed equivalent to historical replay timing. Queries execute bounded PostgreSQL/Timescale plans; Redis hot caching, distributed incremental shards and automatic arbitrary-Python parallelism are not claimed.

Old unsent Outbox facts are replayed rather than deleted or relabeled with fresh timestamps. Large backlog can exceed a short timeout; retain failed evidence and verify fresh input after catch-up. Hard risk must continue rejecting stale evidence.

Build reuse checks all transitive sources and compiler `.d` inputs and records executable SHA-256. Ignored integration tests must actually execute to count as passed. Local E2E image loading requires a single-node cluster. Kubernetes inherits `KUBECONFIG` or the default kubeconfig and current context; native K3s may explicitly set `KUBECONFIG=/etc/rancher/k3s/k3s.yaml`. Colima (including named profiles) and OrbStack reuse their Docker context; containerd imports stream into the selected VM/host `k8s.io` store. Remote nodes and mismatched worker architectures are rejected. All hosts use the project image built by the linked official Dockerfile. Strategy Python executes in the service through PyO3 and RestrictedPython capabilities; it does not need a separate Python process, Landlock or seccomp. Reports record its image identity, selected platform, official Dockerfile path and binary hashes. Every middleware, worker and mock image uses `linux/amd64`, including on macOS and Windows with instruction translation. The catalog selects `solana:3.1.14-arm64` / `anza_solana:3.1.14-arm64` on macOS only. Controller acceptance imports that same official image; it does not build a second worker Rust image.

Timestamped UTC reports retain failures. The environment remains available by default. `--stop-runtime` checks workload image/owner and Kubernetes UID; `--cleanup-workers` checks the worker namespace owner; `--cleanup` removes this case's deployment and volumes after evidence is archived. Redis/extension fixtures clean their own resources. Named images and unrelated workloads are retained. See the central [acceptance matrix](../../docs/development/handover.md#acceptance) for current results.

## Layout and service coverage

- `util/{process,images,postgres,sqlite,kubernetes,docker,report,constant}.py`: the allowed generic helper classes. The Kubernetes/Docker adapters detect native runtimes, OrbStack and named Colima profiles.
- Product PostgreSQL, TimescaleDB, pgvector, Redis, EMQX, MinIO, Jaeger, Prometheus and Grafana are defined only in the formal Helm chart and Compose file. `deploy/sigbot/` reuses those definitions with case identities, ports and resource overrides. Kafka remains an external-system fixture. `mock-openai-api/`, `mock-twitter-api/`, `mock-truthsocial-api/` and `mock-market-api/` each own their `source/`, Dockerfile, Compose and Helm. Image selection stays in `util/images.py`.
- `verifier/{infra,workflow_configuration,market_data,decision,execution_settlement,delivery_audit,recovery_replay,otel,web}/`: infrastructure health, vertical workflow/compatibility checks, observability and actual browser checks.

The runtime launches the official SIGBOT_IMAGE for all nine component kinds, waits for private business health, then verifies the real market/evaluation/trading/accounting path, in-app notifications, Kafka delivery and Logger MQTT/WAL/S3 indexing. External model, social and market/policy inputs are explicit fixtures; the Logger service receives a replay of the actual captured Strategy log. The unified Web journey verify the integrated Sigbot/Authguard Gateway journey. Trading uses product Paper execution. Unit/library behavior belongs to the workspace test stage; required real middleware contracts are grouped under the service or infrastructure that uses them.

Strategy callbacks use the host-owned SDK and import allowlist; new external data sources belong in Datafeed. Native runs install the runner requirements; the E2E harness supplies its virtualenv package paths to PyO3 integration tests.

## External gates

The internal API check in `workflow-configuration` creates configuration and starts a Run over real HTTP, then checks real gRPC/PostgreSQL event idempotency, authorization and Outbox commit/rollback. Its broker callback explicitly simulates PUBACK; it does not prove EMQX, Timescale/pgvector or Controller-driven full deployment. Datafeed ingestion now defaults to internal API access. The runtime fixture starts an official-image API container with isolated Authguard test credentials; remaining direct database paths still require migration.

X uses the official `https://api.x.com/2/openapi.json` snapshot with version/time/checksum provenance. Posts are explicitly synthetic and schema-validated. No publicly verifiable official commercial TruthSocial OpenAPI was obtained: the fixture is a clearly labeled Mastodon-compatible subset. The fixed LLM response does not establish model quality. Real login, theme and IAM pages are exercised by `web`; funded live or cross-venue execution and actual SMTP/Telegram/Sheets are outside this case.

## Scenario lifecycle and observability

The case now lives directly under `use-cases/marketpulse-autonomy-quantification/`; the previous `e2e/` wrapper is removed. `verifier/context.py` owns `VerificationContext` and `BaseVerifier`. Every `E2ESNNDescriptionVerifier` executes `deploy(context)`, `init(context)`, then `verify(context)`. The approved vertical scenario CLI names replace the former component-level commands. Contract assertions are consolidated into their owning business scenario; SQL/cache checks stay with the scenario that produces those facts.

`otel-metrics`, `otel-tracing` and `otel-logs` run after `workflow-start,market-data,decision,execution-settlement,delivery-audit` in the same round. The default matrix verifies this pipeline snapshot before long recovery/replay fixtures. Both case collectors use Jaeger's ephemeral Badger store, a 1 GiB container limit and a 384 MiB Go memory budget to avoid copying a live in-memory trace during large queries. Trace verification reads raw exported spans within the configured scenario timeout. Prometheus checks exact committed-order counts and execution volume at the snapshot; Jaeger must contain every claimed producer span; logs must match expected messages from owned official-image workloads. All real processes use `OTEL_TRACES_SAMPLER=always_on`. Missing instrumentation fails verification. Both backends include the whole business chain and OTEL; Kubernetes additionally verifies Controller and CNI. A matrix definition alone does not prove a complete live run passed.

`IMAGE_SOURCE` overrides `IN_GFW`/`IN_CN_GFW`; otherwise the registry probe treats HTTP 200/401 as global availability. Missing build inputs go through `~/mirror-pull.sh`. The mirror helper supports immutable digest sources and verifies source/mirror image configuration digests and local manifest identity before binding platform-specific aliases. Compose files resolve paths relative to the first component file, so use `runner.py` to assemble the deployment plan.

`util/report.py` writes per-round Markdown and JSON, redacts credentials, and archives older completed reports after ten retained runs. Reports that still own live processes are preserved. Cleanup retains the existing ownership guards.

The platform API/Controller use the root production Compose services or the linked production Helm chart. Workflow acceptance uses one official-image container per component: Docker shares the API container's network namespace; Kubernetes places the fixture API in a platform Pod and the tenant components in a separate shared-network Pod, using Service DNS between them. Each run owns its data, credentials and workload identities. Recovery kills the selected real component and retains its WAL/data. This tests component crash recovery; it does not claim worker sharding or independent-Pod recovery. No local host sigbot executable or custom worker Rust image substitutes for the official image.

Before `--reuse-build`, prepare both official images with `make build-image` and boundary images with `make case-images`, plus the selected integration binaries with `make build-rust CARGO_ARGS=--all-targets`. A metadata-only run (`--scenario infrastructure --render-only`) neither deploys middleware nor needs its credentials. Kubernetes uses separate loopback forwarding ports (Docker port + 10000), and its own middleware/Secret namespace; it does not borrow Docker middleware. Kafka exposes separate internal and host-verifier listeners. Full live results must be read from the corresponding new reports, not inferred from historical runs.

On ARM engines running the amd64 EMQX image, the case sets Erlang `+JMsingle true` (OTP issue #10355) and a bounded 1 GiB broker memory limit. To run EMQX or Kafka natively on ARM, set `EMQX_PLATFORM` or `KAFKA_PLATFORM` to `linux/arm64` and point the corresponding `EMQX_IMAGE` or `KAFKA_IMAGE` to the verified official arm64 image. A normal deployment recreates only resources owned by this case. With `--reuse-environment`, the case verifies ownership before connecting to the database. Build/image transfers use `--build-timeout` independently from scenario `--timeout`.

See the [dated acceptance evidence](../../docs/development/handover.md#acceptance) for complete matrix results, image identity and browser screenshots. Focused runs and historical results apply only to their recorded source and scenario scope.

Platform and Authguard middleware services use `e2e-sigbot-system`; tenant workloads use `e2e-sigbot-t<complete tenant_id>`. Prefix plus tenant identity determines placement. Monitoring, Secrets and cleanup verify ownership. The formal chart installs IAM services, not an empty reserved namespace; see [deployment instructions](../../docs/runbooks/deployment.md#kubernetes). Retained workloads under old names require ownership-based cleanup using their old reports; changing configuration does not migrate existing Pods.

`recovery-replay` also checks Redis Cluster IDs and data after a complete stop and address changes. Run the same check separately with `--scenario redis-recovery`. The platform uses the upstream CloudPirates chart; Controller uses the official Redis image and the shared recovery program. Docker offers the formal six-node `redis-cluster` profile as an alternative to the default single-node `redis` profile.

TimescaleDB acceptance uses the Kubernetes API TLS tunnel. The case permits password-authenticated PostgreSQL loopback connections to accommodate cri-dockerd/socat TLS-close behavior; external sources still require database TLS, and the formal chart retains its upstream TLS policy.


## Authguard federation release

The profile dropdown composes the released LanguageMenuItem, ThemeMenuItem, AccessManagementMenuItem, ApiTokenMenuItem and SignOutMenuItem. Sigbot owns the dropdown, Paper/Live confirmation, navigation and session cleanup. Menu/page imports remain lazy until first activation; controlled callbacks synchronize preferences. A small menu-only shadow stylesheet retains the requested Chinese/English subset and icon themes without copying upstream controls.

The chart and official AuthN/AuthZ/Web images are pinned to 4.0.2. The remote entry is
/auth/assets/authguard-remoteEntry.js; management calls use /auth/management/api/*,
leaving /api/* owned by Sigbot. Host React and React DOM use the remote-compatible
19.3.0 singleton, with @module-federation/vite 1.25.0 and loaded-first sharing.
No iframe, postMessage bridge, adjacent checkout, or custom Authguard Web image is required.
The profile menu is 240px wide, uses identical 中文 | EN labels in either locale,
and exposes icon-only Light/Dark controls with accessible names.
Federation checks remain inside runner.py --scenario web and its timestamped report.

The business Chart vendors AuthGuard under `authguard.server`. The Kubernetes case gives the server and business workloads separate `sigbot-authguard` and `sigbot` releases. The business release enables `authguard.integration.enabled` against the case-owned IAM release. Local users activate an administrator invitation with mandatory TOTP, then use Authorization Code + S256 PKCE; public registration, SMTP and Turnstile remain disabled in the independent fixture. The explicit mock identity directory supplies a distinct WORKLOAD candidate per workflow; real Authguard materializes its UUID v7 identity, applies grants and issues workload tokens through `private_key_jwt` using the pinned Python SDK AuthguardAuthnClient.from_env().for_workload_identity() factory. Its generated private key stays in the owner-only case runtime and is mounted only into Datafeed workloads. The official Rust SDK refreshes tokens and routes internal HTTPS/WSS requests through the same protected Gateway; the existing platform API owns ingestion and relay. Browser and workload tokens both come from `/auth/oidc/token`; no legacy password grant is used.
