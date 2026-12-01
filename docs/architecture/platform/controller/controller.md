# Controller

[中文](controller_CN.md) · [Architecture overview](../../overview.md)

**Status:** Current contract and implementation boundary. Source ownership is
`src/controller/`. Each Controller process runs one `CentralController` provider; legacy
Deployer, Factory, and Standalone branches do not exist.

## Responsibility

The platform plane is API, Controller, and Web. API owns CRUD for tenant
business bindings, Workflows, workers, and connections. Controller owns the
startup, update, shutdown, and health recovery lifecycle of nine tenant data
plane components.

The data plane is Backtest, Datafeed, Evaluator, Strategy, Logger,
Exporter, Notifier, Order, and Wallet. Each Workflow node is an isolated
component instance that asynchronously pub/subs through tenant/Workflow MQTT
topics. Exchange and Messager are embedded shared libraries, not deployments.

## Reconciliation

```mermaid
flowchart LR
    ControlDB[(Control-plane PostgreSQL)] --> Claim[Controller Handler / Run Claim]
    Claim --> Target[cluster_info]
    Target --> Prepare[Tenant Middleware Prepare]
    Prepare --> Plan[Nine-component WorkerPlan]
    Plan --> Docker[Remote Docker]
    Plan --> Kubernetes[Remote Kubernetes]
    Docker --> Status[Observed Health]
    Kubernetes --> Status
    Status --> Claim
```

Each pass:

1. Locks one active Workflow and its existing `run_id` by
   `env/tenant_id/workflow_id`.
2. Fixes or reuses `wf_run.cluster_id`, preferring a Workflow-specific worker
   and then a shared worker of the same tenant.
3. Idempotently prepares configured Redis, pgvector, TimescaleDB, and EMQX on
   that worker.
4. Builds the nine node plan kinds from the durable Workflow snapshot only
   after middleware is ready.
5. Starts Backtest/Wallet/Order/Strategy/Evaluator/auxiliary consumers/Datafeed
   in subscriber-first order.
6. Docker uses named containers and volumes. Kubernetes uses Deployments,
   Services, NetworkPolicies, and required PVCs. An unchanged specification
   hash does not replace an instance.
7. Writes observed ready/restarted state to the same run. Restarts retain
   `run_id` and increment attempt_no.

`services.component.strategy.policy.network` owns Strategy Pod network rules.
Workflow configuration cannot override them or inherit generic Worker external
egress. Controller applies NetworkPolicy before Deployment and aborts a Pod
creation/update if policy application fails. Modes, runtime exceptions and CNI
requirements are defined by the [Strategy network policy](../../component/strategy/strategy.md#strategy-service-pod-network-policy).

Platform HTTP/A2A API, Controller, Web and the default independent Authguard
middleware services share the static Helm release namespace `sigbot-system`.
An explicitly external IAM deployment may be managed independently. Worker namespaces
MUST equal `services.platform.controller.workers.namespace_prefix` (default
`sigbot-t`) plus the complete `tenant_id`. Controller validates this before
connecting, preparing or deploying, rejecting platform/other-tenant placement.
Tenant IDs are UUIDs and are neither truncated nor mapped to numeric aliases.
E2E adds `e2e-`: `e2e-sigbot-system` and `e2e-sigbot-t<tenant_id>`.
An empty IAM namespace is never counted as a deployed service. Trusted deployment bootstrap pre-provisions namespaces,
tenant runtime Secrets/ConfigMaps, ServiceAccounts and RoleBindings. Controller
receives no cluster-wide or namespace-creation permissions.

## Tenant Middleware

`cluster_info.middleware` allows only `image` and
`resources {cpu_millis,memory_mb,storage_gb}` for four middleware kinds. It
does not accept arbitrary PodSpecs, privileges, hostPath, host networking, or
command overrides. One typed configuration supplies defaults; Web form and
YAML modes call the same API and receive the same server validation.

Redis is a six-node cluster (three masters and three replicas). pgvector,
TimescaleDB, and EMQX currently use one stateful instance each. Every resource
has a stable `worker-target` ownership label. Disabling a middleware stops its
workload but retains PVCs/volumes for recovery. Stopping one Workflow never
deletes worker/tenant middleware.

Endpoints are injected only after worker selection. EMQX updates the node's
Messager argument; other endpoints use the central `SIGBOT__...` configuration
layer. Credential values exist only in a remote Kubernetes runtime Secret or
an owner-only Docker host env-file. `cluster_info` stores Secret key references.

Controller registers each replica through the shared `IDiscovery: IProvider` contract in `src/discovery/`. `RedisDiscovery` uses a real Redis Cluster with server-time leases and ownership checks; `EtcdDiscovery` uses etcd leases and conditional transactions. Heartbeats renew membership, stale registrations expire, and shutdown deregisters only the owning process. `services.platform.controller.discovery` selects the provider, namespace, TTL, credentials and advertised endpoint. This membership mechanism does not replace workflow database locks. Standard Bitnami Redis Cluster and etcd chart archives are vendored under `deploy/helm/sigbot/charts/`. Tenant Redis uses the same chart and pinned image family as Authguard; no custom Redis entrypoint or recovery script is installed.

## Provider SPI

Worker connection records include provider-specific endpoint/authentication
references, tenant or optional Workflow binding, priority, capacity, heartbeat
and `online/draining/offline/error` state. Authentication is tagged by
`auth_type`, runtime settings by `runtime_type`; credentials remain central
Secret keys. Selection uses row locks, capacity accounting and `SKIP LOCKED`.
The Controller service principal supplies explicit scope and never borrows
an API request's user context.

Docker workers require a pre-created labelled isolated network, tenant-prefixed
owner-only env-file in the controlled host directory, and persistent log volume.
Kubernetes workers require an existing namespace, runtime Secret/ConfigMap,
ServiceAccount, egress policy and log PVC. Controller creates neither remote
Secrets nor namespaces. Middleware validation rejects empty/unreviewed images,
`latest` tags and out-of-range resources. Its single defaults catalog is shared
by Helm, API and Web; registry selection overrides values without a second tree.

Each frozen node input is converted to typed `services.component` YAML and
included in the specification hash. The process receives only
`sigbot <module> --config /etc/sigbot/runtime/sigbot.yaml`. Kubernetes mounts an
owned ConfigMap; Docker uploads an immutable-per-specification file to an owned
configuration volume. Worker removal cleans these owned configuration resources;
operator-provisioned Secrets and retained middleware data keep their own lifecycle.

The latest four-middleware reconciler has compile/manifest/WorkerPlan evidence;
the older real Datafeed/Strategy Pod lifecycle does not prove its full real-cluster
create/update/recover/stop cycle. See [development evidence](../../../development/handover.md#acceptance).

| Layer            | Contract / implementation           | Responsibility                                   |
| ---------------- | ----------------------------------- | ------------------------------------------------ |
| Service root     | `IController` / `CentralController` | Scheduler and process lifecycle                  |
| Router           | `WorkerRouter`                      | Select adapter from `cluster_info.provider`      |
| Runtime provider | `WorkerProvider`                    | Idempotent `prepare/apply/remove`                |
| Adapter          | `E2EDockerDeployer`                  | Remote containers, volumes, and health           |
| Adapter          | `KubernetesController`              | Remote workloads, services, policies, and health |

## Invariants

- Authguard solely owns users, identities, memberships, roles, and permissions.
  Controller has no global user context.
- PostgreSQL row locking and a fixed `cluster_id` prevent duplicate owners;
  retries never silently move a run.
- Controller mutates only resources whose managed-by, worker-target, and
  domain ownership labels all match.
- Secrets never enter database payloads, plans, status, labels, or logs.
- One Strategy decision instance has one owner. Ordinary Python is not
  automatically parallelized by scaling.
- Stop, repeated reconciliation, process restart, and out-of-order status
  updates are idempotent.

## Source Map

- Provider and scheduler: `src/controller/src/{controller.rs,worker/}`
- Docker/Kubernetes adapters: `src/controller/src/{docker,kubernetes}/`
- Worker handler/repository: `src/core/src/modules/controller/`
- Cluster CRUD API: `src/api/http/src/cluster/cluster.rs`
- Platform Helm: `deploy/helm/sigbot/templates/{api,controller,platform,web}/`
