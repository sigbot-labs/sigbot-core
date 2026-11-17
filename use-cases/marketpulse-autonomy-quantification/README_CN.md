# Marketpulse 自主量化 E2E

本 case 集中管理组件部署、纵向场景与运行证据。Twitter、TruthSocial、OpenAI 是明确的外部 mock；内部 Datafeed、Evaluator、Strategy、Order、Wallet、Backtest 使用正式 Rust 组件和内嵌 PyO3 回调。唯一执行入口为 `runner.py`，仓库 Makefile 调用本 case。

## 执行

从仓库根目录运行：

```bash
make build test
make e2e-docker E2E_ARGS='--rounds 2' E2E_TIMEOUT=300
make e2e-k8s E2E_ARGS='--reuse-build' E2E_TIMEOUT=360
# 已初始化且归属本 case 的环境才可复用：
make e2e E2E_ARGS='--reuse-environment --reuse-build --rounds 2'
```

`make e2e` 顺序运行 Docker 和 Kubernetes。平台默认场景见 `deploy/sigbot/config/matrix.json`：Docker 与 Kubernetes 各 12 组纵向场景（原有断言保留在对应场景内）。`runner.py` 本身支持重复/逗号分隔 `--scenario`、`--rounds`、`--deployer docker|kubernetes`、`--timeout`、`--deploy`、`--reuse-build`、`--cleanup-after-run`。例如：

```bash
cd use-cases/marketpulse-autonomy-quantification
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m playwright install chromium
.venv/bin/python runner.py --scenario workflow-start,market-data,decision,execution-settlement,delivery-audit,recovery-replay,web --reuse-build --timeout 300
.venv/bin/python runner.py --stop-runtime --reuse-build
```

`E2E_PYTHON` 可选择已有解释器；`PLAYWRIGHT_CHROMIUM_EXECUTABLE` 可复用兼容 Chromium，旧 `MARKETPULSE_CHROMIUM_PATH` 仍可读。已配置可执行浏览器时不重复下载。`CONTAINER_CLI=docker|podman|"sudo -n podman"` 统一选择本机引擎，`PODMAN_COMPOSE_PROVIDER` 可指定 Compose v2。Rust 集成构建前执行 20 GiB target 守卫，使用一条编译任务；网络受限时设置 `HTTPS_PROXY=http://127.0.0.1:8800`。

## 配置、秘密与数据保留

`deploy/sigbot/config/config.yaml` 定义地址、身份和秘密环境变量名。`CaseEnvironment` 统一加载镜像 catalog，在私有 `.runtime/fixture.env` 保存本地生成的测试秘密（目录 0700、文件 0600），报告不输出秘密。已有环境可显式传入数据库、对象存储、MQTT 及 mock 凭据。部署时拒绝相互冲突的数据库密码或非本 case 的远程数据库地址。MQTT 使用限定 env/tenant、有效 4 小时的 JWT；这不是 Authguard 浏览器身份。

镜像选择与根 Makefile 一致：探测或 `IN_CN_GFW` 决定 `IMAGE_SOURCE=aliyun|global`，大陆配置拒绝非 aliyuncs.com 地址。使用的每个镜像仍须实际可获取。默认回环端口：PostgreSQL 15449、EMQX 18883、MinIO 19000、Kafka 19092、Web 15173、三个 mock 18481–18483。所有容器有明确资源上限。

正式 Chart 和 Compose 分别部署普通 PostgreSQL、TimescaleDB、pgvector，使用独立地址、凭据和卷。普通业务库使用 Bitnami PostgreSQL Chart 的默认镜像；两种扩展库使用各自官方镜像，分别运行 `migration/20261031000000/postgres/init.timescaledb.sql`、`init.vector.sql`。历史计算夹具在各自中间件创建独立临时数据库，并在退出时删除；不会向普通业务库安装 TimescaleDB/vector。SQLite 仅启用内建 JSON 与外键，不动态加载数据库扩展。

MinIO 固定版本、官方二进制哈希见 `E2EImagesDefinitions.minio_binary`。公共镜像不可达时，部署器下载固定版本的官方二进制，也可显式设置 `MARKETPULSE_MINIO_BINARY` 选择本地文件；部署器核验哈希后制作有限资源、non-root 的本地载体，并记录来源。它是实际 MinIO 容器，不冒充官方 registry 镜像。已有数据卷的 UID/GID 必须与运行用户一致，禁止用递归改写旧数据权限来掩盖问题。

实时主链使用 **Paper** 模式和 `deploy/sigbot/config/config.yaml` 中的独立 UUID 钱包/账户。不改写其他钱包、账本及历史身份；回放创建新的 Backtest 钱包。`scope.env` 为部署隔离标识，不决定交易行为。测试只发布外部 FundingFact，由真实 Wallet 入账，不直接种余额。

## 场景与证据

| CLI 场景 | 实际验证 |
| --- | --- |
| `infrastructure` | 正式部署渲染、镜像与 SPI 结构、协议 schema、数据库约束 |
| `workflow-configuration` | 认证配置 API、Run 启停、权限、幂等和 Redis 客户端兼容性 |
| `workflow-start` | 九类正式组件启动、私有健康检查；Kubernetes Controller 生命周期、租户隔离和真实 CNI |
| `market-data` | 外部边界、行情/新闻接入、历史修订、独立 TimescaleDB/pgvector 查询 |
| `decision` | 行情 → 评估 → 嵌入式 Python 决策 → 成交入账主链，以及原子 Effects |
| `execution-settlement` | 乱序/重复新闻逐条决策、真实撮合、未知结果对账与账本结算 |
| `delivery-audit` | 站内通知、Kafka 投递、Strategy/Rust 日志与 S3 不可变审计 |
| `recovery-replay` | Redis Cluster 全停换地址恢复、MQTT 补放、组件恢复、双账户补偿与双运行冻结回放 |
| `web` | Chromium 实际导航、Workflow 编辑和截图，不拦截 API |
| `otel-metrics` | Prometheus 运行级业务计数与成交量 |
| `otel-tracing` | Jaeger 中当前运行的实际 producer spans |
| `otel-logs` | 实际部署日志中的预期业务流转 |
| `redis-recovery / web-full` | 独立专项：Redis 冷恢复 / 真实 Authguard 登录（需有效浏览器身份） |

主链从公开 Binance 响应获取价格，由产品模拟撮合器执行，不发送真实资金交易。`execution-settlement` 仅注入外部新闻；消息证据 fsync 后 ACK，再核对新增订单/成交/非资金 journal 和借贷平衡。`recovery-replay` 冻结实际有限历史及已记录 AI 输出，虚拟时钟、排序/费用固定，每场景比较两个隔离 run，重启 owner 验证幂等。异步实时链和历史回放分别验收，不假设查询延迟相同。Snapshot/Compute 使用真实 PG/Timescale 有界查询；当前不宣称已实现 Redis 热缓存、分布式增量分片或任意 Python 自动并行。

旧 Run 的未发送 Outbox 会真实补放，不能删除账本或把过期行情刷新成当前时间来缩短验收。大量积压可能超过短超时；保留失败证据，等待补放完成后使用新的当前输入验收。订单必须继续拒绝过期市场证据。

`--reuse-build` 根据实际测试名、全部传递依赖及 `.d` 输入检查源码新鲜度，记录执行二进制 SHA-256；ignored 测试必须实际执行才可计通过。本地 E2E 镜像加载要求单节点集群。Kubernetes 继承 `KUBECONFIG` 或默认 kubeconfig 与当前 context；原生 K3s 可显式设置 `KUBECONFIG=/etc/rancher/k3s/k3s.yaml`。Colima（含命名 profile）和 OrbStack 复用对应 Docker context；containerd 统一流式导入到目标 VM/宿主机的 `k8s.io`，拒绝远端或镜像架构不匹配的环境。各宿主机使用链接的正式 Dockerfile 构建项目镜像。策略 Python 经 PyO3 与 RestrictedPython 能力策略在服务内执行，不需要额外 Python 子进程、Landlock 或 seccomp；报告记录镜像身份、平台、正式 Dockerfile 路径与二进制哈希。所有中间件、Worker、mock 镜像统一 `linux/amd64`，macOS/Windows 依赖容器引擎的指令翻译。仅 macOS 的 Solana 使用 `solana:3.1.14-arm64` 或 Aliyun `anza_solana:3.1.14-arm64`。Controller 验收导入同一个正式镜像，不再另编译 Worker Rust 载体。

报告写入 `reports/<UTC时间>/`，默认保留环境和失败记录。`--stop-runtime` 只停止 manifest 中镜像归属或 Kubernetes UID 匹配的本 case 工作负载；`--cleanup-workers` 仅清理有归属的 worker namespace；`--cleanup` 删除本 case 的部署和卷，应在证据归档后使用。Redis/扩展临时 fixture 自动清理，正式命名镜像及其他工作负载保留。最新结果统一见仓库的 [验收矩阵](../../docs/development/handover.md#acceptance)。

## 外部限制

`workflow-configuration` 中的内部 API 校验通过真实 HTTP 从头创建配置和启动 Run，再验证真实 gRPC/PG 的事件幂等、
权限与 Outbox 确认/回滚。broker callback 在此场景中明确模拟 PUBACK，不能当作 EMQX、
Timescale/pgvector 或 Controller 驱动完整链路验收。默认 Datafeed ingestion 已使用内部 API；
runtime fixture 以正式镜像启动 API 容器并使用独立 Authguard 测试凭据，其他数据库访问仍待迁移。

X 使用 `https://api.x.com/2/openapi.json` 的官方快照；时间、版本和 SHA-256 见 provenance。所有帖子是 schema 合规的明确合成数据。TruthSocial 未取得公开可核验的官方商业 OpenAPI，当前为明确标识的 Mastodon 兼容子集；不能声称已满足两个平台的最新官方 schema。LLM 是固定外部响应，不能证明模型质量。真实 Authguard Hosted Login、完整认证 UI、实盘/跨所成交和真实 SMTP/Telegram/Sheets 仍有独立验收门禁，源码存在不计通过。

本机验收统一使用现有默认 Colima VM，Docker 与 Kubernetes context 均为 `colima`。禁止另建或启动独立 E2E VM；两种后端顺序执行，并监控共享宿主机与节点资源。

## 目录与服务验收范围

- `util/{process,images,postgres,sqlite,kubernetes,docker,report,constant}.py`：只包含允许的通用工具类；Docker/Kubernetes 适配器探测原生环境、OrbStack、Colima 及命名 profile。
- PostgreSQL、TimescaleDB、pgvector、Redis、EMQX、MinIO、Jaeger、Prometheus、Grafana 只在正式 Helm/Compose 中定义；`deploy/sigbot/` 复用正式资产，仅覆盖验收身份、端口、资源。Kafka 保留为外部系统夹具。`mock-openai-api/`、`mock-twitter-api/`、`mock-truthsocial-api/` 统一使用 独立 `source/`、Dockerfile、Compose、Helm；镜像选择仍由 `util/images.py` 负责。
- `verifier/{infra,workflow_configuration,market_data,decision,execution_settlement,delivery_audit,recovery_replay,otel,web}/`：基础设施/Controller 生命周期、认证 API 和真实浏览器验收。

Runtime 启动全部九类组件并等待私有业务健康检查，再验证真实行情、评估、交易、账本、站内通知、Kafka 投递，以及 Logger MQTT/WAL/S3 索引链路。模型、社交源明确为外部夹具；Logger 服务使用真实采集的 Strategy 日志原样补放，不代表实盘资金或 Hosted Login 验收。单元/类库行为归 Workspace 测试阶段；必需的真实中间件契约归实际使用它的服务或基础设施。

策略回调使用宿主管理的 SDK/import 白名单；新增外部数据源归 Datafeed。原生执行安装 runner requirements；E2E 会为 Rust/PyO3 集成测试注入其虚拟环境包路径。

## 场景生命周期与观测

case 已直接位于 `use-cases/marketpulse-autonomy-quantification/`，移除旧 `e2e/` 外层。`verifier/context.py` 集中定义 `VerificationContext` 与 `BaseVerifier`。每个 `E2ESNNDescriptionVerifier` 依次执行 `deploy(context)`、`init(context)`、`verify(context)`。场景按工作流配置/启动、市场数据、评估决策、执行结算、交付审计、故障恢复与回放纵向组织，另有基础设施、Web 和 OTEL。原有契约校验合并到对应场景，业务 PG/Redis 数据由产生它的场景负责校验。

`otel-metrics`、`otel-tracing`、`otel-logs` 依赖同轮次的 `workflow-start,market-data,decision,execution-settlement,delivery-audit,recovery-replay`。Prometheus 按当前 E2E run 查询，精确核对 pipeline 快照时点的已提交成交订单数和成交量；Jaeger 必须包含当前 run 的生产者 span；日志检查必须匹配归属当前运行的正式镜像工作负载。真实进程统一 `OTEL_TRACES_SAMPLER=always_on`。缺少指标或 span 时明确失败。新增断言已有单测，完整业务/OTEL 验收仍需实际运行整条链路；Kubernetes 默认矩阵现已纳入业务链与 OTEL 校验，并保留 Worker/Controller 场景；定义矩阵不代表整条链路已经实际通过。

`IMAGE_SOURCE` 优先于 `IN_GFW`/`IN_CN_GFW`；未指定时探测 registry，HTTP 200/401 代表海外可用。缺失的构建输入通过 `~/mirror-pull.sh` 获取。跳板工具已支持 digest 源，校验源与 mirror 的配置 digest 以及本地 manifest 身份后绑定平台专用别名，保留原始 pin 证据。Compose 路径相对第一个组件文件解析，统一由 `runner.py` 按配置组装。

`util/report.py` 生成每轮 Markdown/JSON 并脱敏，保留最近十次完成报告，较早报告滚动归档。仍拥有存活进程的报告及其归属清单不归档；清理保留原有归属校验。

平台 API/Controller 使用项目根目录正式 Compose 服务或链接的正式 Helm chart。纵向业务验收每个组件使用一个正式镜像容器：Docker 共享 API 容器网络命名空间，Kubernetes 将 API 夹具放在平台 Pod，租户组件放在独立的共享网络 Pod，通过 Service DNS 跨 Namespace 通信。每个 run 有自己的数据、凭据和工作负载归属记录；恢复操作终止选定的真实组件并保留 WAL/数据。这里验证组件崩溃恢复，不把它称为分片或独立 Pod 级恢复。运行时已不再使用宿主机 sigbot 二进制或另外编译的 Worker Rust 镜像代替正式镜像。

使用 `--reuse-build` 前，需通过 `make build-image` 准备正式镜像、`make case-images` 准备边界镜像，通过 `make build-rust CARGO_ARGS=--all-targets` 准备集成测试二进制。仅执行 `--scenario infrastructure --render-only` 时无需部署中间件或提供凭据。Kubernetes 使用独立中间件和 Secret namespace，宿主机转发端口为 Docker 端口 + 10000，不借用 Docker 中间件；Kafka 区分内部与宿主机 verifier 监听地址。完整实际验收状态以本次新报告为准，不能沿用旧报告结论。

ARM 引擎运行规定的 amd64 broker 镜像时，case 使用 Erlang `+JMsingle true`（OTP #10355）以及 1 GiB broker 内存上限；原生 amd64 保持正常 JIT 映射。普通部署只重建本 case 拥有的资源；`--reuse-environment` 在连接数据库前校验归属。构建与镜像传输的 `--build-timeout` 和场景的 `--timeout` 分开计时。

内嵌 PyO3 调整后，`runtime,pipeline,recovery,replay,groups,otel-metrics,otel-tracing,otel-logs` 定向链已在 Docker 和 Kubernetes 上使用同一个正式镜像 digest 实际通过。详见[最新证据](../../docs/development/handover.md)；这不替代默认完整矩阵、真实登录或实盘资金验收。

平台服务 Namespace 为 `e2e-sigbot-system`，Authguard IAM 预留独立 `e2e-sigbot-authguard-system`，租户工作负载为 `e2e-sigbot-t<完整 tenant_id>`。名称由配置的 prefix 与租户身份生成，Controller 验收和业务运行使用同一约定；监控、Secret 和清理保持各自 Namespace。IAM 的正式安装入口见 [部署文档](../../docs/runbooks/deployment_CN.md#kubernetes)；当前 case 的签名身份夹具不等于已部署或验收真实 Authguard Hosted Login。旧命名下已保留的工作负载须按旧报告的归属单独清理，修改配置不会迁移现存 Pod。

`recovery-replay` 额外校验 Redis Cluster 全停、更换节点地址后的节点 ID 与数据保留；可用 `--scenario redis-recovery` 单独执行同一检查。平台复用 CloudPirates 上游 Chart，Controller 使用相同官方 Redis 镜像与统一恢复脚本。Docker 的可选 `redis-cluster` profile 使用正式六节点部署定义，与默认单实例 `redis` profile 二选一。

TimescaleDB 的验收端口转发走 Kubernetes API 的 TLS 隧道；Pod 回环地址另用密码认证，以兼容 cri-dockerd/socat 的 TLS 关闭行为。仅用例覆盖回环 HBA，外部来源仍强制数据库 TLS，正式 Chart 保留原 TLS 策略。
