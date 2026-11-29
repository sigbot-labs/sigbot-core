# Controller

[English](controller.md) · [架构总览](../../overview_CN.md)

**状态：** 当前规范和实现边界。物理源码归属 `src/controller/`；每个 Controller 进程只运行一个
`CentralController` Provider，不再保留 Deployer、Factory 或 Standalone 分支。

## 职责

平台面核心服务是 API、Controller、Web：API 负责租户业务绑定、Workflow、Worker
和连接等配置 CRUD；Controller 负责租户级九个组件的启动、更新、停止与健康恢复。

数据面九个组件是 Backtest、Datafeed、Evaluator、Strategy、Logger、Exporter、
Notifier、Order、Wallet。它们按 Workflow Node 实例部署，通过租户/Workflow 隔离的
MQTT Topic 异步 pub/sub；Exchange 与 Messager 是组件内共享库，不独立部署。

## Reconciliation

```mermaid
flowchart LR
    ControlDB[(控制面 PostgreSQL)] --> Claim[Controller Handler / Run Claim]
    Claim --> Target[cluster_info]
    Target --> Prepare[租户 Middleware Prepare]
    Prepare --> Plan[九组件 WorkerPlan]
    Plan --> Docker[远程 Docker]
    Plan --> Kubernetes[远程 Kubernetes]
    Docker --> Status[Observed Health]
    Kubernetes --> Status
    Status --> Claim
```

每轮协调执行：

1. 按 `env/tenant_id/workflow_id` 锁定一个 active Workflow 和既有 `run_id`。
2. 固定或复用 `wf_run.cluster_id`；先选 Workflow 专属 Worker，再选同租户共享 Worker。
3. 在该 Worker 上幂等准备配置的 Redis、pgvector、TimescaleDB、EMQX。
4. 中间件全部就绪后，从持久化 Workflow Snapshot 生成九类 Node `WorkerPlan`。
5. 按 Backtest/Wallet/Order/Strategy/Evaluator/辅助消费者/Datafeed 顺序启动，保证订阅者
   先于生产者建立持久订阅。
6. Docker 使用具名 Container/Volume；Kubernetes 使用 Deployment、Service、
   NetworkPolicy 和必要的 PVC。配置哈希不变时不替换实例。
7. 把 observed ready/restarted 写回同一 Run；重启保持 `run_id` 并递增 attempt_no。

Strategy Pod 的网络规则由 `services.component.strategy.policy.network` 统一拥有，
不得被 Workflow 配置覆盖或继承 Worker 的通用外部出站权限。Controller 在 Deployment
之前应用 NetworkPolicy，失败时不启动或更新 Pod；具体模式、运行时通信例外和 CNI
要求见 [Strategy 网络策略](../../component/strategy/strategy_CN.md#strategy-服务-pod-网络策略)。

平台 API（HTTP/A2A）、Controller、Web 及默认启用的 Authguard 独立中间件服务
由同一静态 Helm Release 部署在 `sigbot-system`；外部 IAM 可显式独立管理。Worker 的 Namespace 必须等于
`services.platform.controller.workers.namespace_prefix`（默认 `sigbot-t`）加完整
`tenant_id`；Controller 在连接/准备及部署前校验，拒绝放到平台或其他租户 Namespace。
本项目 Tenant ID 是 UUID，不截断或另外映射为数字。E2E 只在名称前增加 `e2e-`，
分别为 `e2e-sigbot-system`、`e2e-sigbot-t<tenant_id>`；不以空 IAM Namespace 代替服务部署。
Namespace、租户运行时 Secret/ConfigMap、ServiceAccount 与 RoleBinding 由受信任的
部署 Bootstrap 预置；Controller 不因此获得集群范围或 Namespace 创建权限。

## 租户中间件

`cluster_info.middleware` 只允许四种中间件各自的 `image` 与
`resources {cpu_millis,memory_mb,storage_gb}`；不接受任意 PodSpec、特权、hostPath、
宿主网络或命令覆盖。默认值由单一 typed configuration 提供，Web 的表单/YAML 模式
都调用同一个 API 并接受相同服务端校验。

Redis 固定为六节点 Cluster（三主三从）；pgvector、TimescaleDB、EMQX 当前各一个
Stateful 实例。所有对象带稳定 `worker-target` ownership label。禁用某项会停止其工作负载，
但 PVC/Volume 保留以便恢复；停止单个 Workflow 不删除 Worker/租户级中间件。

组件端点只在 Worker 选定后注入：EMQX 写入节点 Messager 参数，其余通过统一
`SIGBOT__...` 配置层覆盖。凭据正文仅存在于远程 Kubernetes runtime Secret 或 Docker
宿主 owner-only env-file；`cluster_info` 只保存 Secret key 引用。

Controller 通过 `src/discovery/` 的统一 `IDiscovery: IProvider` 注册各副本。`RedisDiscovery` 使用真实 Redis Cluster、服务端时间租约和归属校验；`EtcdDiscovery` 使用 etcd lease 与条件事务。心跳续租、失效成员过期，关闭仅注销本进程拥有的注册。`services.platform.controller.discovery` 选择 Provider、namespace、TTL、凭据和通告地址。成员发现不替代 Workflow 数据库锁。标准 Bitnami Redis Cluster/etcd Chart tgz 位于 `deploy/helm/sigbot/charts/`；租户 Redis 同样由标准 Chart 渲染，镜像与 Authguard 对齐，不安装自定义 Redis 入口或恢复脚本。

## Provider SPI

Worker 连接记录包含 Provider Endpoint/认证引用、Tenant 或可选 Workflow 绑定、Priority、
Capacity、Heartbeat 与 `online/draining/offline/error` 状态。认证按 `auth_type`、运行配置
按 `runtime_type` 区分，凭据仅为中央 Secret key。选择使用行锁、容量计数与 `SKIP LOCKED`；
Controller 显式使用平台 Service Principal 的作用域，不借用 API 请求用户上下文。

Docker Worker 需预创建带归属标签的隔离网络、受控宿主目录下带租户前缀的 owner-only
env-file 及持久日志卷。Kubernetes Worker 需已有 Namespace、Runtime Secret/ConfigMap、
ServiceAccount、Egress Policy 与日志 PVC；Controller 不创建远端 Secret 或 Namespace。
中间件校验拒绝空/未经批准的镜像、`latest` 标签和越界资源；Helm/API/Web 共用唯一默认
Catalog，镜像源选择只覆盖值，不新增平行目录。

冻结 Node 输入转换为强类型 `services.component` YAML 并纳入 Spec Hash。进程只接收
`sigbot <module> --config /etc/sigbot/runtime/sigbot.yaml`；Kubernetes 挂载自有 ConfigMap，
Docker 把按规格不可变的文件上传至自有配置卷。删除 Worker 时清理这些配置资源；
运维预置 Secret 和保留的中间件数据各自维持生命周期。

最新四中间件 Reconciler 已有编译、Manifest 和 WorkerPlan 证据；旧 Datafeed/Strategy
Pod 生命周期不能证明其完整真实集群创建/更新/恢复/停止。见[开发验收证据](../../../development/handover.md#acceptance)。

| 层               | 契约/实现                           | 职责                                       |
| ---------------- | ----------------------------------- | ------------------------------------------ |
| Service Root     | `IController` / `CentralController` | Scheduler 与统一生命周期                   |
| Router           | `WorkerRouter`                      | 按 `cluster_info.provider` 选择执行适配器  |
| Runtime Provider | `WorkerProvider`                    | `prepare/apply/remove` 幂等契约            |
| Adapter          | `E2EDockerDeployer`                  | 远程 Docker Container、Volume、health      |
| Adapter          | `KubernetesController`              | 远程 K8s Workload、Service、Policy、health |

## 不变量

- Authguard 是用户、身份、成员、角色和权限的唯一来源；Controller 不维护全局用户上下文。
- Run claim 的 PostgreSQL 行锁和固定 `cluster_id` 防止重复 owner；重试不得偷偷迁移 Worker。
- Controller 只能修改同时匹配 managed-by、worker-target 和领域 owner label 的资源。
- Secret 不进入数据库正文、Plan、Status、Label 或日志；运行时只传引用和必要的进程环境。
- 同一 Strategy 决策实例始终单 owner；普通 Python 不因扩容自动并行。
- 停止、重复 reconcile、进程重启与乱序状态更新必须幂等。

## 源码地图

- Provider 与 Scheduler：`src/controller/src/{controller.rs,worker/}`
- Docker/Kubernetes Adapter：`src/controller/src/{docker,kubernetes}/`
- Worker Handler/Repository：`src/core/src/modules/controller/`
- Cluster CRUD API：`src/api/http/src/cluster/cluster.rs`
- Helm 平台面：`deploy/helm/sigbot/templates/{api,controller,platform,web}/`
