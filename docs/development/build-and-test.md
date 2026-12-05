# Build and test

The root Makefile is the full-workspace entry point; direct `cargo build` is supported. Linux amd64 is the primary runtime target; macOS Apple Silicon (including M3) supports local development and builds. Rust is pinned by `rust-toolchain.toml` (currently 1.99.1). Node 22, Python 3.12, Helm 3 and Docker Compose v2 are required. Native Rust dependencies include C/C++, CMake, pkg-config, OpenSSL/libcurl headers and Python development headers. Install `src/component/strategy/runner/requirements.txt` in that Python environment; Strategy embeds PyO3 in `sigbot` and needs no extra worker executable.

| Command            | Scope                                                                                 |
| ------------------ | ------------------------------------------------------------------------------------- |
| `make build`       | Every Rust workspace module and the Web application                                   |
| `make build-web`   | Install locked Web dependencies and build                                             |
| `make build-image` | Runtime/worker image and Web image                                                    |
| `make fmt`         | Rust and Web formatting checks                                                        |
| `make lint`        | Workspace Clippy correctness gate, TypeScript and Helm; advisory lints remain visible |
| `make lint-helm`   | Dependency check, lint, global and Aliyun image-profile rendering                     |
| `make test`        | Rust/CI helper tests and Playwright checks (a running Gateway is required)                        |
| `make e2e`         | The Marketpulse case, Docker followed by Kubernetes                                   |
| `make e2e-docker`  | The Marketpulse Docker scenario matrix                                                |
| `make e2e-k8s`     | The Marketpulse Kubernetes scenario matrix                                            |

```bash
make build CARGO_PROFILE=release BUILD_JOBS=2
make build-rust CARGO_ARGS='--target x86_64-unknown-linux-gnu'
cd web && npx playwright install chromium
cd .. && make test-rust test-python
make e2e IN_CN_GFW=false E2E_TIMEOUT=300
```

Make checks `target/` before every Rust build/test/lint task and runs `cargo clean` if it exceeds 20 GiB. Jobs default to two. For a constrained container data disk, `make build-image CARGO_CLEAN_AFTER_BUILD=true` removes its compilation cache after staging the runtime binary, before exporting the image. When the network requires it, set `HTTPS_PROXY=http://127.0.0.1:8800`. Docker builds inherit the proxy and use host networking so the loopback proxy remains reachable. Cross-compilation also requires the target's native libraries and toolchain.

Native TLS, Kafka and allocator dependencies use the host's standard C/C++ toolchain: Linux tools on Linux/WSL, and Xcode or Command Line Tools on macOS. The repository does not override CC/CXX, SDKROOT or the macOS linker and ships no Apple compiler adapters. `Cargo.lock` includes `aws-lc-rs 1.18.2` / `aws-lc-sys 0.46.0`, incorporating the [upstream build fix](https://github.com/aws/aws-lc-rs/pull/1173) that restricts the GCC-specific memcmp probe to affected GCC compilers. The previous lockfile's `aws-lc-sys 0.34.0` also ran that link probe on Clang, exposing a local Xcode/CLT SDK mismatch.

Keep machine-specific SDK/compiler corrections in the developer's local environment. Upgrading TLS does not repair a mismatched Xcode/CLT installation: other native configure steps, including jemalloc's executable check, can expose the same problem. Repair the local toolchain selection or run `SDKROOT="$(xcrun --sdk macosx --show-sdk-path)" cargo build` locally. Linux production releases use Linux toolchains and do not require an Apple SDK. After changing Rust or the native compiler/SDK, clean stale native/CMake artifacts before rebuilding. The Cargo default parallelism is two and can be overridden with `-j`/`CARGO_BUILD_JOBS`.

Image/E2E/release tasks probe Docker's registry directly: HTTP 200/401 selects the global catalog; other results select Aliyun. Override with `IN_CN_GFW=true|false` or `IMAGE_SOURCE=aliyun|global`. [images.py](../../use-cases/marketpulse-autonomy-quantification/util/images.py) is the single catalog for base, application, middleware, mock and carrier images. The Aliyun profile rejects foreign image overrides. Mirror selection does not prove that a particular mirror tag has been published; bootstrap should fail on an unavailable image rather than fall back silently.

The only E2E entry point is `use-cases/marketpulse-autonomy-quantification/runner.py`. It owns its case-local virtualenv, deployment, scenarios, timestamped reports and cleanup. `E2E_PYTHON=/path/to/python` selects an existing interpreter. `E2E_ARGS='--rounds 2 --reuse-build'` passes options to this runner; use `--reuse-environment` only for an already owned and initialized fixture. Docker and Kubernetes run sequentially because they share bounded host resources. Local acceptance uses the existing default Colima VM and context `colima` for both backends; do not create or start a separate E2E VM. Kubernetes uses the selected context/KUBECONFIG; `/etc/rancher/k3s/k3s.yaml` is an optional native K3s setting. Check node readiness and disk pressure before deploying; do not remove scheduler protection to force acceptance. Each backend has 12 default scenario groups, with the former two Web groups merged into one browser journey, including Redis Cluster cold recovery and the real Authguard login/IAM UI gate. Strategy uses embedded PyO3 with a host-owned language capability policy. See [the handoff](handover.md#acceptance) for dated execution evidence, retained resources and remaining acceptance boundaries; matrix definitions alone do not prove a live run passed.

Real external-service/PG tests are explicitly ignored by plain `cargo test`; the case runner executes selected targets with actual middleware and records that they ran. Migration invariants are part of the Marketpulse `database`/`schemas` scenarios; there is no separate `migration/tests` project. See [case instructions](../../use-cases/marketpulse-autonomy-quantification/README_CN.md).

PR CI checks out the exact head SHA on every opened, synchronized or reopened PR. A new commit cancels the previous run for that PR. The verification job builds/tests every module and sequentially runs the complete Marketpulse Docker and Kubernetes matrices against the same amd64 images, using `dirty-pr<PR>-<sha8>` tags. A native arm64 job builds the second platform. CI publishes both multi-architecture dirty image indexes and a Helm archive to `ghcr.io/sigbot-labs/sigbot-core`, `ghcr.io/sigbot-labs/sigbot-core-web` and `ghcr.io/sigbot-labs/sigbot-core-charts`. Dirty chart versions use `<base>-dirty.pr<PR>.g<sha8>`; their `appVersion` and product image tags match the dirty image tag. CI never writes official version or `latest` tags. Its disposable K3s cluster disables bundled Traefik and Gateway API installation so the pinned Authguard/Envoy charts own those resources. `SIGBOT_CI_RUNNER` can select a larger Ubuntu 24.04-compatible verification runner; its Python 3.12 supplies the shared PyO3/carrier ABI. Reports, logs, real UI screenshots and the dirty Helm archive are uploaded after success or failure, excluding private runtime configuration and database files.

A PR merged into the default branch enters the serialized release queue (`queue: max` keeps pending releases). Release requires the latest CI run for that exact PR head to have succeeded and the merge tree to equal the tested head tree. It promotes the tested platform manifests without rebuilding or rerunning tests. Both image packages receive the same SemVer and `latest` tags; the tested Helm archive is repackaged with that SemVer as its version, `appVersion` and both product image tags. The chart's OCI name is `sigbot-core-charts`; `nameOverride: sigbot` preserves Kubernetes resource names. Images are pulled for both platforms, source/release platform digests and version/latest indexes are compared, and the pulled chart is byte-compared before binaries, chart and checksums go to GitHub Release. Repeating a tagged release reuses its official artifacts without moving `latest` backwards.

After publication succeeds, cleanup enumerates all package-version pages and deletes this PR's dirty image indexes and chart versions, including earlier commits and force-pushed heads. Release image indexes carry version/revision annotations so they have different digests from dirty indexes. Cleanup refuses to delete a version sharing any official or other PR tag, and retains untagged platform manifests needed by promoted images. Other open PRs keep their own dirty artifacts until they merge. Cleanup failures fail the release workflow and appear alongside CI/release results in the persistent PR comment; rerun the failed cleanup after correcting permissions.

The repository and all three packages belong to `sigbot-labs`. Workflows use `GITHUB_TOKEN` with `packages: write`; packages must grant this repository administrator access for deletion. Packages created by the workflow inherit that access. See [GitHub's package access requirements](https://docs.github.com/en/packages/learn-github-packages/deleting-and-restoring-a-package). Fork PRs need a trusted workflow run with package write credentials to publish promotion candidates; normal fork PR tokens are read-only. An actual GitHub run is required to verify runner capacity, registry credentials and package/comment permissions.

The Rust 1.99.1 runtime uses Debian `trixie-slim` with `libssl3t64` and its matching Python runtime; both global/Aliyun catalogs select that baseline. CI image builds run `sigbot --version` in each native architecture's runtime, catching missing GLIBC or shared-library requirements. Retagging preserves the tested binary's PR-head commit and dirty build metadata; the formal index records the release version and merge commit. Do not substitute a bookworm runtime for binaries built against the newer toolchain base.

## Starting a module from YAML

The etcd client dependency requires `protoc` (`protobuf-compiler` and `libprotobuf-dev` on Debian/Ubuntu). Business runtime operations use the existing HTTP listener configured by `services.platform.api.internal`; see the [API contract](../architecture/platform/api/api.md). Datafeed ingestion requires a scoped Authguard workload token in the configured Secret and does not fall back to PostgreSQL. Other component persistence paths are still being migrated.

Each process accepts `sigbot <module> --config <path>` (or `-c <path>`). The 12 modules are `api`, `a2a`, `controller`, `datafeed`, `evaluator`, `exporter`, `logger`, `strategy`, `backtest`, `notifier`, `order`, and `wallet`. Their entry types are `SigbotXxxStarter`. The nine tenant starters live under `startup/component/`; the built-in API starters are `startup/api/{http.rs,a2a.rs}`. The optional aggregate command uses root-level `startup/standalone.rs`. HTTP/A2A expose the [ten-domain CRUD contract](../architecture/platform/api/api.md#domain-contracts). MCP is generated independently by [mcpfather](../architecture/platform/api/api.md#mcp) from HTTP OpenAPI; the old server and command are archived. Helm/Compose retain the optional A2A process; Compose uses the `protocols` profile.

```bash
sigbot api -c etc/sigbot.yaml
sigbot a2a -c etc/sigbot.yaml
sigbot controller -c etc/sigbot.yaml
sigbot datafeed -c /etc/sigbot/runtime/sigbot.yaml
```

The loader reads the exact YAML path, rejects missing/invalid files and unknown typed fields, expands `${VARIABLE:default}`, then applies `SIGBOT__...` environment overrides. It does not implicitly load `.env`. Explicit startup paths take precedence over the legacy library fallback `SIGBOT_CFG_PATH`. Secrets remain named references with values supplied through the existing Secret mechanism.

`services.platform` owns operational HTTP/A2A API and Controller settings. `services.component.messager` selects the shared `MQTT` or `LOCAL` transport, while `services.component.exchange` contains only non-secret exchange endpoints. Each of the nine tenant components reads its typed configuration from `services.component.<module>`; `datafeed.providers` can select multiple ingestion providers and otherwise falls back to `datafeed.provider`, while `backtest.provider` selects `KLINE` (default) or `TRADES`. Tenant exchange credentials stay outside this base configuration and continue to be supplied through encrypted tenant records or Secret references. The old base64 configuration, component argument structures, and provider CLI flags have been removed.

The Controller converts each frozen node's persisted input contract into `services.component`, includes the generated content in its specification hash, and launches only `sigbot <module> --config /etc/sigbot/runtime/sigbot.yaml`. Kubernetes mounts an owned ConfigMap; Docker uploads an immutable-per-specification file into an owned configuration volume before starting the process. Both resources are removed with their worker. These files contain Secret references, while Secret values continue to come from the operator-provisioned runtime environment.

The embedded Strategy executor uses RestrictedPython for builtins/import capability controls. Install the runner requirements before native application execution. `make test-rust` prepares the unified case dependencies and supplies that interpreter's site-packages on `PYTHONPATH`, preserving existing entries. The E2E runner supplies the same package paths for Rust integration tests. `make test-python` runs the CI helper tests with the standard library. The use case owns its real E2E verifiers and contains no tests of those verifiers or their fixture helpers. `PYO3_PYTHON` selects the build-time Python ABI. Old `worker_binary` configuration is rejected.

The logging component, crate, module, startup command, and configuration references are named `logger` (formerly `logservice`). Existing immutable `log_chunk` business storage is unchanged. Update persisted Workflow node module names before launching existing workflows with the new version.

## Database migrations

Apply the immutable 20261031000000 baseline and subsequent additive migrations with the schema owner's credentials before starting an application. The 20261125000000 migration adds per-principal in-app read receipts without changing delivery or financial facts:

```bash
sigbot migrate --config etc/sigbot.yaml
```

Helm, Compose and Controller migration jobs use `sigbot migrate --config /app/config/sigbot.yaml` with typed `SIGBOT__STORAGE__...` overrides. PostgreSQL business migration uses the stock Bitnami database and does not install TimescaleDB/vector. Initialize each independent extension database with `sigbot migrate --extension timescaledb` or `sigbot migrate --extension vector`; these load `migration/20261031000000/postgres/init.timescaledb.sql` and `init.vector.sql` respectively using that database owner. SQLite checks built-in JSON and enables foreign keys on every connection, without dynamic extension loading. Deployment and migration E2E orchestration belongs to the use-case `deploy/` and verifier modules. The runner records the combined DDL/DML SHA-256 in `mig_version`; applied-file drift aborts. An existing database initialized from an older baseline requires a separate upgrade/import plan. Application accounts use typed connection options, configured pool/schema/SSL settings and DML privileges; they never create databases or run DDL. Startup checks the migration ledger and Workflow tables.

`cargo test -p sigbot-core --test domain` covers the complete SQLite schema, ten-domain CRUD, unknown fields and tenant isolation. PostgreSQL domain tests require a dedicated empty `SIGBOT_DOMAIN_TEST_POSTGRES_URL` and explicit ignored-test execution. HTTP integration additionally verifies real TCP and signed Authguard identity. Migration idempotency, drift and financial constraints belong to the case runner's `database`/`schemas` scenarios, with wallet SQL in the case's `deploy/sigbot/config/`; do not create a second `migration/tests`, `deploy/tests` or root use-case runner.

## Local development setup

From the repository root, let `rust-toolchain.toml` select the pinned toolchain and install its components:

```bash
rustup show active-toolchain
rustup component add rustfmt clippy llvm-tools
```

The [VS Code rustfmt extension](https://marketplace.visualstudio.com/items?itemName=statiolake.vscode-rustfmt) is optional. Local Ollama embeddings are also optional; start the service and query a model already installed locally:

```bash
export OLLAMA_HOST='127.0.0.1:11434'
ollama serve
```

From another terminal:

```bash
curl -X POST http://localhost:11434/api/embed \
  -H 'Content-Type: application/json' \
  -d '{"model":"bge-m3:latest","input":"Hello, world!"}'
```

The [Ollama API reference](https://github.com/ollama/ollama/blob/main/docs/api.md) owns the external protocol. CPU/memory capture and build/runtime diagnosis are in [Troubleshooting](../runbooks/troubleshooting.md).

## Authguard integration verification

```bash
cargo test -p sigbot-core --test authguard_integration --test scoped_query --test config_loader
cargo test -p sigbot-core --test authenticated_workflow_api -- --ignored
```

The second command requires a dedicated migrated `MARKETPULSE_DATABASE_URL`. Tests cover concurrent identity isolation, signatures/expiry, action/path/tenant mismatch, deny precedence, scoped SQLite/PostgreSQL access and transactional repeated-start behavior over real TCP using the official signing SDK. They do not replace Hosted Login browser or actual worker acceptance.

The default matrix deploys the vendored Authguard chart and runs `web` with a generated test domain, CA, users and scoped grants. It uses actual AuthN/AuthZ/Web and Envoy, including the account menu's IAM Console routes and application theme. It needs neither a sibling Authguard checkout nor a saved browser session. Authguard 2.3.7 supplies its official ESM Module Federation remote at the shared Gateway origin.
The host shares compatible React 19.3.0 singletons, mounts management pages in Shadow DOM,
and preserves its header/workspace state; its build no longer patches or republishes Authguard Web.
The upstream management API prefix is /auth/management/api/*, leaving Sigbot /api/* intact.
All browser evidence is under one `web/` directory. Keep actual results in case reports and the [handover](handover.md#acceptance).

The current use-case deployment links the official Dockerfile/ignore/Helm assets. CI prepares official images once before both `--reuse-build` matrices. Workflow acceptance uses official-image component containers on Docker and Kubernetes, with Kubernetes-owned middleware and separate host port forwards. The new OTEL gate checks committed-order counters and volume at the pipeline snapshot, actual exported message spans and live workload logs; matrix/render/unit checks do not substitute for a fresh complete live report.

Product browser checks now load the published Authguard menu remotes. Run them against a deployed business Gateway after the case runner has prepared Docker, for example `SIGBOT_WEB_URL=https://sigbot.e2e.test:18443 SIGBOT_WEB_TEST_HOST=sigbot.e2e.test SIGBOT_WEB_TEST_INSECURE_TLS=true make test-web` for this case-local CA. CI derives the host and port from case configuration, runs these browsers before Docker cleanup, then starts Kubernetes. `make test` also includes these browsers and requires the same Gateway settings. The default preview remains available for development, with a visible per-item failure state if the remote is unavailable.
