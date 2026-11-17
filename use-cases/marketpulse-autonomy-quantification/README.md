# Marketpulse autonomy quantification E2E

This case keeps component deployments, vertical scenarios and run evidence together. Twitter, TruthSocial and OpenAI are explicit external boundaries. Datafeed, Evaluator, Strategy, Order, Wallet and Backtest run production Rust components and embedded PyO3 callbacks. `runner.py` is the only case execution entry point; the root Makefile discovers every case.

## Run

From the repository root:

```bash
make build test
make e2e-docker E2E_ARGS='--rounds 2' E2E_TIMEOUT=300
make e2e-k8s E2E_ARGS='--reuse-build' E2E_TIMEOUT=360
# Only reuse an already owned and initialized environment:
make e2e E2E_ARGS='--reuse-environment --reuse-build --rounds 2'
```

`make e2e` runs Docker then Kubernetes. `deploy/sigbot/config/matrix.json` selects 12 vertical scenario groups for each deployment backend, preserving the original assertions inside their business scenarios. Direct `runner.py` supports repeated/comma-separated `--scenario`, rounds, deployer, timeout, deploy, build reuse and cleanup. For a focused run:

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

The root registry probe/`IN_CN_GFW` selects `IMAGE_SOURCE=aliyun|global`; Aliyun mode rejects foreign registry overrides. Image availability is still required. Loopback ports are PostgreSQL 15449, EMQX 18883, MinIO 19000, Kafka 19092, Web 15173 and external mocks 18481–18483. Containers have bounded resources.

The formal Chart and Compose deploy ordinary PostgreSQL, TimescaleDB and pgvector separately, with independent endpoints, credentials and volumes. Business storage uses the stock Bitnami PostgreSQL chart image. Each extension database uses its official image and its own initialization SQL: `migration/20261031000000/postgres/init.timescaledb.sql` or `init.vector.sql`. The history scenario creates disposable databases in these independent services and drops them on exit. SQLite enables built-in JSON and foreign keys, without loading dynamic extensions.

When the official MinIO registry is unavailable, the deployer downloads the official binary pinned in `E2EImagesDefinitions.minio_binary`, or uses `MARKETPULSE_MINIO_BINARY` when explicitly supplied. Deployment verifies its checksum, builds a bounded non-root carrier and records provenance. This runs real MinIO in a container; it is not an official registry image. Existing data ownership must match the runtime UID/GID.

The realtime chain uses **Paper** and the isolated UUID wallet/account in `deploy/sigbot/config/config.yaml`. Existing unrelated wallets and historical financial facts remain intact. Replay creates new Backtest wallets. Deployment `scope.env` never selects trading behavior. Opening capital enters through external FundingFact and the actual Wallet; the harness does not seed balances.

Local acceptance uses the existing default Colima VM for both Docker and Kubernetes (`colima` context). Do not create or start a separate E2E VM. Run the backends sequentially and monitor the shared host and node resources.

## Verification boundaries

| CLI scenario | Verification |
| --- | --- |
| `infrastructure` | Formal deployment rendering, images/SPI structure, protocol schemas and database invariants |
| `workflow-configuration` | Authenticated configuration/Run APIs, authorization, idempotency and Redis client compatibility |
| `workflow-start` | Nine real component kinds and private health; Kubernetes Controller lifecycle, tenant isolation and real CNI |
| `market-data` | External boundaries, market/news ingestion, historical revisions and independent TimescaleDB/pgvector queries |
| `decision` | Market → evaluation → embedded Python decision → settlement pipeline and atomic Effects |
| `execution-settlement` | Decisions for out-of-order/duplicate news, real matching, unknown-result reconciliation and ledger settlement |
| `delivery-audit` | In-app notifications, Kafka delivery, Strategy/Rust logs and immutable S3 audit |
| `recovery-replay` | Redis Cluster cold restart/address changes, MQTT redelivery, component recovery, two-account compensation and two isolated frozen replays |
| `web` | Real Chromium navigation, workflow editing and screenshots without API interception |
| `otel-metrics` | Prometheus run-scoped business counts and execution volume |
| `otel-tracing` | Actual current-run producer spans in Jaeger |
| `otel-logs` | Expected business transitions in real workload logs |
| `redis-recovery / web-full` | Optional gates: Redis cold recovery / real Authguard login (requires valid browser identity) |

Realtime prices come from public Binance responses; the product simulator receives Paper orders without sending funds to external venues. Pipeline injects only external news, fsyncs evidence before MQTT ACK and requires new orders, executions and balanced non-funding journals. Replay freezes actual finite history and recorded AI outputs with fixed ordering, clock and fees, then compares two isolated runs and restarts the owner. Asynchronous realtime latency is not assumed equivalent to historical replay timing. Queries execute bounded PostgreSQL/Timescale plans; Redis hot caching, distributed incremental shards and automatic arbitrary-Python parallelism are not claimed.

Old unsent Outbox facts are replayed rather than deleted or relabeled with fresh timestamps. Large backlog can exceed a short timeout; retain failed evidence and verify fresh input after catch-up. Hard risk must continue rejecting stale evidence.

Build reuse checks all transitive sources and compiler `.d` inputs and records executable SHA-256. Ignored integration tests must actually execute to count as passed. Local E2E image loading requires a single-node cluster. Kubernetes inherits `KUBECONFIG` or the default kubeconfig and current context; native K3s may explicitly set `KUBECONFIG=/etc/rancher/k3s/k3s.yaml`. Colima (including named profiles) and OrbStack reuse their Docker context; containerd imports stream into the selected VM/host `k8s.io` store. Remote nodes and mismatched worker architectures are rejected. All hosts use the project image built by the linked official Dockerfile. Strategy Python executes in the service through PyO3 and RestrictedPython capabilities; it does not need a separate Python process, Landlock or seccomp. Reports record its image identity, selected platform, official Dockerfile path and binary hashes. Every middleware, worker and mock image uses `linux/amd64`, including on macOS and Windows with instruction translation. The catalog selects `solana:3.1.14-arm64` / `anza_solana:3.1.14-arm64` on macOS only. Controller acceptance imports that same official image; it does not build a second worker Rust image.

Timestamped UTC reports retain failures. The environment remains available by default. `--stop-runtime` checks workload image/owner and Kubernetes UID; `--cleanup-workers` checks the worker namespace owner; `--cleanup` removes this case's deployment and volumes after evidence is archived. Redis/extension fixtures clean their own resources. Named images and unrelated workloads are retained. See the central [acceptance matrix](../../docs/development/handover.md#acceptance) for current results.

## Layout and service coverage

- `util/{process,images,postgres,sqlite,kubernetes,docker,report,constant}.py`: the allowed generic helper classes. The Kubernetes/Docker adapters detect native runtimes, OrbStack and named Colima profiles.
- Product PostgreSQL, TimescaleDB, pgvector, Redis, EMQX, MinIO, Jaeger, Prometheus and Grafana are defined only in the formal Helm chart and Compose file. `deploy/sigbot/` reuses those definitions with case identities, ports and resource overrides. Kafka remains an external-system fixture. `mock-openai-api/`, `mock-twitter-api/` and `mock-truthsocial-api/` each use independent `source/`, Dockerfile, Compose and Helm. Image selection stays in `util/images.py`.
- `verifier/{infra,workflow_configuration,market_data,decision,execution_settlement,delivery_audit,recovery_replay,otel,web}/`: infrastructure health, vertical workflow/compatibility checks, observability and actual browser checks.

The runtime launches the official SIGBOT_IMAGE for all nine component kinds, waits for private business health, then verifies the real market/evaluation/trading/accounting path, in-app notifications, Kafka delivery and Logger MQTT/WAL/S3 indexing. External model and social inputs are explicit fixtures; the Logger service receives a replay of the actual captured Strategy log; this is not live-money or Hosted Login acceptance. Unit/library behavior belongs to the workspace test stage; required real middleware contracts are grouped under the service or infrastructure that uses them.

Strategy callbacks use the host-owned SDK and import allowlist; new external data sources belong in Datafeed. Native runs install the runner requirements; the E2E harness supplies its virtualenv package paths to PyO3 integration tests.

## External gates

The internal API check in `workflow-configuration` creates configuration and starts a Run over real HTTP, then checks real gRPC/PostgreSQL event idempotency, authorization and Outbox commit/rollback. Its broker callback explicitly simulates PUBACK; it does not prove EMQX, Timescale/pgvector or Controller-driven full deployment. Datafeed ingestion now defaults to internal API access. The runtime fixture starts an official-image API container with isolated Authguard test credentials; remaining direct database paths still require migration.

X uses the official `https://api.x.com/2/openapi.json` snapshot with version/time/checksum provenance. Posts are explicitly synthetic and schema-validated. No publicly verifiable official commercial TruthSocial OpenAPI was obtained: the fixture is a clearly labeled Mastodon-compatible subset. The fixed LLM response does not establish model quality. Hosted Login/full authenticated UI, funded live or cross-venue execution and actual SMTP/Telegram/Sheets remain independent gates.

## Scenario lifecycle and observability

The case now lives directly under `use-cases/marketpulse-autonomy-quantification/`; the previous `e2e/` wrapper is removed. `verifier/context.py` owns `VerificationContext` and `BaseVerifier`. Every `E2ESNNDescriptionVerifier` executes `deploy(context)`, `init(context)`, then `verify(context)`. The approved vertical scenario CLI names replace the former component-level commands. Contract assertions are consolidated into their owning business scenario; SQL/cache checks stay with the scenario that produces those facts.

`otel-metrics`, `otel-tracing` and `otel-logs` run after `workflow-start,market-data,decision,execution-settlement,delivery-audit,recovery-replay` in the same round. Prometheus queries check exact committed-order counts and execution volume at the pipeline snapshot, scoped to this E2E run; Jaeger must contain the current run's producer span IDs; log checks require expected messages from owned official-image workloads. All real process launches set `OTEL_TRACES_SAMPLER=always_on`. Missing instrumentation fails verification. Full business/OTEL acceptance requires an actual complete run. The Kubernetes matrix now includes the same business chain and OTEL checks as Docker, together with worker/controller acceptance. Defining that matrix does not count as a successful full run.

`IMAGE_SOURCE` overrides `IN_GFW`/`IN_CN_GFW`; otherwise the registry probe treats HTTP 200/401 as global availability. Missing build inputs go through `~/mirror-pull.sh`. The mirror helper supports immutable digest sources and verifies source/mirror image configuration digests and local manifest identity before binding platform-specific aliases. Compose files resolve paths relative to the first component file, so use `runner.py` to assemble the deployment plan.

`util/report.py` writes per-round Markdown and JSON, redacts credentials, and archives older completed reports after ten retained runs. Reports that still own live processes are preserved. Cleanup retains the existing ownership guards.

The platform API/Controller use the root production Compose services or the linked production Helm chart. Workflow acceptance uses one official-image container per component: Docker shares the API container's network namespace; Kubernetes places the fixture API in a platform Pod and the tenant components in a separate shared-network Pod, using Service DNS between them. Each run owns its data, credentials and workload identities. Recovery kills the selected real component and retains its WAL/data. This tests component crash recovery; it does not claim worker sharding or independent-Pod recovery. No local host sigbot executable or custom worker Rust image substitutes for the official image.

Before `--reuse-build`, prepare both official images with `make build-image` and boundary images with `make case-images`, plus the selected integration binaries with `make build-rust CARGO_ARGS=--all-targets`. A metadata-only run (`--scenario infrastructure --render-only`) neither deploys middleware nor needs its credentials. Kubernetes uses separate loopback forwarding ports (Docker port + 10000), and its own middleware/Secret namespace; it does not borrow Docker middleware. Kafka exposes separate internal and host-verifier listeners. Full live results must be read from the corresponding new reports, not inferred from historical runs.

On ARM engines running the mandated amd64 broker image, the case sets Erlang `+JMsingle true` (OTP issue #10355) and a bounded 1 GiB broker memory limit. Native amd64 engines retain the normal JIT mapping. A normal deployment recreates only resources owned by this case; `--reuse-environment` verifies ownership before connecting to the case database. Build/image transfers use `--build-timeout` independently from scenario `--timeout`.

The embedded-PyO3 review passed the focused `runtime,pipeline,recovery,replay,groups,otel-metrics,otel-tracing,otel-logs` chain on both Docker and Kubernetes using the same immutable official-image digest. See the [current evidence](../../docs/development/handover.md). This does not replace a full default-matrix or authenticated/live-money acceptance run.

Platform services use `e2e-sigbot-system`; IAM reserves `e2e-sigbot-authguard-system`; tenant workloads use `e2e-sigbot-t<complete tenant_id>`. Prefix plus tenant identity determines placement for controller and business acceptance. Monitoring, Secrets and cleanup follow namespace ownership. See [deployment instructions](../../docs/runbooks/deployment.md#kubernetes) for the separate IAM release. The case signed-identity fixture does not establish a real Authguard Hosted Login deployment or acceptance. Retained workloads under old names require ownership-based cleanup using their old reports; changing configuration does not migrate existing Pods.

`recovery-replay` also checks Redis Cluster IDs and data after a complete stop and address changes. Run the same check separately with `--scenario redis-recovery`. The platform uses the upstream CloudPirates chart; Controller uses the official Redis image and the shared recovery program. Docker offers the formal six-node `redis-cluster` profile as an alternative to the default single-node `redis` profile.

TimescaleDB acceptance uses the Kubernetes API TLS tunnel. The case permits password-authenticated PostgreSQL loopback connections to accommodate cri-dockerd/socat TLS-close behavior; external sources still require database TLS, and the formal chart retains its upstream TLS policy.
