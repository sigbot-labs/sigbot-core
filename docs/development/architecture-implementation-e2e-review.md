# 架构、实现与 E2E 审查

审查日期：2026-11-29–30，2026-12-01 结合远端 CI 失败证据补充复验（UTC+08:00；reports 目录时间为 UTC）。范围：`docs/architecture` 中的中英总览、API/A2A、Controller、Messager、九组件文档及两张架构图；对应 Rust/前端、Docker/Helm、默认 E2E 矩阵与 `verifier/`。本报告区分已实现、实际执行证据、尚缺功能和保留设计，不把旧报告、渲染或 ignored 测试当作本轮完整验收。

当前不能宣称实现已完全满足全部架构目标。最主要的功能缺口是 API 独占数据库边界尚未完成；最主要的验收缺口是主链由 harness 预置运行状态/启动组件，尚未证明同一 Run 的 UI/API → Controller → 九组件闭环；全部 Live 外部协议、租户中间件全生命周期、网络隔离和灾难恢复也仍有范围差异。

## 本轮确定且已修复的事项

| 编号 | 问题与修复 | 实现/验证位置 |
| --- | --- | --- |
| F01 | 删除 Sigbot 业务 gRPC listener、客户端和 protobuf。Datafeed Ingest 改为 POST，Relay 改为 WebSocket，复用现有 HTTP listener；保留工作负载鉴权、冻结节点校验、原子入库、PUBACK 后确认及断连回滚 | `src/api/http/src/internal/datafeed.rs`、`src/core/src/transport/{http,runtime}.rs`、`src/api/http/tests/internal/datafeed_test.rs` |
| F02 | 删除平台/Controller 自定义 Redis 启动恢复脚本及全部链接。平台采用标准 Bitnami Redis Cluster，租户 Kubernetes 资源直接由同一归档渲染，Docker 使用原镜像启动入口 | `deploy/helm/sigbot/charts/redis-cluster-8.8.2.tgz`、`src/controller/src/{kubernetes/redis,docker/middleware}.rs` |
| F03 | 新增统一 `IDiscovery: IProvider`，实现 RedisDiscovery 和 EtcdDiscovery。Controller 注册实例、续租、发现及注销，保留 Workflow 的原有数据库锁 | `src/discovery/`、`src/controller/src/{presence,server,controller}.rs` |
| F04 | 随主 Chart 提供标准 Bitnami etcd 归档和 Secret 配置；平台/租户及缓存契约夹具的 Redis 固定镜像与 Authguard 的 Redis Cluster 对齐 | `deploy/helm/sigbot/charts/etcd-12.0.18.tgz`、`Chart.{yaml,lock}`、`values.yaml`、`bootstrap/` |
| F05 | 防止旧租户 Redis 被静默改镜像/改挂载：Docker 拒绝自动替换旧布局，Kubernetes 拒绝自动替换不兼容 StatefulSet selector，数据卷保留 | 两种 Middleware Adapter；迁移决策见 T02 |
| F06 | 新增默认 `controller-discovery` 场景：真实 Redis/etcd 的所有权、续租、过期、清理契约，以及实际两个 Controller 副本跨 TTL 的注册证据 | `verifier/controller/s05_discovery.py`、`src/discovery/tests/providers_test.rs`、默认两种矩阵 |
| F07 | 修正新 verifier 的私网 DNS 访问错误。宿主 Rust 通过真实回环 Redis Cluster 测试重定向，通过端口转发访问 etcd；Controller 注册从实际部署的注册中心读取 | 同上；`client_checks.py`、case `config.yaml` |
| F08 | 补齐 etcd Bootstrap Secret、Kubernetes Secret 最终映射和端口转发；将 HTTP 替换同步到配置、工作负载端点、网络策略及已有 E2E 契约 | `verifier/infra/deployment.py`、`etc/sigbot.yaml`、Docker/Helm、workflow fixture |
| F09 | HTTP 入口提取 W3C traceparent/tracestate；内部 HTTP 使用同一追踪逻辑，WebSocket 握手和异步任务保留父上下文 | `src/api/http/src/http.rs`、`internal/datafeed.rs`、`transport/runtime.rs` |
| F10 | 编译测试缓存纳入 Controller 内嵌 Chart，防止只改 tgz 时复用旧测试二进制；结构检查不再禁止 AGENTS.md 要求的 E2E/Helm 分域目标目录，并扫描实际配置目录，新增 Discovery 契约检查 | `util/process.py`、`verifier/infra/structure_checks.py` |
| F11 | 修正中英架构说明/图中的业务 gRPC、CloudPirates、自定义 Redis 脚本和已实现共享消费组的过度声明；旧交接记录明确标为历史证据 | `docs/architecture/`、`docs/runbooks/deployment*.md`、`handover.md` |
| F12 | Bitnami Redis 的资源配置应在 redis.resources；修正平台/租户层级，并验证渲染后的 CPU/内存限制，避免配置被静默忽略 | `values.yaml`、`kubernetes/redis.rs`、`verifier/infra/verification.py` |
| F13 | Redis 恢复 verifier 不再写死旧容器名，改从实际 StatefulSet 读取 | `verifier/recovery_replay/s61_redis_cluster.py` |
| F14 | Linux 镜像实编译发现 etcd-client 还需要 Protobuf 的标准类型头文件；镜像与 CI 显式安装 libprotobuf-dev，避免依赖推荐包隐式安装 | `deploy/docker/Dockerfile`、`.github/workflows/ci.yml` |
| F15 | 上一轮 PR CI 的 Kubernetes 步骤未继承安装时的 kubeconfig；通过 GITHUB_ENV 显式传递，修复后续验证和清理找不到上下文的问题 | `.github/workflows/ci.yml`、Actions run 46257450724 的失败日志 |
| F16 | Linux 编译实测发现 ethers 宏会启动未受父命令 --locked 限制的 cargo metadata 并等待网络；显式预取锁定依赖，再让编译及子进程离线执行，避免编译中解析另一套在线依赖 | `deploy/docker/Dockerfile`、`.github/workflows/ci.yml`；本地上游 `ethers-core` 的元数据调用已核对 |
| F17 | 上一轮 CI 的 Redis 8-alpine 浮动标签已漂移到 8.12.0，集群总线默认规则变化使节点直接退出；统一缓存夹具为固定 Bitnami 7.0.14。两个 verifier 检测已退出节点并立即保留日志失败，不再空转十分钟 | CI artifact 的 rust-cache-3/fixture.log；`util/images.py`、`client_checks.py`、`s61_redis_cluster.py` |
| F18 | Rust 契约原来把编译和测试都放进普通场景 timeout，未使用 build-timeout；现先用锁定依赖和独立构建期限编译，再执行已校验测试二进制，保留每项测试的原有期限 | `util/process.py`；以真实 runner 的非复用构建场景验证，不增加 helper 单元测试 |
| F19 | 发现 .github/scripts 中仍有测试 E2E helper 和 verifier 的测试，违反“不测试测试代码”的要求；删除这两项，E2E 路径直接由真实 runner 验收 | `.github/scripts/workflow_test.py`；保留 CI/发布自动化自身的契约测试 |
| F20 | Playwright 安装默认会清理共享浏览器缓存；限制 case 安装为不执行全局浏览器 GC | `runner.py`，PLAYWRIGHT_SKIP_BROWSER_GC=1 |
| F21 | runner 自建运行镜像未记录 Git 提交，现与 Makefile 一样传入 BUILD_COMMIT_ID，统一实际构建溯源 | `verifier/infra/image.py` |
| F22 | 真实部署确认旧 Bitnami Redis 镜像需 UID 1001/GID 0 的目录写权限；修正 Compose 与 Controller 的 Redis 用户，并纳入规格哈希。Etcd 官方初始化脚本在 Rosetta 下用 ^etcd 识别进程失败，在 ARM 开发节点改用同版本、固定 digest 的官方原生 ARM 镜像，统一镜像准备/导入的平台校验；保持标准重启策略 | `docker-compose.yaml`、`docker/middleware.rs`、镜像 Catalog/Loader，保持标准镜像入口和鉴权 |
| F23 | 通用 Docker 就绪检查原来只列运行容器，并吞掉已退出状态，导致死亡节点空等；现检查全部容器，保留脱敏启动日志并立即失败 | `util/docker.py` |
| F24 | 真实 etcd TTL 契约发现 SDK 把已过期租约映射为 LeaseKeepAliveError；仅将明确的 lease not found 转换为 renew=false，允许重新注册，其余错误继续传播 | `src/discovery/src/discovery/etcd.rs`、真实 providers_test 契约 |
| F25 | Kubernetes 实部署发现标准 Redis/etcd 的默认 Secret 引用未跟随 case 的可配置 Secret 名；生成 values 统一注入现有 Secret，避免额外伪造默认名称 | `verifier/infra/deployment.py`、真实 Pod 配置错误证据 |
| F26 | Kubernetes etcdctl 检查遗漏标准 Chart 的密码文件模式；现在从文件/环境读取并用标准 ETCDCTL 凭据环境调用，不把密码写入宿主命令 | `controller/s05_discovery.py` |
| F27 | 删除独立内部 Service 后，Worker verifier 仍查找 sigbot-internal；统一通过配置引用已有 HTTP Service | `workflow_configuration/workers.py`、case services.api |
| F28 | 同一轮重复创建 Redis Cluster fixture 时复用了指向旧 Pod 的端口转发；重新建立受归属校验的转发，防止缓存客户端连接失败 | `workflow_configuration/client_checks.py` |
| F29 | Controller 实部署发现 serde_json 任意精度数字经 YAML values 序列化会改变类型，且 YAML 1.2 不识别 Chart 的 0755 文件模式；改用 Helm 支持的 JSON values，并转换 Kubernetes ConfigMap 的旧式八进制权限字段 | `kubernetes/redis.rs`、真实 Controller Redis 冷恢复场景 |
| F30 | Redis Chart 资源归属校验补齐 managed-by，与 worker-target、middleware 一并校验，避免收养其他管理方资源 | `kubernetes/redis.rs` |
| F31 | 100m CPU 的真实慢启动中，标准 liveness 在 Redis 初始化完成前重启容器；startup probe 复用 Chart 自带集群就绪脚本，避免 TCP 监听过早放行；保留 liveness/readiness 并给 10 秒执行期限，资源限额和恢复断言不变 | `kubernetes/redis.rs`，真实 Killing/liveness 事件验证 |
| F32 | CI Docker 不允许在自动分配子网的网络上设置静态地址；Redis 恢复夹具在全部停止/断开后，仅重建自己的空网络，显式使用引擎已选择的子网，再执行换址 | `verifier/recovery_replay/s61_redis_cluster.py`，CI 46315609186 的实际 daemon 错误 |
| F33 | CI Notifier 关闭后立即接替偶发失败：丢弃 PgConnection 不保证服务器已释放 session advisory lock；现等待显式 unlock 和连接关闭后返回，错误逐层报告 | `core/modules/notifier/{storage/postgres,handler/notifier}.rs`、`component/notifier/src/notifier.rs`；真实 PG 原契约连续 10/10 PASS |
| F34 | 本地冷部署发现 Authguard PG 的 loopback healthcheck 命中初始化临时服务器，AuthN 提前启动并连接超时退出；改为探测容器网络地址，等待最终对外服务就绪 | case `deploy/authguard/docker-compose.yaml`；没有增加密码重试、旧版兼容或替代 IAM 实现 |
| F35 | Kubernetes 冷部署复现平台/Authguard Redis 被 liveness 在集群组建中重启，以及 pgvector 的 1 秒探针超时导致初始化 Job 连接失败；为三者增加真实就绪命令的 startup probe 和有限执行期限，保留资源限额与恢复断言 | `deploy/helm/sigbot/values.yaml`、infra 真实渲染断言；新配置渲染报告 `20261201120751` PASS，冷部署失败报告 `20261201120106` 保留 |

Authguard SDK 和 OTLP 使用的上游 gRPC 协议属于独立中间件能力；它们不是 Sigbot 的业务 gRPC API。没有通过删掉这些依赖弱化 IAM 或可观测性。

## 按架构领域核对

| 范围 | 当前实现 | 缺失或验证边界 |
| --- | --- | --- |
| API / A2A / IAM / Web | 十领域 CRUD 复用 Core；Authguard 2.3.2 独立部署，Envoy 同源路由，页面及个人菜单使用 MF；Paper/Live 请求头与 Workflow 准入校验 | 外部 mcpfather 部署和 Agentvault 支付 SDK 不在默认全链路验收；支付仍未接入。切换 UI 模式不会自动停止已有 Run，见 T04 |
| Controller / Discovery | 两种注册中心 Provider、两副本心跳；数据库 claim 防止同一 Workflow 重复协调；Docker/Kubernetes Adapter | 成员发现不等于领导选举或分片分配。Docker 默认通告服务 DNS，尚未建立逐副本可调用管理端点。租户四中间件全生命周期验收见 G02 |
| Datafeed | REST/MCP/A2A、新闻/RSS、公共行情、修订/水位、LATEST/AS_OF、有界查询与持久事件；Ingest/Relay 已经 HTTP 化 | Query/Compute 仍通过 Core Handler 连接 PG；缺通用分布式增量状态、Redis 热缓存、完整衍生指标和跨 Workflow Source Pooling |
| Evaluator | 有界 OpenAI-compatible 调用、五态概率、引用校验、快照/Outbox、决策水位 | 案例加载主要按时间/范围读取 PG；不能把 pgvector 扩展距离测试当作生产 RAG 召回质量。无 MAS Agent Loop；LLM 调用仍跨越持有 Claim 的数据库事务，需租约/两阶段提交设计 |
| Strategy | PyO3/RestrictedPython、事务 State/Effects、Checkpoint fencing、串行决策、查询/通知/导出结果回调 | 未完成通用分区所有权、共享副本消费、增量模型分片；低频 latest/resume/replay 恢复策略未统一，评估新鲜度仍有一小时限制。语言限制不是恶意原生代码的资源隔离 |
| Order / Exchange | 风控、Wallet 预占、持久 prepare/submit/reconcile、真实 SDK 协议适配和不可变执行事实 | 默认主链为 Paper；Live SDK/RPC 夹具不代表九组件 Live 链已整体覆盖。Venue 能力完整度不同；旧市场客户端中的 search/list/conid TODO 不能推导为已支持能力 |
| Wallet | 不可变复式记账、预占释放、乱序终态、精确 quote_quantity、余额/仓位投影 | 完整多资产 NAV、公司行动、衍生保证金/清算、持续外部账户对账尚未完成或未验收 |
| Backtest | 虚拟时钟、冻结历史、记录评估、限价后续 Tick 撮合、费用/滑点、回放屏障与恢复 | 缺完整用户侧取消/结果状态机和收益报告模型；部分成交、深度/队列、延迟、Stop、Funding/Margin/Liquidation 未完整建模；不能宣称所有模型分片字节等价 |
| Notifier | 站内/Email/Telegram、版本化模板、持久状态、去重/重试、Unknown 与 Rejected 区分 | 默认主链侧重站内；缺真实协议层 SMTP/Telegram 全链路夹具、耐久死信/Expiry/渠道限流；QQ 为保留设计 |
| Exporter | Kafka、Google Sheets 固定 Range PUT、稳定业务键、Checkpoint | 默认链路验证 Kafka；Sheets 协议、独立耐久重试调度、多目标隔离和多 Broker 故障切换仍缺完整验收；MQTT/HTTP Sink 为保留设计 |
| Logger | SQLite WAL durable ACK、不可变 S3 分块/哈希、PG Cursor、Strategy 的 Python/Rust 捕获 | 缺实时 WebSocket Fan-out、全部 Rust 宿主采集、卷损毁恢复、生产桶保留/复制策略 |
| Messager | MQTT QoS1、持久会话、手动 ACK、PUBACK、Inbox/Outbox、幂等/补放、短期 requestSpanId 配对 | 无分布式共享消费/分区 owner 契约；Local 不具备持久广播等价性；缺磁盘灾难/持续压力验收，生产 TLS/角色 ACL 范围见 G06 |
| 配置 / 存储 / 部署 / CI | 强类型配置、Secret 引用、单向 Handler/Repository、标准 Chart、统一 Gateway、PR 临时镜像流程 | 物理 API 数据库边界 G01 未完成；E2E 目录规范 V06 未迁移；升级已有数据与最终态基线不能当成可自动兼容 |

## 仍缺的功能与风险

| 编号/优先级 | 已确认事实及证据 | 建议后续工作 |
| --- | --- | --- |
| G01 / P0 | API 独占数据库连接只完成 Datafeed Ingest/Relay。`evaluator/src/llm/llm.rs`、`order/src/processing/workflow_order.rs`、`wallet/src/ledger/account.rs`、`backtest/src/history/history.rs`、`exporter/src/exporter.rs`、`notifier/src/notifier.rs`、Strategy Checkpoint、Controller 和 Datafeed Query 仍构造连接型 Core Handler | 为每个领域设计一次原子 HTTP 命令，携带输入身份、预期版本、状态与 Effects；禁止远程 SQL/事务句柄。按领域迁移，并以网络/凭据隔离证明只有 API 可连业务库，见 T01 |
| G02 / P1 | 平台 Redis 恢复和部分 Worker 生命周期测试不等于租户四中间件的完整创建、配置更新、全部重启、保留卷停止/再启；Bitnami 替换改变资源名、selector 和数据格式兼容性 | 增加针对真实 Controller 的全生命周期场景，分别覆盖 Redis/TimescaleDB/pgvector/EMQX。先确认 T02 的迁移策略 |
| G09 / P1 | `runtime.py::seed` 直接插入 running wf_run，`ProductServices.start`/`deployment.py` 由 harness 启动产品组件；Controller 的 e2e-platform 身份配置并不构成数据库扫描过滤。组件是真的，但默认主链未通过同一 HTTP/UI 启动的 Run 验证 Controller 全程调度 | 改为 HTTP 创建/启动后捕获服务器分配的 run_id，等待真实 Controller 在已注册 Worker 编排，再把同一 run 的交易与 UI 证据关联。不要保留直接制造运行状态的验收捷径 |
| G03 / P1 | 生产 RAG、概率校准、Agent Loop 不由单次 JSON 夹具证明；Evaluator 持有数据库 Claim 后等待外部模型响应 | 先确定是否交付 RAG/Agent Loop；分离长 I/O 与短事务时加入租约和 fencing，不能简单提前提交造成双重输出 |
| G04 / P1 | 默认运行链主要验收 Paper/Backtest，Live SDK/合成 RPC 回执只证明适配契约 | 增加使用外部 mock 的 Live 完整链场景，覆盖未知提交、重启后同身份对账、费用与终态乱序；无需真实资金或生产域名 |
| G05 / P1 | 同角色副本没有共享消费分区所有权；Controller Discovery 仅为成员注册，不能据此把 Strategy/Evaluator 扩为任意副本 | 明确 HA/分片目标后实现稳定分区、owner lease 和 fencing，再增加双副本故障接管验证，见 T03 |
| G06 / P1 | 默认 ACL 夹具验证租户/环境隔离及 broker 重启，不能证明所有生产角色最小权限、TLS、磁盘损毁和容量上限 | 给出部署级 TLS/角色规则和容量 SLO，以独立有界场景验证；不以客户端校验替代 broker/CNI 授权 |
| G07 / P2 | Backtest、Wallet、Notifier、Exporter、Logger 和数据源的保留能力见领域矩阵；它们不是这次替换协议能够顺带完成的小修 | 确认产品优先级后分别设计，避免仅增加空接口或返回成功的占位实现 |
| G08 / P2 | `strategy/runner/src/python/python.rs` 仍导出旧 PythonStrategy，含 unimplemented，当前正常节点使用 EmbeddedPythonStrategy；SDK 的 parse_ticks 也仍是未完成公开 Rust 符号 | 确认旧公开入口是否需要兼容，再删除或实现；不能把未走到的旧分支当成已完成功能 |
| G10 / P2 | `src/component/strategy/runner/requirements.txt` 的 polars/pandas/pyarrow 未固定版本，间接 NumPy/dateutil 同样会漂移；镜像重建已实际解析出新版本 | 先明确支持的 Python ABI/基础镜像范围，再生成各受支持环境的锁定依赖；不能直接固定到只支持新 Python 的版本而破坏旧镜像覆盖 |

## verifier 审查

| 编号 | 问题/边界 | 处理状态 |
| --- | --- | --- |
| V01 | 宿主 Rust 使用私网 DNS，macOS VM/CI 不可复现 | 已修复，见 F07 |
| V02 | etcd Secret/forward 缺失导致部署与测试配置脱节 | 已修复，见 F08 |
| V03 | 只改内嵌 Chart 可能复用旧 Controller 测试二进制 | 已修复，见 F10 |
| V04 | `--scenario` 可选择后续场景，但 pipeline/recovery/otel 依赖本次调用生成的 run、消息和报告。`--reuse-environment` 不能恢复全部依赖证据 | 当前失败会明确报告，不是独立场景证明；建议声明前置依赖并自动补齐，见 T05 |
| V05 | 默认矩阵部分检查通过原生 Rust 集成测试执行，在真实 PG/broker 上测试 Handler，但不一定经过生产 Envoy/工作负载身份边界；内部 API 集成测试的成功回调明确为模拟 broker confirmation | 应把这种证据标为契约集成，生产链路由 pipeline、ACL、UI 等另行证明。增加拒绝/过期凭据到真实服务的负向链路；不能把测试进程当产品进程 |
| V06 | 当前 case 根下为 runner/util/deploy/verifier/reports，AGENTS.md 要求 case/e2e/{common,config,deploy/deployer,verifier,reports}；verifier 仍有 deploy/init/verify 生命周期而非仅 verify(context) | 已删除反向禁止规范目录的断言；完整迁移需要同步 Makefile/CI/报告链接和所有导入，尚未进行。建议单独做原子目录迁移，见 T05 |
| V07 | `workers.py::connectivity` 从普通 probe Pod 只测 PG/MQTT 成功，不能证明实际 Strategy Pod 的 NetworkPolicy 拒绝未授权出口；静态 network_policy_test 也不能证明 CNI 数据面 | 缺少真实 Strategy 标签/策略下的允许与拒绝探测；记录为待补验收，不报告隔离已全面成功 |
| V08 | `s55/s56/s57` 验证当前 run 的业务指标、生产者 span 和工作负载日志，不等于所有 HTTP/WS 消费端父子跨度、全组件 OTel 指标矩阵或全部日志归档 | HTTP W3C 传播已修；还需明确每个入口/组件应有的指标、父子跨度及归档范围，然后扩大断言 |
| V09 | PostgreSQL 的约束、投影和幂等测试不等于 API-only 数据库权限验证；pgvector 距离计算不等于 Evaluator RAG 集成；Kafka ACK/Checkpoint 不等于 exactly-once | 保持范围说明，并把 G01/G03/G06 转为独立可失败的验收场景 |
| V10 | 默认场景只覆盖启用能力；mcpfather、Agentvault、Sheets、SMTP/Telegram、全部 Venue、浏览器端全部业务 CRUD 没有被完整矩阵穷举 | 按确认后的产品范围扩充。外部 API 应由独立 mock 提供，IAM/Gateway/数据库/broker/产品进程继续真实运行 |
| V11 | 主链真实组件的启动和 wf_run 状态由 harness 预置；UI start 的 202 与另一条运行链的成交证据分开，Kubernetes 部分 runtime 将多个组件放入同一 Pod | 已确认 G09，当前报告不能宣称已验证完整平台调度闭环；应增加同一真实 Run 的 Controller 调度验收 |

保留 `runner.py` 为唯一 E2E 入口，没有新增测试 verifier/helper 的 tests 目录。截图来自真实 Playwright 页面；失败截图和当前 run 的请求证据保留在报告内。旧的 `web`/`web-full` 报告属于历史，当前统一场景为 `web`。

## 本轮验证证据

2026-12-01 的补充复验：Rust 220 PASS / 63 ignored、真实 Notifier PG 契约连续 10/10、CI 辅助 7 PASS、Helm lint 和 Clippy correctness gate 通过。Docker `20261201114337` 默认矩阵 13/13 PASS、37 张截图，产品浏览器 8/8 PASS；Kubernetes 专用探针配置的全渲染 `20261201120751` PASS。Kubernetes `20261201121003` 通过基础设施、发现和配置三组，随后共享 VM 内存及 swap 耗尽而中断；它不是完整 PASS。已清理本用例，回收临时 swap，完整新提交复验由隔离 PR CI 执行。以下是 2026-11-29–30 的历史本地证据，不能替代这轮远端结果。

- Rust 全目标构建及全工作区测试通过：220 PASS（含文档测试），63 项显式忽略；忽略项不计作执行成功。7 项 CI 工作流/发布辅助测试和全工作区 Clippy correctness gate 通过；仍有已有 lint/上游未来兼容性警告，不称为零警告。HTTP 最后修改后 6 PASS、2 ignored 复验通过。
- 部署/结构渲染：[`20261129154046/summary.md`](../../use-cases/marketpulse-autonomy-quantification/reports/20261129154046/summary.md)。只证明渲染范围。
- Docker 首次部署报告 20261129162542 为 FAIL：共享 Colima 镜像盘触发 Kubelet GC，回收了新构建但尚未使用的镜像；以清理未使用构建缓存降低磁盘占用后重建。未主动删除正式命名镜像。
- Docker 20261129172356：Redis/etcd 均健康（原生 etcd 零重启且日志不含密码）；迁移阶段按设计拒绝了修改后过期的宿主 CLI 缓存，补建 sigbot-cmd 后重跑，未将此轮标为通过。
- Docker 20261129173020：12/13 组通过，37 张统一 UI 实拍；仅新增 etcd 过期租约契约失败，已定位 SDK 错误映射并最小修复，由下列专项及最终完整矩阵复验。不把这轮称为完整通过。
- 发现专项 20261129175158：三项全部通过（真实 Redis/etcd 及两个实际 Controller 跨 TTL 存活），确认 F24 的过期租约修复。
- 非复用构建路径 20261129175358：通过真实 runner 完成构建及三项发现验证，确认 F18，而非用 helper mock 单元测试代替。
- 最终源码/探针镜像 Docker 默认矩阵 20261129194514：13/13 组全部通过，37 张统一 UI 实拍，包含最终修复及真实发现。此前 20261129175602、20261129190232 也通过 13/13，仅作为过程证据。
- 产品浏览器测试通过 8/8，连接实际 Docker Gateway。
- Kubernetes 适配复验 20261129182315：发现、配置、Workflow 启动 3/3 组全部通过，确认 F25–F28；首次连锁失败不计为通过。
- Kubernetes Redis 专项 20261129184738：真实 Controller 六节点创建/全停换址恢复/数据及节点 ID 保留、平台标准 Redis 恢复全部通过，确认 F29–F31。
- Kubernetes 保持业务运行的负载专项 20261129192808：租户六节点及平台三节点全停/换址/节点 ID 与数据保留全部通过，确认最终集群就绪 startup probe。
- 最终 Kubernetes 默认矩阵 [`20261129195537/summary.md`](../../use-cases/marketpulse-autonomy-quantification/reports/20261129195537/summary.md)：13/13 组全部通过，37 张统一 UI 实拍，包含最终源码/集群就绪探针。两端合计 74 张截图；[Docker 图集](../../use-cases/marketpulse-autonomy-quantification/reports/20261129194514/ui-screenshots.html)、[Kubernetes 图集](../../use-cases/marketpulse-autonomy-quantification/reports/20261129195537/ui-screenshots.html)。
- 两端运行镜像的 linux/amd64 manifest 均为 `sha256:5a27adb7e670aa25a3fb971584cb906ea2b86686d0dcb8f512b7f23be0d92e8a`，运行二进制 SHA-256 均为 `20847e24e7d0788b1fe48f0018dfca018d16bc3191fd368905c59ff3687b04ea`。本地镜像包含提交前的最终工作区源码，其 Git label 为构建时的父提交 c87e4ba；不能将此 label 当作待推送新提交的构建证明，远端 CI 将从新 head 重新构建。
- 生产运行镜像在 UID 1000、只读根文件系统、无网络条件下，实际 Helm 渲染标准 Redis 归档成功（5 个标准资源），确认 Controller 的新增运行时工具可用。
- reports 目录是运行产物，不入 Git；CI 通过 Actions 的 pr-test-evidence artifact 交付。同名本地目录链接不等于 GitHub 永久证据。
- 宿主/测试 VM 在构建中监控；只清理本 case 旧验收环境，保留其他项目和正式命名镜像。Docker 已通过 runner 清理；最终 Kubernetes 验收环境保留。本轮临时 1 GiB swap 已停用并删除，原有 2 GiB swap 保留。

本轮完整矩阵均从仓库根目录通过唯一入口执行，镜像和原生二进制先完成构建，再使用 `--reuse-build`；该参数不是跳过场景验证。macOS 原生构建显式设置本机 SDKROOT，网络使用已配置代理；CI 从 PR head 重建。对应 UTC+08:00 的启动时间分别为 2026-11-30 03:45:14 和 03:55:37。

```sh
python3 use-cases/marketpulse-autonomy-quantification/runner.py --deployer docker --deploy --reuse-build --timeout 600
python3 use-cases/marketpulse-autonomy-quantification/runner.py --deployer kubernetes --deploy --reuse-build --timeout 600
```

## 待确认 TODO

1. **T01：数据库边界。** 2026-12-01 用户进一步确定独立 `SigbotTenantApiServer` 归口九组件的租户数据库操作，平台 `SigbotPlatformApiServer` 代理租户业务请求；方向无需再确认。目录迁移、原子命令与 Authguard 信任/续约契约见 [租户 API 方案](tenant-api-runtime-plan.md)。不得保留长期直连旁路；Logger 私有 SQLite WAL 的归属需与“全部 DB 操作”口径明确。
2. **T02：已于 2026-12-01 明确取消兼容范围。** 用户确认项目尚未上线，不需要旧 Redis 数据、旧部署或旧接口的兼容逻辑及迁移工具。后续直接采用新结构与全新 E2E 环境；资源归属与租户隔离检查仍是安全契约，不属于版本兼容。
3. **T03：多实例目标。** Controller 先保留数据库 claim + 注册发现，还是还需 leader election/任务分片/逐副本 RPC？Strategy/Evaluator 是否也要 HA 接管？此外 ControllerPostgresRepository::active_workflows 当前全环境/租户枚举，LIMIT 128 无分页；需确认平台级授权范围及大规模调度公平性。建议先确定实际故障接管语义，不能用注册列表代替所有权协议。
4. **T04：Paper/Live 大开关。** 当前选择影响工作台视图和启动准入，已有 Run 保持冻结模式；是否另需平台级暂停/禁止实盘按钮？建议把“切换视图”和“停止/禁止既有 Live 工作”定义成明确业务操作，不能仅靠换色或本地偏好实现。
5. **T05：验收交付范围。** E2E 规范目录迁移是已确认的结构缺口。待确认后续批次顺序：建议先补齐同一 Run 的 Controller 编排闭环，再做目录原子迁移、前置依赖声明、Live 外部 mock 链路和真实网络拒绝测试，再扩展支付/RAG/回测报告/通知导出；同时确认支持的 Python ABI，以便锁定科学计算依赖；全部保留跨机器可复现和统一入口。
