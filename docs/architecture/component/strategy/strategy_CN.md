# Strategy Runner

[English](strategy.md) · [架构总览](../../overview_CN.md)

**状态：** 已实现确定性 Python Effects、事务 State 与内嵌 Python 能力控制；分布式增量/模型分片仍待完成。

`SigbotStrategyRunner` 是单个 Strategy Pipeline 的确定性决策边界。它 Join 规范化
行情、最新有效 AI Evaluation 与当前 Portfolio Snapshot，运行带版本 Python 策略，
返回类型化 `Effects { intents, requests, timers }`；通过校验的 `TradeIntent` 发布到
StrategySignal topic。它不能调用 Exchange。

## 确定性执行上下文

每个 Decision Event 都组装一个不可变 SDK `StrategyContext`：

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

只有 Evaluation 在 Decision Time 前已发布并生效、其 Input Watermark 不超过终点行情
事件且尚未过期时才可使用。超参数在执行前按 Strategy 的版本化 Schema 校验。
Portfolio Snapshot 必须满足 Strategy 的 Freshness 与 Account 要求。

相同 Context 与 Runtime Version 必须产生相同输出。Random、当前 Wall Clock、Network
Access 与隐藏进程可变状态必须不存在，或显式 Seed 并记录。

## 决策结果

`Effects` 包含有界的 `TradeIntent`、服务请求和 Timer 列表。`TradeIntent` 携带
Instrument、Side、Quantity/Exposure、Order Constraint、Execution Mode，以及导致本次
决策的不可变输入与版本 Reference。

以下情况不得产生开仓 Intent：

- Evaluation Regime 为 `UNKNOWN`，或 Confidence 低于 Policy；
- Evaluation/Portfolio Snapshot 缺失、过期、来自未来或不兼容；
- 推荐参数未通过 Schema/Range Validation；
- Strategy 执行 Timeout、失败，或返回非法 Signal。

只有通过校验的 Intent 才发布给 Order。无 Intent 决策可保留为 State/Audit Metric，
但不进入执行 Queue。

## Runtime 与状态

- Controller 为每个 Strategy Pipeline 管理一个 Worker Set。
- Runner 使用与 Evaluator 不同的 Strategy-specific Feed Consumer Group，并订阅
  Evaluation 与 Portfolio Snapshot。
- 输入按 Tenant、Pipeline、Strategy、Account、Instrument、Event Time 与 Version
  Join；Late Update 不能重写已发布决策。
- Stateful Rolling Window 每个 Partition 只有一个 Active Owner，并 Checkpoint 足够
  状态以确定性恢复。
- 配置变更产生新 Generation；一次执行从开始到结束只使用一个 Generation。

## 扩展点

| 角色              | 契约                                | 实现                             |
| ----------------- | ----------------------------------- | -------------------------------- |
| Service Root      | `SigbotStrategyRunner`              | 组件启动                         |
| Execution Engine  | `Strategy`（SDK）                   | `EmbeddedPythonStrategy`                 |
| Node Runtime      | `StrategyNode` / `StrategyService`  | 串行路由与类型化输入处理         |
| State Transaction | `CheckpointStrategyTransaction`     | Draft、Checkpoint 与 Outbox 提交 |
| Effect Validation | `Effects::validate` 与 Order 硬风控 | 发布前有界输出校验               |

Python Strategy SDK 定义稳定的用户代码 Surface。AI 生成代码属于外部 Research
Process；Runtime 只执行已批准、不可变的 Strategy Artifact。

## Python 执行与能力边界

- Strategy 服务必须通过 Rust/PyO3 在进程内嵌入 CPython。当前基线不启动独立 Python 子进程或按策略代码另建容器，不依赖 Landlock 或自定义 seccomp 过滤器；Controller 仍编排租户 Strategy 服务 Pod，并保留容器标准 `RuntimeDefault` seccomp 配置。
- 用户策略代码必须从 Messager 接收规范化行情/新闻、评估及组合输入，基于只读 SDK Context 计算。持久决策状态放入 `ctx.state`，结果通过有界 `Effects` 返回。
- 宿主必须以白名单控制 builtins 和 import。策略代码不能直接使用 HTTP/网络客户端、文件、环境变量、子进程、动态执行或解释器反射；批准的计算库也不能间接暴露 I/O 能力。
- 新增外部数据需求必须扩展 Datafeed 的 source/provider，由 Datafeed 负责连接、认证、规范化及事件发布。Snapshot/Compute 经 SDK 请求及类型化回复完成，Python 策略不自行抓取外部数据。
- Exchange 凭据和私有客户端不属于 SDK 能力。Strategy 只输出 Intent，Order 执行硬风控及交易；金融契约继续使用精确 Decimal 语义。
- 当前内嵌基线运行经过审核的策略 Artifact。语言限制及协作式 Python 执行预算不等同于 EVM 隔离，也不保证对恶意代码或 Native Code 的进程级 CPU/内存限制。PyO3 是嵌入接口；[RestrictedPython](https://restrictedpython.readthedocs.io/en/latest/) 提供语言策略，并非操作系统安全边界。

### Strategy 服务 Pod 网络策略

Controller 必须从单一配置 `services.component.strategy.policy.network` 读取
`mode/allowed/denied`，先成功应用对应 NetworkPolicy，再创建或更新租户 Workflow 的
Strategy Deployment。Workflow Artifact 不得覆盖该策略；策略写入组件配置并纳入规格
哈希，变更通过正常协调生效。

`none`（默认）禁止额外出站；`allowlist` 只允许 `allowed` CIDR；`denylist` 允许除
`denied` CIDR 外的地址。名单只接受规范 IPv4/IPv6 CIDR，作用于所有端口和协议；
不支持域名、URL 或 host:port，错误配置在启动时拒绝。保持无需新增外部出站的
`none` 基线；额外数据来源始终扩展 Datafeed，不能借此给 Python 开放网络能力。

宿主运行时单独保留 kube-system DNS 的 TCP/UDP 53、配置的平台 namespace（`services.platform.api.internal.namespace`）内且带
`sigbot.io/component=api` 标签的内部 API TCP 端口，以及所选 Worker 的租户中间件和
明确声明的组件服务端口。Strategy 不继承 Worker 的通用 `egress_cidrs/egress_ports`。
远端 API 或中间件如不能由上述 selector 匹配，必须由运维配置明确 CIDR；这些宿主通信例外不向
Python 策略暴露客户端。Docker 出站防火墙仍由宿主运维负责。

集群必须使用支持 NetworkPolicy 的 CNI，并避免其他叠加策略放宽这些 Pod 的出站。
创建策略对象不等于已验证数据面隔离；连通性验收须分别验证必要通信成功和未授权
目的地失败。语义依据：[Kubernetes NetworkPolicy](https://kubernetes.io/docs/concepts/services-networking/network-policies/)。

## 实现对齐

`SigbotStrategyRunner` 已串行化单个决策实例，并调用
`on_hyperparameters(ctx, update)` 或 `on_data(ctx, event)`。Python SDK 返回
`Effects {intents, requests, timers}`；可变 State 是事务草稿，与 Checkpoint 和出站请求
原子提交。行情、评估、组合、执行、定时、Snapshot、Compute、Notification 与 Export
Result 都是类型化输入。Strategy 只发布 Intent，不能调用 Exchange。

`EmbeddedPythonStrategy` 在 Strategy 服务内调用 PyO3；RestrictedPython 使用宿主提供的 builtins/import 白名单编译用户代码。每次回调使用新 globals，并在结束后恢复 stdout/stderr。代码只使用注入时钟及批准的纯计算模块。支持的聚合可通过 Datafeed 下推 PostgreSQL/TimescaleDB；Redis 热缓存、通用分布式增量 Worker、Python 自动并行仍未实现。

## 恢复与回调边界

Checkpoint 对 1day/1week 等有状态策略同样必要。频率决定恢复输入策略，不决定账本/决策
状态是否持久化。现有实现每次成功回调将 Inbox 完成、状态/超参/计算游标和 Effects Outbox
在同一 PG 事务提交，通过 expected_version fencing；Pod 重启复用 run_id 后加载该
Checkpoint。新 Run 不应隐式继承旧 Run 决策状态。

API 独占数据库后，应通过一次领域 RPC 原子提交输入身份、预期版本、状态草稿及 Effects，
成功后再确认 MQTT；不能拆成多个 RPC 或暴露远程 SQL 事务。外部下单超时应根据持久化
client_order_id 对账，Checkpoint 不保证外部交易所 exactly-once。

低频恢复加载滚动窗口/指标、水位、版本化评估和组合版本；缺失输入从持久历史按事件时间
恢复，先预热/重算，再用当前价格、有效评估和最新组合恢复开仓，不能把过时信号变成实盘指令。
高频可以只接收最新行情并重建有界窗口，但订单、成交、资金、预占、幂等身份和已提交 Effects
仍须恢复。latest/resume/replay 尚未成为统一恢复配置；当前评估的一小时新鲜度限制也需
单独调整，不能直接宣称支持周级评估。

回调异常丢弃事务草稿；Checkpoint 版本 Fencing 防止第二 Owner 提交同一决策。历史批量只负责预热/计算；虚拟时钟回放逐事件调用 `on_data`，Snapshot 请求将 LATEST 冻结为注入时钟的 AS_OF。

内嵌执行器位于 `src/component/strategy/runner/src/python/worker/runtime_executor.rs`，语言能力策略位于 `runtime_policy.py`。SDK 回调和 Effects 保持稳定；仓控/Rebalance 通过 Effects 表达，不表示所有内置策略均已交付。宿主日志耐久性遵循 [Logger 采集契约](../logger/logger_CN.md#rust-log-capture)。

## 源码地图

- Runner：`src/component/strategy/runner/`
- Python Executor 与 SDK：`src/component/strategy/sdk/`
- 共享 Strategy 类型：`src/types/src/strategy/`
