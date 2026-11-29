# Strategy Runner

[中文](strategy_CN.md) · [Architecture overview](../../overview.md)

**Status:** Implemented deterministic Python Effects runtime with transactional
state and embedded Python capability controls; distributed incremental/model sharding remains open.

`SigbotStrategyRunner` is the deterministic decision boundary of one strategy
pipeline. It joins normalized market data, the latest valid AI evaluation, and
the current portfolio snapshot, runs versioned Python strategy code, and
returns typed `Effects { intents, requests, timers }`; validated `TradeIntent`
items are published on the StrategySignal topic. It does not call an exchange.

## Deterministic Execution Context

For each decision event, the runner assembles one immutable
SDK `StrategyContext`:

```text
env / tenant_id / workflow_id / node_id / run_id
decision_time
market_window + terminal_feed_event_id
eval_snapshot + evaluation_id
portfolio_snapshot + portfolio_version
strategy_code_version
validated_hyperparameters
risk_limits
```

The evaluation is eligible only when it was published and effective at the
decision time, its input watermark does not look beyond the terminal market
event, and it has not expired. Hyperparameters are validated against the
strategy's versioned schema before execution. The portfolio snapshot must meet
the strategy's freshness and account requirements.

The same context and runtime version must yield the same output. Randomness,
current wall time, network access, and hidden mutable process state are absent
or explicitly seeded and recorded.

## Decision Result

`Effects` contains bounded `TradeIntent`, service request, and timer lists. A
`TradeIntent` carries instrument, side, quantity/exposure, order constraints,
execution mode, and the immutable input/version references that caused it.

The runner emits no opening intent when:

- evaluation regime is `UNKNOWN` or confidence is below policy;
- the evaluation or portfolio snapshot is missing, stale, future-dated, or
  incompatible;
- recommended parameters fail schema/range validation;
- strategy execution times out, fails validation, or returns an invalid signal.

Only validated intents are published to Order. No-intent decisions may be
retained as state/audit metrics without entering the execution queue.

## Runtime and State

- Controller owns one worker set per strategy pipeline.
- The runner uses a strategy-specific feed consumer group distinct from the
  Evaluator group, plus subscriptions for evaluation and portfolio snapshots.
- Inputs are joined by tenant, pipeline, strategy, account, instrument, event
  time, and version. Late updates cannot rewrite an already published decision.
- Stateful rolling windows have one active owner per partition and checkpoint
  enough state for deterministic recovery.
- Configuration changes create a new generation; an execution uses one
  generation from start to finish.

## Extension Points

| Role              | Contract                                        | Implementations                         |
| ----------------- | ----------------------------------------------- | --------------------------------------- |
| Service root      | `SigbotStrategyRunner`                          | Component startup                       |
| Execution engine  | `Strategy` (SDK)                               | `EmbeddedPythonStrategy`                        |
| Node runtime      | `StrategyNode` / `StrategyService`              | Serial routing and typed input handling |
| State transaction | `CheckpointStrategyTransaction`                 | Draft, checkpoint and Outbox commit     |
| Effect validation | `Effects::validate` plus Order hard-risk checks | Bounded output before publication       |

The Python Strategy SDK defines the stable user-code surface. AI code
generation belongs to the external research process; the runtime only executes
an approved, immutable strategy artifact.

## Python execution and capability boundary

- The Strategy service MUST embed CPython through Rust/PyO3. The baseline launches no separate Python process or per-strategy-code container and requires neither Landlock nor custom seccomp filters. Controller still manages tenant Strategy Pods with the standard container `RuntimeDefault` seccomp profile.
- User strategy code MUST consume normalized market/news, evaluation and portfolio inputs from Messager and calculate using the immutable SDK context. Persistent decision state belongs in `ctx.state`; output is bounded `Effects`.
- The host MUST control builtins and imports through an allowlist. Strategy code cannot directly use HTTP/network clients, files, environment variables, subprocesses, dynamic execution or interpreter introspection. Approved computation libraries must not expose hidden I/O capabilities.
- A new external data requirement MUST become a Datafeed source/provider that owns transport, authentication, normalization and event publication. Snapshot/compute needs use SDK requests and typed replies; Python code does not fetch the data itself.
- Exchange credentials/private clients are not SDK capabilities. Strategy emits intents; Order enforces hard risk and owns execution. Financial contracts retain exact decimal semantics.
- The current embedded baseline executes reviewed strategy artifacts. Language restrictions and a cooperative Python execution budget are not EVM-style isolation or hard process-level CPU/memory guarantees for malicious/native code. PyO3 is an embedding interface; [RestrictedPython](https://restrictedpython.readthedocs.io/en/latest/) supplies language policy rather than an OS security boundary.

### Strategy service Pod network policy

Controller MUST read `mode/allowed/denied` from the single configuration at
`services.component.strategy.policy.network` and successfully apply the
NetworkPolicy before creating or updating a tenant Workflow's Strategy Deployment.
Workflow artifacts cannot override this policy. It is included in component
configuration and the specification hash, so normal reconciliation applies changes.

`none` (default) permits no additional egress; `allowlist` permits only `allowed`
CIDRs; `denylist` permits addresses outside `denied` CIDRs. Lists accept canonical
IPv4/IPv6 CIDRs for all ports and protocols. DNS names, URLs and host:port are
unsupported; invalid configuration fails startup. Keep the `none` baseline when
no extra host egress is needed. External data always belongs to Datafeed; these
settings never grant network capabilities to Python code.

The host separately retains kube-system DNS on TCP/UDP 53, the internal API TCP
port for Pods in `services.platform.api.internal.namespace` labelled `sigbot.io/component=api`, and selected
worker tenant middleware and declared component service ports. Strategy does not
inherit generic Worker `egress_cidrs/egress_ports`. Remote API or middleware not matched by these selectors requires explicit operator CIDRs. These host connections expose no
clients to Python code. Docker egress firewalls remain a host operations concern.

Clusters MUST use a NetworkPolicy-capable CNI and avoid additive policies that
broaden Strategy Pod access. Creating the object alone does not verify data plane
isolation: acceptance must test required connections and rejected destinations.
See [Kubernetes NetworkPolicy semantics](https://kubernetes.io/docs/concepts/services-networking/network-policies/).

## Implementation Alignment

`SigbotStrategyRunner` serializes one decision instance and invokes
`on_hyperparameters(ctx, update)` or `on_data(ctx, event)`. The Python SDK
returns `Effects {intents, requests, timers}`; mutable state is a transactional
draft committed atomically with checkpoints and outgoing requests. Market,
evaluation, portfolio, execution, timer, snapshot, compute, notification, and
export results are typed inputs. Strategy publishes intents and cannot call an
exchange.

`EmbeddedPythonStrategy` invokes PyO3 in the Strategy service. RestrictedPython compiles user code with host-owned builtins/imports; fresh globals and captured stdout/stderr are restored after every callback. Only the supplied clock and approved pure computation modules are available. Supported aggregations can be delegated to PostgreSQL/TimescaleDB through Datafeed; Redis hot caching, generic distributed incremental workers and automatic Python parallelism remain unimplemented.

## Recovery and callback boundary

Stateful daily/weekly strategies also need checkpoints. Frequency selects input recovery policy; it does not remove persistence for decisions or financial facts. Successful callbacks currently commit Inbox completion, state/hyperparameters/cursors and Effects Outbox in one PostgreSQL transaction with expected-version fencing. Pod recovery preserves run_id and reloads its checkpoint. A new Run must not silently inherit another Run's decision state.

With API-owned databases, one domain RPC must atomically commit input identity, expected version, state draft and Effects before MQTT acknowledgement. Do not split this into independent RPCs or expose remote SQL transaction handles. Unknown exchange outcomes require reconciliation using the persisted client_order_id; checkpointing cannot guarantee exactly-once execution at an external exchange.

Low-frequency recovery restores rolling windows/indicators, watermarks, versioned evaluation and portfolio state, fills missing history in event-time order and warms calculations before opening positions using current prices and valid inputs. Stale catch-up signals must not become live orders. High-frequency recovery may use the latest market input and rebuild bounded windows, but must still restore orders, executions, funding, reservations, deduplication and committed Effects. Uniform latest/resume/replay recovery configuration is not implemented; the evaluator's one-hour freshness limit needs separate treatment before weekly evaluation can be claimed.

A callback exception discards its draft; checkpoint version fencing prevents a second owner from committing the same decision. Historical batches only warm state or compute; virtual-time replay invokes `on_data` event by event, and replay snapshot requests freeze LATEST to AS_OF at the supplied clock.

The embedded executor is `src/component/strategy/runner/src/python/worker/runtime_executor.rs`; its language policy is `runtime_policy.py`. SDK callbacks and Effects remain stable user contracts. Position control/rebalancing is expressed through Effects; it does not imply every built-in strategy has been delivered. Host log durability follows the [Logger capture contract](../logger/logger.md#rust-log-capture).

## Source Map

- Runner: `src/component/strategy/runner/`
- Python executor and SDK: `src/component/strategy/sdk/`
- Shared strategy types: `src/types/src/strategy/`
