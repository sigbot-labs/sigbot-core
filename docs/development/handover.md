# 开发交接与验收

[文档索引](../index_CN.md) · [架构总览](../architecture/overview_CN.md)

实现/验收快照基线为 2026-11-01，API/MCP 入口补充截至 2026-11-09。以下按日期记录执行证据与开发待办，仅证明对应源码和列明的验收范围。正式设计及能力边界由架构文档拥有；构建命令见[构建与测试](build-and-test.md)。

<a id="acceptance"></a>

## 2026-12-29：Authguard 6.2.0 与三种部署模式

按 `authguard-integrator` 契约固定官方 Chart/镜像 **6.2.0**，Rust/Python SDK 对应发布提交 `5d10a4a97fd90ace4bd940ca8cca246f331a0f25`。官方 OCI digest 为 `sha256:ae024157f2d83e2f118c055cea06d8631ad072d1989e11d9fcea06d28758d5aa`，Chart 归档 SHA-256 为 `379737daa03052d113444ca3d522587f3b33c06589fc29d377ab687b92553351`，已与重新拉取的官方归档逐字节比较一致。

模板为空的 `deploy/helm/authguard-server` wrapper 将上游映射到 `authguard.server`。base values 的 server/integration 两个开关均关闭；bundled/shared overlays 使用同一套 OIDC、SDK 和动态 Module Federation 接线。运营方的未知 issuer、hosts、信任和 Secret 引用保持为空，不作为通用模板的真实部署值。工作负载使用官方 `private_key_jwt` 与内存缓存；关闭集成时保留独立工作台设置和本地凭据登录，不初始化 IAM SDK 或加载 remote。

本轮三种模式的官方技能校验、Web 类型检查/构建、21 项 CI 辅助测试、Clippy correctness gate 和 Rust 全工作区测试通过：**231 PASS、64 ignored**。Standalone 前端检查 **6 PASS、3 项 IAM 专用检查跳过**；新增后端回归覆盖无 IAM 上下文的本地登录、环境范围及伪造租户头拒绝。

[Docker 默认完整矩阵](../../use-cases/marketpulse-autonomy-quantification/reports/20261229052721/summary.md) **13/13 PASS、38 张真实截图**，包含 OIDC、WORKLOAD SDK、业务、遥测、Redis 改址、补偿/两轮回放及 IAM/Employee Profile。使用仓库正式 Dockerfile 构建的 `authguard-6.2.0-verified` 产物；运行时 manifest 为 `sha256:d2da27dccbac6061d4257cbcd3f84e650dd106b5213707891285ece88d32af5c`，二进制 SHA-256 为 `6dc7f7ef522dac56d8affa013a35408b0d4ccfff2ee9d6cfed10515ae5ab3590`。

产品浏览器发现 Node HTTP 客户端不使用 Chromium 的 mock 域名映射，已改为浏览器内读取 runtime-config；Standalone 从首次导航前记录请求。[产品浏览器复验](../../use-cases/marketpulse-autonomy-quantification/reports/20261229061215/acceptance.md) **8 PASS、1 项 Standalone 检查跳过**；Standalone 前端另 **6 PASS、3 项 IAM 检查跳过**。Standalone 前端使用无后端的 preview，不能据此声称完整部署通过。

Kubernetes 首轮在共享节点争用下部署超时；仅将用例中两套 Redis 的持续探针周期从 5 秒调至 30 秒，保留原健康命令、凭据和启动探针。[调整后渲染](../../use-cases/marketpulse-autonomy-quantification/reports/20261229063528/summary.md)通过。随后冷部署成功，WORKLOAD 注册后的真实滚动更新暴露 verifier 将 port-forward 就绪等待固定封顶 30 秒的问题；已删除该上限，统一使用 CLI timeout。[原始失败证据](../../use-cases/marketpulse-autonomy-quantification/reports/20261229063859/infrastructure/round-1.json)保留，完整新轮次结果另行记录。

另一轮冷部署复现 Bitnami etcd 初始化未完成认证配置、原健康检查却仍通过，Controller 按原认证要求拒绝连接。用例增加原生 `etcdctl auth status` 启动探针，要求认证已启用；失败由 Kubernetes 自动重启容器，不修改发现客户端或关闭认证。[真实未认证实例的负向验证](../../use-cases/marketpulse-autonomy-quantification/reports/20261229070825/integration/etcd-auth-startup-negative.json)和[部署渲染](../../use-cases/marketpulse-autonomy-quantification/reports/20261229072304/summary.md)均通过。

后续冷部署中该认证探针正向通过；真实 Controller 发现、Workflow 配置与行情检查通过。Worker 生命周期暴露 API TLS 后端的 WebSocket relay GET 被重置为 503，而相同身份的 POST 返回 200：API Service 补齐 `kubernetes.io/wss`（明文模式为 `kubernetes.io/ws`），按 [Envoy Gateway 1.9 标准协议声明](https://gateway.envoyproxy.io/news/releases/notes/v1.9.0/)选择 HTTP/1.1 WebSocket 上游，保留 TLS/认证，不修改业务镜像或引入协议回退逻辑。修正后的三种模式再次通过技能校验。

Verifier 另在原副本数断言前复用原生 rollout 就绪等待，避免节点探针短暂抖动时抢读状态。OIDC client 配置更新使用 Helm `--no-hooks`；首次安装仍完整执行钩子，配置更新前仍检查证书准备。原失败与后续修正验证分轮保留，不将多个局部 PASS 拼为一次完整矩阵。

三种模式的渲染均通过；bundled Helm 的独立 live 验收与运营方共享 IAM onboarding 尚未完成。用例使用自建 IAM、mock 域名和生成的身份，无需生产域名或已有会话。独立 Tenant API/九组件数据库路径迁移的未完成边界见[实施方案](tenant-api-runtime-plan.md)。

## 2026-12-13：Authguard 4.0.2 升级

Authguard Chart 与官方 AuthN/AuthZ/Web 镜像升级到 **4.0.2**，`authguard-middleware` 别名保持 `enabled=false` 的独立中间件发布边界。Chart OCI digest 为 `sha256:e0e27b2c04c2572329a55718782f7752dac4b3a7d1dab87138a3f28972bf3e4d`，归档由 `helm pull oci://ghcr.io/wl4g/authguard-charts --version 4.0.2` 生成，Chart.lock 由原生 `helm dependency update` 更新。

E2E 运行时配置迁移两处结构变更：`authn.standalone.oidc` 更名为 `oidc_server`；`account_linking` 由 `strategy`/`authoritative_providers` 收敛为显式链接的 `support_providers`（默认空，E2E 仅用 standalone 密码 + 原生 OIDC，无需外链）。UI 侧 Module Federation 契约、独立菜单项、7 语言与 Shadow DOM 边界在 2.4.0 已对齐，本轮沿用。工作负载身份继续使用 OIDC client_credentials + private_key_jwt，机器 JWT 默认 600s、提前续约。

验收范围与结果以本轮 Docker/Kubernetes 完整矩阵报告为准；远端 CI、合并与发布状态以 PR 检查与 Release 产物为准。

## 2026-12-05：Authguard 2.3.7 与协议 SDK 工厂

Chart 和官方 AuthN/AuthZ/Web 镜像固定为 2.3.7，Rust/Python SDK 固定到对应发布提交 `8cbce778d9a09c584bc3ff842340758f000eaddf`。Chart OCI digest 为 `sha256:4cc812ef105f7f5220b55f53dd9668996c5390fce457325ded5a00a8d2a27da9`，归档 SHA-256 为 `d47682652c94dd1d5ad63edd880a9fbce758c43fb0f74d5ed009a99574b25895`；Chart.lock 由原生 Helm 更新生成。

Rust 适配迁到官方 `sdk::authz` 协议包，通过 `AuthguardAuthzClient` 创建 HTTP filter，保留显式的 SignedHeader/Grpc resolver 选择和请求身份传递，并拒绝同时出现 direct context 与 scope token 的请求。Python 工作负载使用官方 `AuthguardAuthnClient.for_workload_identity()`；依赖清单变化时强制重装，确保上游包版本号不变的 VCS revision 更新实际生效。所有依赖仍指向公开上游的固定提交。

独立 IAM release、默认关闭的 `authguard-middleware`、同源 HTTPS Gateway、Module Federation 和 Web 专属主题边界保持。本轮按本地独立验收要求使用 `sigbot.e2e.test`、生成的 CA/身份与 Secret；业务 GHCR 归属仍为 `sigbot-labs/{sigbot-core,sigbot-core-web,sigbot-core-charts}`，沿用已测 CI 产物晋升与本 PR dirty 清理流程。

原生 Rust 全目标构建与工作区测试通过：**222 PASS、63 ignored**，ignored 不计为通过。鉴权回归 **5/5**、Rust/Web 格式、Clippy correctness、TypeScript，以及 **22 项 CI/Chart 回归**通过；技能校验覆盖固定依赖、lock/tgz、默认关闭/启用渲染和主题仅挂载 Web。

[Docker 完整验收](../../use-cases/marketpulse-autonomy-quantification/reports/20261205044702/summary.md) **13/13 PASS、37 张真实截图**，产品浏览器另 **8/8 PASS**。该报告曾沿用旧版 OCI digest 常量，实际镜像标签与归档 SHA-256 均为 2.3.7；修正记录器后，[Web 专项复验](../../use-cases/marketpulse-autonomy-quantification/reports/20261205050018/summary.md) **1/1 PASS**，记录的 OCI digest 已与 GHCR 再次核验一致。旧报告保留。

[Kubernetes 最终完整验收](../../use-cases/marketpulse-autonomy-quantification/reports/20261205081622/summary.md) **13/13 PASS、37 张真实截图**，使用仓库原始 Helm 资源配置与完整默认矩阵。真实 PKCE、工作负载身份、管理界面联邦集成、遥测、Redis 改址、补偿及两轮冻结历史重放均通过。两套完整矩阵共保留 **74 张截图**；本轮工作负载已清理，新增 3 GiB 临时 swap 已回收，原有 2 GiB 保留，默认 Colima 节点 Ready。

[首轮 I/O 失败](../../use-cases/marketpulse-autonomy-quantification/reports/20261205050121/summary.md)、[共享 VM 资源中断](../../use-cases/marketpulse-autonomy-quantification/reports/20261205065758/summary.md)和[保护策略过早中断](../../use-cases/marketpulse-autonomy-quantification/reports/20261205074606/summary.md)的原始记录保留。最终验收在其他本地验收退出、资源稳定后重新冷部署完成。远端 CI、合并及发布状态以新 PR 的检查、持久评论和 Release 结果为准。

## 2026-12-05：Authguard 2.3.5、独立 IAM 与测试产物晋升

Authguard Chart、官方 AuthN/AuthZ/Web 镜像固定为 2.3.5；Rust/Python 官方 SDK 固定提交 `322bae21b0d9f3842e3c95ed1fe4d488cd3514e0`。Chart OCI digest 为 `sha256:bda54ce70af4810228a84558416fb3c63a74f5782116d15378978a228adb93a0`，归档 SHA-256 为 `f5c2d483e03fde537ba2ed58e631a237ddc7877fb5507016faa149ddde8ab8fb`，Chart.lock 由原生 Helm 更新生成。

业务 Chart 使用唯一的 `authguard-middleware` 入口，默认关闭。用例在默认 Colima 的独立 Namespace 内部署 `sigbot-authguard`、`sigbot` 两个 release，业务升级与 IAM 生命周期分离。真实用户通过 Authorization Code + S256 PKCE 登录；各 Workflow 使用独立 WORKLOAD Principal、公钥和官方 SDK 的 private_key_jwt。目录凭据通过 Secret/env 注入，生成的私钥仅留在 owner-only 用例运行目录。Helm 配置采用 JSON 形式的合法 YAML，确保 JWK 的 n 字段不被 YAML 1.1 解析为布尔键；IAM 滚动更新后刷新对应本地验收通道。

PR 每次更新检查精确 head 并取消旧运行，发布 amd64/arm64 dirty runtime/Web indexes 和 dirty Helm archive。合并后串行验证成功 CI 与合并树，晋升同一组已测 platform manifests，协调正式 Chart/image 版本，回拉核验后清理本 PR 的所有 dirty 版本。三个业务包属于 `ghcr.io/sigbot-labs/{sigbot-core,sigbot-core-web,sigbot-core-charts}`。

[本轮 Kubernetes 完整冷部署验收](../../use-cases/marketpulse-autonomy-quantification/reports/20261204185852/summary.md) 为 **13/13 PASS、37 张真实截图**，包括真实 PKCE、工作负载身份、管理界面联邦集成、指标/追踪/日志、Redis 全停改址、补偿和两轮重放。Collector 使用原生临时 Badger 存储，保留 100% 采样，读取原始导出 span；数据库探针按共享开发 VM 设置 30 秒预算。该轮两套 PostgreSQL 和 Jaeger 均零重启。

[本轮 Docker 完整冷部署验收](../../use-cases/marketpulse-autonomy-quantification/reports/20261204195707/summary.md) 为 **13/13 PASS、37 张真实截图**。AuthN 热更新后经实际 HTTPS Gateway 等待就绪，再使用官方 SDK 申请 token；三次独立热更新/鉴权回归均通过。产品浏览器最终复验 **8/8 PASS**，Docker/Kubernetes 合计保留 **74 张真实截图**。

工作区原生 Rust 全目标构建/测试、Rust/Web 格式、Clippy correctness、TypeScript/Vite，以及 22 项 CI/发布/Chart 回归检查通过。技能校验覆盖固定依赖/lock/tgz、默认关闭与启用渲染、主题仅挂载到 Authguard Web。远端 CI、合并与发布状态以新 PR 的实际检查和 Release 结果为准。

## 2026-12-01：租户 API 方案与远端 E2E 修复

[租户 API 实施方案](tenant-api-runtime-plan.md)明确平台/租户 API 的模块边界、Core DAO 所有权、Authguard 双向认证、短期 JWT 续约与九组件领域原子命令。该方案不代表独立 Tenant API 和九组件数据库路径迁移已经完成；Authguard 信任域及 WORKLOAD 的真实凭据来源仍待明确。平台入口已重命名为 `SigbotPlatformApiServer`，未保留旧名别名。

上一轮 CI 46315609186 的编译/单测通过，Docker 因恢复夹具的自动子网不支持静态 IP 失败，Kubernetes 因 Notifier 关闭后数据库锁尚未释放而失败。分别修正为显式配置本用例网络子网，以及等待显式 advisory unlock/关闭连接。另在本地冷部署复现 AuthN 命中 PostgreSQL 初始化临时服务的健康检查问题，改为探测容器网络地址。

本轮原生全目标构建、220 项工作区测试（另 63 ignored）、7 项 CI 辅助测试、Helm lint 与 Clippy correctness gate 通过；真实 PostgreSQL 的 Notifier 单 owner 接替/崩溃恢复连续 10 次通过。Docker 默认矩阵 `20261201114337` 为 13/13 PASS、37 张真实截图，产品浏览器另 8/8 PASS；后续 Kubernetes 专用探针配置的渲染复验 `20261201120751` 通过。

Kubernetes `20261201121003` 的平台冷启动、发现与配置三组通过；两套 Redis/pgvector 主容器零重启就绪。Worker 生命周期阶段共享 8 GiB VM 内存与 3 GiB swap 耗尽、API 握手超时，按宿主健康要求中断并强制停止本用例容器、清理用例命名空间。这轮没有完整通过，不沿用旧轮次 PASS；完整新 head 复验交由隔离 PR CI。本轮临时 1 GiB swap 已停用删除，原有 2 GiB 保留；未重启/扩容 VM，未清理其他项目。

## 2026-11-29：HTTP 运行时、标准 Redis 和双 Provider 发现

以下旧节保留当时的执行记录，不代表最新实现。Sigbot 业务 gRPC、protobuf 和独立监听已删除，Datafeed Ingest/Relay 使用同一 HTTP listener 的 POST/WebSocket；鉴权、事务与 broker 确认语义保留。
自定义 Redis 脚本及所有链接已删除；平台、Authguard、租户 Redis 对齐标准 Bitnami Redis Cluster，Controller 使用同一归档渲染租户资源。另随包提供标准 etcd Chart；Controller 通过共享 IDiscovery 的 RedisDiscovery/EtcdDiscovery 注册、续租、发现和注销。

本轮架构/实现/E2E 审查、最新验证证据和待确认设计集中在 [架构实现与 E2E 审查](architecture-implementation-e2e-review.md)。旧的完整矩阵不作为本轮改动验收证据。

最终 Docker `20261129194514`、Kubernetes `20261129195537` 默认矩阵均为 13/13 PASS，两端合计 74 张真实截图、运行镜像与二进制身份一致；产品浏览器 8/8、工作区 Rust 测试 220 PASS（另 63 ignored）、CI 辅助测试 7 PASS。临时 1 GiB swap 已回收，Docker 已清理，Kubernetes 验收环境保留。矩阵通过不代表已完成 API-only 数据库边界或同一 Run 的 Controller 全程编排闭环，这两项缺口及后续决策详见审查报告。

## 2026-11-29：API 模块与 Helm 模板收敛

删除独立 `src/api/grpc` crate、workspace/lock 引用，将现有 Datafeed 内部 RPC 的 Provider、处理和测试归到 `sigbot-http` 的 `internal/`，保留实际在用的鉴权、事务和 relay 协议。
删除旧 Ingress 模板与 values，API 模板统一为 `templates/api/{config,bootstrap,storage,workload,network,gateway}/`，使用 `http-*` 与 `a2a-*` 文件名；Deployment、Service、HTTPRoute、GatewayClass、EnvoyProxy 和 Gateway 按资源种类拆分。
HTTP/A2A 使用独立受保护路由，discovery 保持公开；A2A 路由不再依赖 HTTP API 开关。三种 HTTP/A2A 启用组合与 global/aliyun 渲染均通过。

Redis assets 是 Controller 恢复程序的符号链接，平台 CloudPirates/官方 Redis 的地址变更恢复确实依赖它，因此保留。Authguard 独立使用 Bitnami Redis；旧短镜像标签已不可拉取，固定到公开归档 `bitnamilegacy/redis-cluster:7.0.14-debian-11-r3`，实际镜像命令核对版本仍为 7.0.14。
CI 46245226087 的完整构建与单测已通过，在镜像准备时因旧 Docker CLI 不支持 `image inspect --platform` 失败。现统一按 CLI 能力选择该参数并保留架构校验，镜像准备已越过该故障点；本地后续 mock 镜像构建遇到网络超时，未宣称其全流程通过。

验证：HTTP API/主程序 all-targets 类型检查通过；HTTP/API 测试 6 PASS、2 个外部依赖测试保持忽略；CI 辅助测试 9 PASS，格式与部署渲染通过。本机原生编译显式使用已安装的 Xcode SDK，未写入仓库编译器配置。
本节不将此前 2.3.2 完整 E2E 结果冒充本次代码的重跑；更新后的 PR CI 将重新构建并执行两种完整矩阵。

## 2026-11-29：Authguard 2.3.2 与个人菜单 MF

Chart、官方 AuthN/AuthZ/Web 镜像及原生 Chart.lock 已固定为 2.3.2；延续默认随业务 Helm 部署和 E2E mock 域名。
个人菜单组合官方 LanguageMenuItem、ThemeMenuItem、AccessManagementMenuItem、ApiTokenMenuItem、SignOutMenuItem，Host 拥有头像/容器、Paper/Live、导航与会话清理。
菜单使用隔离的 constructed stylesheet，保持中文 | EN、图标主题和 240px；首次菜单/页面激活前不加载 remote。

Host 构建、8 项真实网关产品浏览器检查和 9 项 CI 辅助检查通过；上游标准 scenario 32 的 23 项检查通过（生产 ESM 与浏览器、显式 HTTP API 夹具）。
[最终 Docker 默认矩阵](../../use-cases/marketpulse-autonomy-quantification/reports/20261129073908/summary.md) **12/12 组、37 项通过**，含 37 张截图。
[最终 Kubernetes 默认矩阵](../../use-cases/marketpulse-autonomy-quantification/reports/20261129074854/summary.md) **12/12 组、39 项通过**；两端共 74 张截图，镜像平台 manifest 身份一致。
[完整验收、图集和产物来源](../../use-cases/marketpulse-autonomy-quantification/reports/20261129074854/acceptance.md)记录了离线退出失败/重试、等待状态和成功后的 Cookie/API 拒绝验证。
最初 Docker UI 失败保留在 20261129072727；修复菜单样式后，20261129073719 专项及上述最终完整矩阵通过，未改写原始失败记录。

CI 将产品浏览器检查安排到真实 Docker Gateway 启动之后，并在 Kubernetes 前执行有所有权校验的 Docker 清理；域名和端口从用例配置派生。
Docker 已停止、卷保留；Kubernetes 平台与主链保留。临时 swap 共 1 GiB 已全部回收；原有 2 GiB 与 fstab 保持，节点 Ready、无 MemoryPressure。
上游采用未修改的正式镜像；本节记录本地验收，远端 CI 与发布状态以 PR 检查和 Release 产物为准。

## 2026-11-29：Authguard 2.3.1 配置升级，实际镜像联调待跳板恢复

[本轮验收范围与阻塞](../../use-cases/marketpulse-autonomy-quantification/reports/20261129010551/acceptance.md)：
官方 OCI Chart、AuthN/AuthZ/Web 镜像目录和 E2E 来源记录已固定为 2.3.1，原生 Chart.lock 已更新；旧 2.3.0 tgz 移除。
沿用统一 Envoy/MF UI、默认随平台部署和可复现的 mock 域名；2.3.1 的 React 契约仍为 19.3.0。
Host 构建、8 项产品浏览器检查及双镜像源/中间件启停渲染通过。
与 v2.3.1 完全一致的上游 Web/use-case Git 树通过标准 scenario 32 的 16 项检查，使用生产 ESM 与真实浏览器、显式 HTTP API 夹具。

官方镜像 manifest 已核对，尚未拉取。必需的 mirror-pull.sh 跳板 root@47.84.96.66:22 持续 SSH banner 超时，已请求恢复 SSH 或提供授权跳板地址。
Docker/Kubernetes 的 2.3.1 真实后端矩阵尚未执行，不沿用旧版本 PASS。为串行验收已通过标准 runner 清理本用例旧 Kubernetes 命名空间；Docker 停止、卷保留。
未增加临时 swap、未删除正式命名镜像；其余共享项目的身份/配置对比见报告。

## 2026-11-28：Authguard 2.3.0 Module Federation 候选集成

[候选验收与正式发布阻塞](../../use-cases/marketpulse-autonomy-quantification/reports/20261128041030/acceptance.md)：
Host 已使用 ESM remote、React 19.3.0 单例、Shadow DOM 管理区域及同一 Header；旧 iframe、postMessage 和覆盖式 Web 源码镜像已移除。
个人菜单宽 240px，两种语言均显示 中文 | EN，主题仅显示图标；白名单查询参数适配 AuthN 的无 hash 回跳。
Sigbot 产品浏览器测试 8 PASS，CI 辅助测试 9 PASS，双源部署渲染通过。

真实 Docker/Kubernetes 默认业务部分分别 36/38 项通过；修复构建的 MF 专项两端通过，包含四页、返回/历史、窄屏、会话恢复和真实 Web 故障恢复。
这些结果不能记为发布原版 2.3.0 完整通过：原版远端 PolicyPage 有旧集合残留，真实 API 2 行而 UI 3 行。
Authguard 源库已按要求完成最小请求代际/集合切换修复，仅一个生产页面与两个 E2E 文件变更。
标准 scenario 32 的新增回归在旧源码上复现 undefined 残留行，修复后 12 项检查通过（真实生产 ESM 与浏览器，HTTP API 为显式夹具）；未提交、未发布。
正式默认仍指向发布原版，待上游发布修复版本后升级。

authguard-web 与 charts/authguard 已公开，GHCR 匿名接口均返回 200；官方 OCI 2.3.0 Chart 拉取成功，内容 SHA-256 与 Release 附件相同。
Helm 已原生生成 Chart.lock；使用现有官方仓库索引缓存绕过 Prometheus 索引下载超时，未修改仓库地址或其他依赖版本。
[更新锁文件后的基础设施渲染复验](../../use-cases/marketpulse-autonomy-quantification/reports/20261128123656/summary.md)通过。
后端 authguard 匿名接口 200；其跳板磁盘满已通过流式 registry 复制绕过，没有删除命名镜像。
Docker 停止、卷保留，Kubernetes 候选环境保留；新增 1.5 GiB swap 已回收，旧 2 GiB 保留。

## 2026-11-25：统一壳层、嵌入式 IAM 与量化科技风

[最终验收与 62 张真实截图](../../use-cases/marketpulse-autonomy-quantification/reports/20261125071202/acceptance.md)：
Docker 完整默认矩阵 **12/12 组、37 项 PASS**，最终页面另经 Docker UI 复验；
Kubernetes 最终重建后的完整默认矩阵 **12/12 组、39 项 PASS**。两端最终 UI 镜像与运行二进制身份已核对。

原 web-full 合入唯一 web；每套均为全新会话、同一标签页，经真实 Envoy 访问业务、登录与 IAM。
IAM / 账户安全嵌入 Sigbot 壳层，去掉重复顶栏、侧栏及 Token 长输入栏；
Paper/Live 第一项、ZH/EN、Light/Dark、Access Management 与掩码管理凭据统一到个人菜单。
深色量化主画布与浅色主题统一，缺少估值时保持真实空态。
IAM 角色逐项匹配真实 API；展示补丁排除旧资源残留和过期响应。
身份查询独立于语言/交易模式，切换语言后保持已登录展示；已加入真实 UI 断言。

协调 sigbot-authguard-web 镜像使用固定公开上游、展示集成哈希及共享设计变量；
Makefile、CI 发布、Chart 打包和图集/来源归档同步。前端产品测试 **5 PASS**、CI 辅助检查 **9 PASS**，
两前端构建、格式、双源部署渲染与 Chart 打包通过。用例 tests 目录删除，不为 E2E 验证器/辅助代码编写单元测试。

中途缩容误判了用例数据库的临时卷，清空了验收数据；空库 UI 失败记录保留。
之后完整重建并运行 Kubernetes，最终结果采用该次真实业务事实和 UI 验收，未改写中间失败。

Docker 停止、卷保留；Kubernetes 平台与主链保留。仅使用既有默认 Colima，
本轮新增 1 GiB + 512 MiB 临时 swap 已回收，原有 2 GiB 保留，未修改 fstab。
共享 VM 的换页、I/O 等待和既有故障 Pod 重启差异如实归档；其他项目控制器/PVC 身份与配置、
41 个 Pod UID 保持。最终节点 Ready，三个 Pressure 条件均为 False。

## 2026-11-25：同源 Sigbot 业务 UI、运行模式与个人设置

[完整默认矩阵与业务截图](../../use-cases/marketpulse-autonomy-quantification/reports/20261125032123/acceptance.md)：
Docker **13/13 组（38 项）**、Kubernetes **13/13 组（40 项）**，两套均为修复后一次完整运行，
使用相同运行/Web 镜像和二进制，保留 **74 张真实浏览器截图**。

浏览器从 Sigbot 工作台经同源 Envoy 登录，实测实际成交计数、入库行情/新闻、连接创建刷新、
主链 Workflow 事件/trace、通知已读、Worker 查询、五节点保存重开及启停请求；
IAM 在同源新标签页打开，退出后业务 API 拒绝访问。UI 不再绕过 Gateway 或仅以空页面导航计通过。
补齐领域拥有的工作台 HTTP 查询；追加 20261125000000 已读回执迁移，原基线不改写，
按用户隔离已读且重复确认幂等；SQLite UUID 文本适配同步修正。

右上角第一项 Paper/Live，默认 Paper，Live 确认及 Header 区别配色持续显示；
客户端选项进入启动请求并在服务端事务内校验，活跃 Run 保持冻结模式。
ZH/EN、白天/暗夜、刷新保留、环境往返及存储异常下指示/请求一致性均实测。
密码登录用例关闭可选钱包登录，浏览器 DNS 限于本 case；上游背景 Reown 请求阻断并单独记录。

Rust **218 PASS / 61 ignored**、Python **19 PASS**、前端 Playwright **5 PASS**，
Clippy correctness、格式/类型、结构及双镜像源部署渲染通过。
交易使用正式 Paper；Live 只验视图/模式保护，未受理 Live 交易 Run；财务空态与其他架构边界见报告。
Docker 停止且卷保留，Kubernetes 保留；新增 1 GiB 临时 swap 已回收、原有 2 GiB 未持久配置。
共享项目身份及配置保持，已有故障的重启差异如实归档，节点无资源 Pressure。

## 2026-11-22：Authguard 真实中间件与可复现完整矩阵

[完整验收、架构对应范围和资源记录](../../use-cases/marketpulse-autonomy-quantification/reports/20261122091807/acceptance.md)：
Docker **13/13 组（38 项）**、Kubernetes **13/13 组（40 项）**，各来自修复后一次完整默认矩阵运行。
使用同一新构建的正式镜像与二进制，保留 **38 张真实浏览器截图**。

Authguard 默认随业务 Helm 作为独立中间件部署，AuthN/AuthZ/Web、专用 PostgreSQL/Redis 及 Envoy 均真实运行。
登录、业务主题和账号菜单 Access Management 的 IAM Principal/Policy 页面已实测；
内部 Datafeed 使用实际 AuthZ Check 签发的工作流范围凭据。
runner 自动生成 mock 域名、证书、用户及授权，无需生产域名、既有会话或相邻仓库。
Authguard Web 镜像不可获取时，从公开上游固定提交及原始 Dockerfile/lockfile 构建并保留来源证据。

两套主链各完成两笔正式 Paper 成交及执行入账，两次隔离历史回放经济结果相同且重启幂等。
外部社交、行情/政策与模型 API 明确 mock；实盘、付费支线及其他架构待办见完整报告。
修复 Redis 夹具 CPU 调度余量、Gateway/API 冷启动等待，以及有界 Jaeger 的观测时序。
OTEL s55–s57 紧接主链核验，原断言和严格结构门禁保留；早期失败/中断不计通过。
Rust **217 PASS / 61 ignored**、Python **19 PASS**、Web Playwright **2 PASS**，
最终 Clippy correctness、格式/类型与双镜像源部署渲染通过。

Docker 停止且卷保留，Kubernetes 保留验收；仅复用默认 Colima。
本轮新增 1 GiB 临时 swap 已安全回收，既有 2 GiB 随环境保留且未写入 fstab。
共享项目 26 个控制器、6 个 PVC、41 个 Pod 的身份及配置保持；已有故障的重启差异如实记录。
节点无 Memory/Disk/PID Pressure，原始资源采样与最终状态一并归档。

## 2026-11-21：完整默认矩阵重新实测

[本轮验收与架构对应范围](../../use-cases/marketpulse-autonomy-quantification/reports/20261121054352/acceptance.md)：
Docker **12/12 组（36 项）**、Kubernetes **12/12 组（38 项）**，分别来自一次完整默认矩阵运行。
两套使用同一正式镜像及 Sigbot 二进制 SHA-256；本轮复用已有构建，原生集成测试执行前检查新鲜度。
每套主链实际完成两笔成交和 Wallet 入账；各自两次隔离历史回放经济结果一致、重启不重复入账。
Controller/CNI、Redis 冷恢复、MQTT 补放、补偿、交付审计与全部 OTEL 检查通过，保留 18 张真实浏览器截图。

修复正式 Compose 的 EMQX 健康检查：CLI 探针实测超过 5 秒，繁忙时也超过 15 秒；
改用上游 Chart 相同的本地 `/status` HTTP 探针，实测约 0.16 秒，仍保留真实 MQTT 验证。
两次准备阶段诊断中断保留，不计通过；修复后重新完整执行 Docker，再完整执行 Kubernetes。
构建文档同步修正 20 GiB target 守卫和当前矩阵说明，CI 辅助测试 9/9 通过。

仅使用现有默认 Colima，Docker 工作负载停止、卷保留，Kubernetes 平台与主链保留。
临时补偿、回放及 Redis 夹具已停止或清理，日志和持续资源采样保留。
VM 的临时 2 GiB swap 随验收环境保留，未写入 fstab；安全回收条件及命令见本轮验收记录。
其他项目 29 个控制器、6 个 PVC、45 个 Pod 身份保持；原有 Authguard 故障继续存在，
部分既有容器重启计数增加，具体差异见报告，不能表述为共享集群全部健康或零重启。
节点无 Memory/Disk/PID Pressure。

真实 Authguard 登录专项 `web-full` 缺少浏览器会话，未执行；默认 Web 场景通过不等同于认证保存、启动验收。
主链使用正式组件验收夹具，外部社交源和 LLM 明确模拟，不宣称实盘资金、生产 RAG 质量、
九组件全部由客户 Workflow 调度、全部组件数据库访问迁移或 Agentvault 支付 SDK 已验收。

## 2026-11-17：标准 Chart、三库分离与纵向场景最终验收

[最终验收与逐项证据](../../use-cases/marketpulse-autonomy-quantification/reports/20261116161635/acceptance.md)：
Docker **12/12 组（36 项）**、Kubernetes **12/12 组（38 项）**，均为最终代码的一次完整默认矩阵运行。
原有 35/37 项断言逐项保留，新增两种 backend 的 Redis Cluster 冷恢复；报告时间使用 UTC。
两套运行镜像及 Sigbot 二进制 SHA-256 一致，正式镜像为 `dirty-e2e-official-redis-20261116`。

普通 PostgreSQL、TimescaleDB、pgvector 分别部署、使用独立凭据和卷。实际查询版本为业务 PG 18.7 /
pgcrypto 1.4、Timescale PG 18.6 / timescaledb 2.32.0、pgvector PG 18.7 / vector 0.8.7。
普通业务库使用 Bitnami 标准 Chart/镜像；Timescale 使用其上游 Chart/官方镜像；pgvector 使用独立
PostgreSQL Chart 实例与官方 pgvector 镜像。两个扩展分别加载根 migration 的 `init.timescaledb.sql`、
`init.vector.sql`；SQLite 校验内建 JSON、启用外键，不加载动态插件。

中间件未修改的上游 tgz 直接位于正式 `charts/`，应用模板统一按 `api/` 的配置/初始化/存储/工作负载/网络/Gateway 层及独立 `controller/` 分域。
九类租户组件由动态运行链拥有，不在静态 Chart 中定义。Case 顶层 config、测试目录、mock-common、
镜像重复定义、项目 Helm 副本及指定 Python 安装/迁移入口已删除；三个 mock 各自拥有 source、
Dockerfile、Compose、Helm。镜像矩阵唯一入口为 `util/images.py`，用例复用正式 Helm/Compose。

场景按工作流配置/启动、市场数据、决策、交易结算、交付审计、恢复回放纵向组织，保留 infra/web/otel。
PyO3 夹具改为逐条消费唯一验收新闻，主链必须两笔结算后进入回放；两次隔离回放经济结果、时钟步数一致，
重启不重复入账。临时补偿/回放工作负载在成功或失败后停止并保存日志，主链 run_id 不受夹具污染。

Redis 使用 CloudPirates 0.38.2 与官方 Redis 镜像。正式 Docker 六节点、平台 Chart、Controller 六节点
均实测全停、地址变化后的节点 ID 与数据保留；统一恢复程序不清空集群状态。完整矩阵包含真实 Controller
创建/更新/恢复/停止与 CNI：Datafeed 可访问外部源，Strategy 被阻断，DB/MQTT/API 保持可达。
Rust 配置/迁移、workspace 测试目标编译、Clippy correctness、CI 工具、Python 格式/引用与 Web 类型检查通过；
双镜像源渲染、正式 Chart lint/打包、Promtool 配置语法检查通过。上游 Pod 自动发现保留，Grafana 数据源
端口及 UID 与仪表盘匹配。

只使用现有 `colima`（4 CPU / 8 GiB），未创建或启动其他 VM。Docker 容器已停止、卷保留；Kubernetes
平台和主链保留，可用 `k9s --context colima` 查看。原有其他项目 29 个控制器、6 个 PVC 身份保持且就绪，
节点无 Memory/Disk/PID Pressure；Flowgent pgvector-0 的重启计数相对昨日基线增加 7，最近一次为
16:01 UTC 的 1 秒 liveness 探针超时，退出码 0，当前 Ready；未修改其配置，详见共享集群核对记录。

真实 Authguard Hosted Login `web-full` 未执行；IAM namespace 保留不代表登录验收。Case 关闭 Grafana
实际部署以控制共享节点资源，正式默认开启，其配置经过渲染校验。MinIO 使用已核验官方二进制的本地载体
回退，不冒充官方 registry 镜像。主链九类组件使用正式镜像的验收夹具；Controller 动态 Pod 生命周期/CNI
另验收 Datafeed/Strategy，不宣称九组件客户工作流调度、实盘资金或跨所成交已验收。旧失败与诊断均保留。

## 2026-11-16：正式中间件复用与独立 Mock API

删除用例内重复的 PostgreSQL、Redis、EMQX、MinIO、Jaeger、Prometheus 部署目录，以及
历史 PostgreSQL/Web 副本。六种产品中间件只由正式 Helm/Compose 定义，默认全部启用；
可关闭部署并配置外部连接。Case 仅覆盖身份、端口、镜像及资源，Kafka 保留为外部系统。
Helm 的 PostgreSQL/Redis 使用 StatefulSet；用例 Redis 显式选择受限资源的 standalone，
正式默认仍保留六节点集群。Compose 默认配置先于私有 env-file 加载，支持 profiles 开关。

Mock 统一为 `mock-openai-api`、`mock-twitter-api`、`mock-truthsocial-api`，每项均有
`app/`、Dockerfile、Compose、Helm；`mock-common` 共享社交协议夹具和 Helm 工作负载，
避免复制协议状态机。迁移仍由原生 `sigbot migrate` 执行，Chart 和根 migration 不再有
Python 执行入口；PostgreSQL 扩展 SQL 与 SQLite 能力约束见下一节。

[本轮完整验收与逐项证据](../../use-cases/marketpulse-autonomy-quantification/reports/20261115173721/acceptance.md)：
Docker 全部 35 项、Kubernetes 全部 37 项均有通过记录。首轮完整运行分别 33/35、34/37，
修正夹具后定向复验全部通过，原始失败记录保留。覆盖真实 Controller 生命周期/CNI、
业务链、恢复、回放、补偿、交付、Web、OTEL。原生迁移回归 6 项、case 回归 44 项、
安装测试 3 项、CI 检查 9 项通过；Rust 格式/Clippy correctness、全 workspace 测试目标
编译通过。运行镜像已实际重建为 `dirty-e2e-middleware-20261116`，三个 Mock 镜像已重建。

使用唯一现有默认 Colima VM，未新建/启动其他 VM。Kubelet 曾在磁盘超过 85% 后自动
回收未使用镜像；仅手动回收 6.6 GB 旧构建缓存，保留正式命名镜像和业务卷，恢复镜像后
磁盘约 78%。Docker 容器停止、数据保留；Kubernetes 平台及主链环境保留，16 个 Case Pod
全部就绪。其他项目 29 个控制器和 6 个 PVC 核对正常，节点无资源 Pressure。
真实 Authguard Hosted Login `web-full` 不在默认矩阵中，本轮未执行。

## 2026-11-15：迁移与正式部署职责归位

PostgreSQL 扩展安装统一归 `migration/20261031000000/postgres/init.extensions.sql`，Chart
打包同一 SQL，Compose 直接引用；case 的中间件 Values 不再保存 SQL 副本。
SQLite 使用内置 JSON，并在应用每个连接启用外键；不开放动态扩展加载。

已删除 Chart 的 Python 安装入口和根目录迁移脚本。生产迁移由 `sigbot migrate --config ...`
执行，共用 Core 的 `MigrationPlan` 与 SQLx 事务、版本锁和兼容原有 SHA-256 的迁移账本；
普通服务启动只检查就绪状态。Helm/Compose/Controller 已改为该命令，租户迁移 Job 使用
`--extensions`。正式部署文档采用标准 Secret bootstrap shell 和两个 Helm release。
安装与迁移测试编排集中在 use-case，唯一 E2E 入口仍为 `runner.py`。

实际通过：6 项迁移回归、3 项安装编排测试、43 项 case 回归、9 项 CI 检查，Core/
Controller/Cmd Clippy correctness 与格式检查通过。
[5 项定向 E2E](../../use-cases/marketpulse-autonomy-quantification/reports/20261115151315/summary.md)
覆盖结构、schema、数据库、Helm 渲染、真实 TimescaleDB/pgvector；隔离 Kubernetes 数据库
实际执行原生命令 `--extensions` 两次、从空库初始化全部表，并验证分桶与向量距离。
报告保留迁移二进制 SHA-256，夹具已清理，主用例数据库保持原状。
本轮未重建发布镜像或重跑完整业务矩阵；使用现有全局单 Colima VM。

## 2026-11-15：统一使用全局单 VM

用户已销毁独立 `sigbot-e2e` VM。本机验收统一使用现有默认 Colima VM（4 CPU / 8 GiB），
Docker 和 Kubernetes context 均为 `colima`，禁止另建或启动测试 VM。已删除 case 内指向
旧 VM 的 kubeconfig；本轮直接复用现有节点及此前验收的同一 Sigbot 二进制。

[单 VM 验收汇总](../../use-cases/marketpulse-autonomy-quantification/reports/20261115061856/acceptance.md)：
完整执行 Kubernetes 默认 37 项，首轮 36/37；唯一失败为真实 Hyperliquid snapshot 超时。
随后不改源码、二进制、超时或断言，复验 Datafeed 的全部 6 项真实契约通过。因此 37 个场景
均有通过证据，原始失败和独立复验报告均保留。Controller 生命周期、真实 CNI、pipeline、
恢复、回放、补偿、交付、Web 和 OTEL 已在默认集群实际通过。

平台和主链 Pod 保留在 `e2e-sigbot-system` 与 `e2e-sigbot-t<tenant_id>`，可直接使用
`k9s --context colima` 查看；已收集日志并停止回放、补偿子工作负载以释放共享节点资源。
前后核对其他项目/系统的 29 个控制器、6 个 PVC、45 个 Pod，归属和身份保持一致，容器
无新增重启，控制器全部就绪，节点无 MemoryPressure/DiskPressure/PIDPressure。
现有 VM 中启用了临时 2 GiB swap（未写入 fstab）；最终约 1.1 GiB 可用内存、0.9 GiB
swap 在用，随验收环境保留，停止 case 工作负载并确认足够内存后再回收。
真实 Authguard 登录专项 `web-full` 仍未执行；此前 Docker 35/35 属于上一轮证据。

## 2026-11-15：部署职责清理与完整矩阵验收

按补充要求删除 `src/adapters/`、根目录 `util/images.py`、`deploy/mirror-pull-digest.patch`
及 Chart 内 `tests/`。内部 RPC 的唯一 Protobuf 契约与传输合并到
`src/core/src/transport/` 和 `src/core/proto/`，API 与 Datafeed 共用，不再提供独立客户端 SDK。
镜像 Catalog、Helm/Bootstrap 验证归 `use-cases/marketpulse-autonomy-quantification/deploy/`，
Makefile/CI 调用同一 case 入口。

本轮修复了构建的 NO_PROXY 透传、宿主 broker 契约误用容器内地址、以及构造回放/组合配置时
污染主运行 run_id 的问题；业务断言保持完整。原生全 Workspace 测试目标编译和 Clippy
correctness 门禁通过。macOS 原生编译显式选择 Xcode 的有效 SDK，避免系统另一版本 SDK
的 linker 架构错误。

[Docker 完整默认矩阵](../../use-cases/marketpulse-autonomy-quantification/reports/20261114193203/docker-20261114183239/summary.md)
已实际通过 35/35，包含 runtime、pipeline、recovery、replay、groups、logs、Web 和三项 OTEL。
首轮失败及诊断仍保留；完整重跑全部通过。

共享 Colima 原为 2 CPU / 4 GiB，已有其他项目请求 92% 可调度内存；旧
`sigbot-marketpulse-e2e` 已在归属校验且无 PVC 后移除。Kubernetes 完整矩阵改用独立
`sigbot-e2e` Colima profile（2 CPU / 6 GiB），context 为 `colima-sigbot-e2e`；镜像通过
缓存传输复用 Docker 验收同一二进制。共享实例未重启，当前默认 context 保持原值。
[Kubernetes 完整默认矩阵](../../use-cases/marketpulse-autonomy-quantification/reports/20261114193203/summary.md)
已实际通过 37/37；[双后端汇总](../../use-cases/marketpulse-autonomy-quantification/reports/20261114193203/acceptance.md)
记录二进制一致性及环境。Controller 实际验证创建/更新/恢复/停止与归属拒绝，真实 CNI
验证 Datafeed 可访问外部源而 Strategy 被阻断，同时 DB/MQTT/内部 API 可达。修复了
Worker schema 注入遗漏、Logger 原生测试端点和跨运行夹具身份、测试目标精确依赖复用，
以及 Kafka 跨 Namespace advertised listener。两后端共 72/72 默认场景实际通过。
当时 Kubernetes 环境按默认保留（独立 VM 后由用户销毁，当前环境见上节），Docker 工作负载已停止以释放宿主资源；原共享 Colima
未重启，其本轮临时 swap 和空 Sigbot Namespace 已回收。真实 Authguard Hosted Login
的独立 `web-full` 门禁不在默认矩阵中，本轮未执行。

## 2026-11-14：Strategy Pod 网络策略与 Namespace 分层

Strategy 延续内嵌 PyO3 与 RestrictedPython 能力策略；本轮补齐
`services.component.strategy.policy.network` 的 typed 配置、校验、环境覆盖和 Controller
接线。默认 `none`，支持 CIDR allowlist/denylist；运行时 DNS、租户中间件和配置的平台
API 使用独立规则。Workflow 不得覆盖策略，策略变更进入规格哈希，NetworkPolicy 必须
先于 Deployment 应用。容器 `RuntimeDefault` 与已移除的自定义 syscall 沙箱分开描述。

正式 Namespace 为 `sigbot-system`、`sigbot-authguard-system`、`sigbot-t<完整租户 UUID>`；
E2E 对应增加 `e2e-`。Controller 校验租户 Namespace，平台与租户 API 通信使用 FQDN 和
明确 namespace selector。Case 将 API 与租户运行 Pod 拆开，调整 Secret、监控及归属
清理。当时的 Python 安装入口先 Bootstrap，再把 Authguard 和应用作为独立 release 安装
（该入口现已删除；正式部署使用标准 Bootstrap shell 与 Helm 命令，验证归 use-case）；Chart 只向声明的租户 Namespace 授予 Worker
Role，不授予平台写权限或 ClusterRole。租户运行时 Secret/ConfigMap/PVC 仍独立预置。

本轮实际通过：14 项配置、15 项 Controller、9 项内嵌执行、42 项 case Python 回归、
3 项安装入口测试；安装入口双 Chart dry-run、Helm lint、双镜像源渲染及
[structure/schema/deployment 报告](../../use-cases/marketpulse-autonomy-quantification/reports/20261114092743/summary.md)
通过。Rust/Python 格式检查及 Controller `clippy::correctness` 门禁通过；仓库已有的
Clippy warning 保留。未重跑真实 Kubernetes Worker 生命周期、CNI 连通性拒绝、完整业务矩阵或真实
Authguard Hosted Login；旧 Namespace 下保留的 Pod 未迁移，历史业务链证据不能当作
本轮新 Namespace 和网络策略的集群验收。

## 2026-11-13：按确认收敛为内嵌 PyO3

当前 Strategy 服务直接通过 PyO3 执行 Python 回调，不再启动 `sigbot-strategy-worker` 子进程，也不为策略代码另建容器。已移除 Landlock/seccomp 依赖和 E2E 强制探测、旧 worker 路径配置与构建安装步骤；保留既有 Strategy 组件的正式容器/Pod 部署、SDK 回调、状态草稿及 Effects 事务语义。

宿主使用 RestrictedPython 提供 builtins/import 能力白名单，策略只处理消息输入和受控计算；外部数据经 Datafeed source/provider 接入。禁止普通策略代码直接使用网络/文件/进程/环境、动态执行及反射。该语言策略面向审核过的代码，不声称提供 EVM 或恶意 Native Code 的强安全隔离；详细契约已同步中英文 Strategy、Datafeed 与架构总览。

新证据：9 项内嵌执行测试、10 项配置测试、47 项 Python 回归通过；真实 PostgreSQL 上 2 项 Effects 事务检查和 3 项消息路由检查通过。正式镜像已构建，固定 digest 为 `ghcr.io/wl4g/sigbot@sha256:395d89d8a73a166f3b74819da66ab69e3719e70ccd5fecc22a3c8d12d535797e`。

[Docker 本轮报告](../../use-cases/marketpulse-autonomy-quantification/reports/20261113071933/summary.md) 与 [Kubernetes 本轮报告](../../use-cases/marketpulse-autonomy-quantification/reports/20261113072320/summary.md) 的 runtime、pipeline、recovery、replay、groups、otel-metrics、otel-tracing、otel-logs 均实际通过。精确成交指标与 SQL 事实一致；策略输入使用真实消息链，恢复/回放/补偿保留原业务断言。补偿夹具补齐 API 所需运行快照；复用环境时按本次工作负载重载 Prometheus；Jaeger 使用有界内存与本次运行的独立 trace，避免历史固定 trace 堆积导致 OOM。Kubernetes 验收工作负载保留，Docker 业务工作负载已停止以控制宿主资源。

上述是定向业务链的 8 项验收，并非 Docker 35/Kubernetes 37 项默认矩阵全部重跑，也不代表真实 Authguard 登录、实盘资金或 SMTP/Telegram/Sheets 验收。下节旧 worker 的内核能力阻塞属于历史记录，不能继续作为当前 PyO3 方案的环境前提。

## 2026-11-13：use-cases 通用结构复核

本轮按确认的范围完成唯一 case 的结构调整：组件横向部署、正式 Sigbot 部署文件链接、夹具归属迁移、通用 util 白名单，以及 38 个场景类的 deploy/init/verify 生命周期。保留既有 CLI 场景名与业务断言；业务数据校验仍由对应纵向场景负责。runtime/replay/groups 使用正式 SIGBOT_IMAGE 的隔离工作负载，Kubernetes 默认矩阵纳入业务链及 OTEL，但矩阵定义不代表完整验收通过。

实际新证据：

- [Docker 六项验收](../../use-cases/marketpulse-autonomy-quantification/reports/20261112223526/summary.md)：infra、database、redis、health、history、web 全部通过。
- [Kubernetes 七项验收](../../use-cases/marketpulse-autonomy-quantification/reports/20261112222833/summary.md)：额外包括真实 MQTT ACL、同 Pod 重启后的持久会话恢复；七项全部通过。Redis 单节点/三主集群、TimescaleDB/pgvector 及历史查询均使用该后端自己的资源，临时夹具已清理。
- Python 回归 49 项、成交指标 Rust 定向单测 1 项通过；结构/schema/双镜像源 Helm 渲染两轮通过。正式项目镜像已实际构建，两个后端的 API/Controller 和独立中间件已运行。修复了正式 Helm 的只读迁移临时卷、过时 Controller 环境变量路径，以及 case 的端口转发恢复与 Docker VM 夹具挂载。

**旧 worker 方案的历史阻塞（现已解除）。** 当时 Mac Colima 的 ARM VM 通过转译运行 amd64 镜像时，close_range、Landlock ABI 探测返回 ENOSYS，正式策略 Worker 拒绝启动安全沙箱。[Docker 阻塞报告](../../use-cases/marketpulse-autonomy-quantification/reports/20261112223711/summary.md)、[Kubernetes 阻塞报告](../../use-cases/marketpulse-autonomy-quantification/reports/20261112223712/summary.md) 均保留实际 `strategy-sandbox.json`。该方案当时要求支持 Landlock V3/seccomp 的 amd64 Linux 环境；此要求已随内嵌 PyO3 调整取消。指标已改为精确核对业务事实并拒绝缺失值，日志读取包含重启前容器证据；这些变更的最新定向链路验收见上节。

缺失镜像继续通过指定跳板工具获取。使用宿主已有的跳板工具，支持固定 digest、平台校验和避免跳板机展开大镜像；仓库不再维护其本机补丁。MinIO 公共镜像不可达时，使用已校验官方二进制构建本地载体，并明确记录来源。处理跳板机空间时曾误删四个命名镜像引用，已逐一恢复其原始 digest；原有服务没有停止。

## 2026-11-10：首个完整用例源码审查

本次沿 HTTP → Controller → 九组件 → 订单执行 → 账本/通知/导出检查文档、领域
Handler/Repository、迁移、启动入口、部署及 Verifier。这是架构接线审查与定向实际验证，
不代表所有源文件逐行审计或所有外部服务验收。按用户补充，目标为 API Server 独占数据库连接，
组件热路径走 MQTT，同步操作走内部 gRPC；既有 Provider SPI、领域目录和启动骨架保留。

**当前没有跑通完整用例。** 已通过“HTTP 新建配置/启动 Run → Datafeed 内部 gRPC
原子入库 → Outbox 确认/回滚”；不能将其余组件仍然直连 PG 的实现按目标架构计为完成。

| 优先级/领域 | 当前事实与缺口 | 源码依据/本次处理 |
| --- | --- | --- |
| P0 HTTP 生命周期 | 原路由仅有 CRUD，Web 启停缺 env | 已接入 `POST /api/v1/workflows/{id}/{start,stop}?env=...`，返回 202/run_id；复用原事务并更新 OpenAPI/Web |
| P0 九组件图 | WorkflowDeployment 漏掉 logger，九类节点不能保存 | 已修复并增加九类型回归测试 |
| P0 数据库边界 | Controller、Evaluator、Strategy、Order、Wallet、Notifier、Exporter、Logger、Backtest 和 Datafeed Query 仍经 Core Handler 连接 PG | `src/core/src/modules/*/handler/`；只完成 Datafeed ingress/relay 默认 gRPC 路径，没有全部消除直连 |
| P0 启动/探针 | 原 SigbotState 构造及组件探针额外连接 PG | Repository 已改惰性初始化；组件探针读取业务/传输 readiness，API 探针继续检查 DB；Datafeed ingress 没有数据库回退 |
| P0 Controller/中间件 | prepare/apply 已有实现；原真实集群证据仅 Datafeed/Strategy，没有四中间件+九组件完整链路 | `src/controller/src/worker/`；已注入 API endpoint，仍需 Controller lease RPC 和真实生命周期验收 |
| P0 控制库/租户库 | MiddlewareTopology 将业务 storage 统一指向 TimescaleDB；API 的 wf_run 与租户数据库路由未统一 | `worker/middleware.rs`；需 API 内按租户路由控制库、交易 PG、时序 Timescale；不能伪造跨库原子事务 |
| P0 时序存储 | bootstrap 安装扩展，但 mkt_event 迁移仍是普通 PG 表，没有 hypertable | `migration/20261031000000/postgres/init.ddl.sql`；扩展存在不等于分区、保留和时序表生命周期完成 |
| P0 Datafeed | 已有 Binance/社交源与事件幂等；新增 gRPC 原子提交事件/Checkpoint/Outbox | `src/api/http/src/internal/`、`src/core/src/transport/`；Query/Compute 待迁移，IBKR conid/search 仍有限制 |
| P0 Evaluator | 已有历史事实/案例、LLM 和超参消息；案例按时间排序，不是语义向量召回 | `modules/evaluator/storage/postgres.rs`；通用 LangChain embedding 尚未接到这条路径，需价格窗口/特征、向量召回和模型质量验收 |
| P0 成交通知/导出 | Notifier/Exporter 当前消费 notification/request、export/request，旧 E2E 由 Strategy 发起 | `src/component/{notifier,exporter}/src/`；缺默认订单执行事实订阅，不能把策略请求当成交结果 |
| P0 Wallet 曲线 | 有不可变 journal/posting/ledger、当前余额/仓位和版本化组合；balance 是更新投影 | `modules/wallet/storage/postgres/{settlement,portfolio}.rs`；没有交易后 append 的历史余额/NAV 快照链，不能用当前余额替代历史曲线 |
| P1 Strategy | 同 Run 的 Inbox、Checkpoint、Effects Outbox 有原子提交和版本 fencing | `modules/strategy/storage/postgres/strategy.rs`；应迁为一次 API 命令；保持 on_data/on_hyperparameters SDK 回调，避免破坏性改名 |
| P1 Order/Exchange | pending、预占、sealed submission、Unknown 对账、成交观察和补偿已有实现 | 实际券商沙盒的部分成交/撤单竞态/费用未验收；未执行真实资金交易；部分 symbol search/order list 接口显式未实现 |
| P1 长周期评估 | valid_for_seconds 上限 3600，超过一小时的历史输入被跳过 | `src/component/evaluator/src/llm/llm.rs`；长周期窗口、状态恢复和评估有效期是独立问题，不能直接沿用固定新鲜度策略 |
| P1 Logger/Backtest | S3/WAL、Paper 撮合及冻结历史回放已实现 | 原组件契约不证明新拓扑下权限、恢复和回放，仍需持久化 API 迁移 |
| P1 UI/外部系统 | 工作流编辑已有，真实登录、成交消息、NAV、Sheets/Kafka 故障有独立缺口 | `web/src/` 与历史证据；未登录页面和 Mock 不代表完整验收 |
| P1 Secret/网络 | worker runtime Secret 与 egress 仍包含 DB 权限 | 全部 RPC 迁移后撤销组件 DB 凭据/端口；按租户、组件配置 Authguard 与内部 API egress |
| P1 E2E | 旧 runtime 用 SQL seed 和本机进程，不能证明 HTTP→Controller→Pod | 新增 internal-api 场景并沿用唯一 runner；runtime fixture 增加 API 进程；新增 RPC 测试的 broker 确认明确为模拟 |

应按 **13 类（4+9）** 验收；默认 Redis 三主三从，不能断言恰好 13 个 Pod。
完整验收需在同一 Run 覆盖注册、保存、启动、健康/订阅、行情/新闻、评估/策略、订单/成交、
账本/历史曲线、通知/导出，再执行 Pod 重启、重复投递和停止。

### 本次验证和阻塞

- PostgreSQL 15 隔离 fixture 执行正式迁移成功；真实 TCP HTTP/gRPC 测试通过，覆盖配置、
  九类节点、Run 快照/重复启动、运行中禁止改写、事件幂等、非法身份/跨租户/错误节点拒绝、
  Outbox 发送失败仍 pending、确认后 sent、停止请求。broker callback 模拟 PUBACK；
  该 fixture 没有 Timescale/pgvector 扩展，不能据此声称 EMQX/完整链路通过。
- HTTP/Swagger、13 个类型契约、无数据库组件上下文测试、Web 构建与 Helm lint/render 通过。
- 唯一 E2E runner 最新报告 `reports/20261109175043/summary.md`：structure、api、internal-api
  两轮全部通过（6/6）；只覆盖上述结构/HTTP/gRPC/PG 边界，不覆盖完整交易链路。
- Controller 规划/清单 10 项通过，真实 K3s 生命周期仍 ignored；命令入口编译、Clippy
  correctness 与 Rust 格式检查通过。ignored 不计为已通过。
- 按要求执行 `~/mirror-pull.sh pgvector/pgvector:pg18`，跳板机根盘 20G/20G，失败为
  `no space left on device`。只读检查未发现 dangling images，没有删除正式命名镜像。
  本地复用已有 Rust 基础镜像安装 PG，专用于数据库 fixture。
- 当前未执行 13 类 K3s/EMQX/外部交易全链路；代码缺口和镜像阻塞分别保留。

后续顺序：在现有领域骨架内整理 API 原子命令/有期限 owner lease，迁移 Controller、
Strategy、Order、Wallet；补评估查询、成交通知/导出、历史快照；撤销组件数据库权限；
最后执行完整 Controller 驱动用例。禁止经网络传递 SQL 或数据库事务句柄。

## 已知问题与外部阻塞

### P0：发布前必须完成

1. 在最新源码和产品镜像上运行真实 K3s：四类租户中间件创建/更新/Pod/PVC 恢复/停止、
   九组件至少一条完整 Run、owner 拒绝和 Secret rotation。
2. 提供真实 Authguard Application/Gateway 域名、TLS、回跳路径和浏览器会话，完成
   `web-full` 的登录后 Worker/Workflow 保存、启动、通知和 trace 查询。
3. 使用生产候选最小权限 DB/Secret/RBAC 执行备份恢复和故障演练；当前只有空库最终态
   迁移，不承担旧库升级。

### P1：金融正确性与外部系统

1. 真实 Binance/IBKR/Polymarket 沙盒或受控账户：Unknown、撤单竞态、部分成交、费用、
   跨所 ExecutionGroup 补偿和 Wallet 对账。
2. 真实 SMTP、Telegram、Google Sheets 与 Kafka 多 broker 故障切换。
3. 完整账户资金/转账/公司行动/保证金/强平事实和长期对账。
4. 获得可验证的 TruthSocial 官方 OpenAPI；否则继续明确标注兼容子集。

### P2：规模与功能增强

1. Datafeed 补清算热力图、资金费率、借贷、多空比/量的生产级采集与 UI 数据。
2. Evaluator 建立真实案例反馈、pgvector 召回质量与概率校准评估。
3. Strategy/Compute 增加 Redis 热缓存、增量状态、分片调度和逐模型等价测试。
4. Logger 增加跨 region 复制、retention、容量/背压与全宿主接入审计。
5. 完整组合估值、NAV、FX/多资产价格元数据。

### 外部发布阻塞

- MinIO/TimescaleDB Aliyun mirror 的发布验证曾被跳板机 host key 变化/仓库权限阻塞。
  历史记录的目标 IP 为 `47.84.96.66`，但必须由运维确认新 host key；禁止绕过 SSH 校验。
- GitHub Actions、GHCR、OCI chart、Release 权限需要真实远端 run；本地脚本通过不等同于
  发布成功。

## 安全续作顺序

新编码代理建议按以下顺序开始：

1. `git status --short`，确认当前用户改动，不覆盖或 reset。
2. 阅读根 `AGENTS.md`、本文件、架构总览和目标领域 Overview。
3. 检查主机 CPU/内存/磁盘/IO 和 `target/` 大小。
4. 只读核对目标代码与 Core Repository；先证明缺口，再修改。
5. 保持九组件、独立 Controller、单一配置、Authguard、v2 topic 和唯一写入方边界。
6. 修改源码时同步外置镜像测试、迁移/Helm/Web/文档；不要只加未接线的类型。
7. 先跑最小定向测试，再跑 Marketpulse scenario；明确记录 mock/ignored/真实外部边界。
8. 完成后更新本文件的“当前证据/已知问题”，但不要把执行计划写成已完成事实。

## Definition of Done

一次后续变更只有同时满足以下条件才算完成：

- 目录和依赖方向符合平台面/九组件/Core Repository 边界；
- 生产文件不超过 800 行，Core Handler/Storage 不超过 500/250 行；
- 未新增重复 DTO、第二配置入口、自由 SQL、全局用户或第二 correlation ID；
- Secret、日志、错误信息不泄露凭据；
- Rust/Web/Python/Helm 格式、lint 和定向测试通过；
- 对应 Docker/Kubernetes/外部系统真实场景实际执行，或明确标注未执行；
- 新报告保留实际命令、hash、截图和失败证据；
- 代码、迁移、部署、Grafana、UI 和现行文档同步；
- `git diff --check` 通过，生成物、cache、`.venv`、Secret 和 release tgz 未提交。

## 历史验收证据与限制

报告根目录为 `use-cases/marketpulse-autonomy-quantification/reports/`。下表以相对该目录的工件路径记录；这些忽略入库的历史工件当前工作区未提供，不能把文档记录当作本次已复核的报告。

核对日期：2026-11-01（Asia/Shanghai），报告目录使用 UTC 时间。已有实现不等于生产验收；旧报告、mock、ignored 和静态渲染各自只证明其执行范围。

### 2026-11-01 交接基线

下表是 2026-11-01 文档/实现一致性审计时可以直接复核的最新证据。后续 E1–E4 是
历史重型验收，仍可用于对应功能边界，但不能替代最新源码的重新执行。

| 证据                                                                                  | 已验证范围                                                             | 不能据此声称的范围                                                                               |
| ------------------------------------------------------------------------------------- | ---------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------ |
| `20261031230803/summary.md`：Docker 26/26                                             | 当时版本的完整主链、恢复、回放、日志、Kafka、真实 Chromium 和边界 mock | 该报告早于最新租户中间件 reconciler 和九组件目录收敛                                             |
| `20261101001131/summary.md`：Kubernetes prepare/deployment 2/2                        | 当时版本的 K3s 准备与部署目标                                          | 未覆盖最新 Redis/pgvector/TimescaleDB/EMQX 四类租户中间件完整生命周期，也不是九组件全链 K3s 验收 |
| `20261101053351/summary.md`                                                           | 最终态 PostgreSQL/SQLite 数据库场景                                    | 不证明生产备份恢复或旧库升级；当前项目不提供旧库迁移链                                           |
| `20261101081040/summary.md`、`20261101081049/summary.md`、`20261101081747/summary.md` | 最新结构、Helm/部署和 schema 静态门禁                                  | 不等同于启动真实 Docker/K3s Workflow                                                             |
| Controller `worker_lifecycle`：7 passed、0 failed、1 ignored                          | 最新 WorkerPlan、owner、路由、中间件拓扑和清单契约                     | ignored 的真实外部 K3s 生命周期尚未补跑                                                          |

下一步、外部阻塞与续作顺序见本文前面的开发待办。

### 历史重型证据范围

| 编号 | 已执行证据                                                                                                         | 可以证明的范围                                                                                                                                                                                                                                                                                         |
| ---- | ------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| E1   | `20261029204020/summary.md`：27 个场景，两轮 **54/54 PASS**，18 张真实 Chromium 截图                               | 本轮新结构与实际 Rust 主链、Paper 钱包 20001、认证 EMQX、PG、容器 MinIO、Python/Rust 日志、恢复、回放、同所双账户补偿；公开行情/政策、实际 Kafka、Redis 单节点及三主节点集群均真实执行。主链数据库仍为 plain PG。                                                                                      |
| E2   | `20261029211400/summary.md`：3 个场景，两轮 **6/6 PASS**                                                           | 本轮同批二进制通过源码新鲜度检查，无诊断 hash 绕过；真实 Datafeed/Strategy Pod、6 条来源投递及 Python 检查点、幂等更新、Pod 恢复、停止和归属拒绝。预置旧 STORAGE 测试键后，部署器完整替换自有 Secret 并核对实际键集合。载体为 ABI 匹配的调试镜像。                                                     |
| E3   | Marketpulse E2E `database` 场景 PASS，完整迁移脚本成功渲染并在真实 PostgreSQL/临时 SQLite 执行                     | 数字迁移序号、单写 advisory lock、校验和漂移门禁及最终态 DDL 入口；新项目不执行旧库升级。                                                                                                                                                                                                              |
| E4   | E1 的 `rust-extensions` 两轮 PASS；`20261029203843/summary.md`也两轮通过                                           | 独立 TimescaleDB 2.31.0 + pgvector 0.8.7，固定官方 amd64 child、重复 owner bootstrap、21 份迁移和两项实际 Rust 函数/计算测试；迟到修订、未来排除和同 origin 分桶等价。容器/卷清理，主链未替换。                                                                                                        |
| R1   | `20261029204020/verification/current-validation.json`、`20261029204020/verification/rust-integration-targets.json` | `make build/lint/fmt` 通过；workspace 99 个目标、178 项测试通过，66 项显式 ignored 不计为通过。E1/E2 实际执行 20 个已编译目标中的 53 项外部集成测试，Redis 的 11 项另分别在单节点/集群运行。迁移测试 1、构建工具测试 6、Web Playwright 2 均通过；Actionlint、双镜像配置 Helm 渲染及本地 tgz 打包通过。 |
| B1   | `20261028104434/web-full/round-1.json`                                                                             | 缺少真实 Authguard 浏览器会话；该项保持 FAIL，不以未认证页面截图或签名上下文夹具替代。                                                                                                                                                                                                                 |

E1/E2/E3/E4 报告含场景明细、实际执行命令、测试二进制 SHA-256 和截图。旧结构的 `20261028153220` 等报告仅保留为历史基线。报告目录通常不纳入 Git，交付时应连同证据一起归档；`/tmp` 日志也是本机临时证据，不能代替已发布的 CI 工件。失败报告保留，不因后续修复而改写。

### 本轮结构与构建交付

领域接口均继承共享 `IProvider`，实现按 `<short>/<short>.rs` 组织；移除旧 factory 文件、转发壳和无真实表归属的 BacktestCase CRUD，所有生产源码文件不超过 800 行。数据库配置与实现统一命名为 `storage`，配置只接受规范 `snake_case` 键并拒绝未知字段。`core/sys` 与本地用户权限表已移除，Authguard 身份适配保留在 context，业务租户/日志/锁各归本域。Live/Paper/Backtest 是独立交易模式，scope.env 表示路由/部署环境；订单提交、重启对账和成交观察在 SDK 调用前统一检查钱包模式。

Makefile 的构建、镜像/Compose、质量、UT 和两种 E2E 入口均已统一；CN profile 对所有镜像要求 Aliyun 地址。PR checkout head SHA 构建/测试 dirty images，合并以 merge SHA 重建并在成功后发布，逐步骤状态写入同一 PR comment。旧并行发布/校验 workflow 已收敛。CI 定义和报告脚本已本地验证；远端 Actions、GHCR/Release 权限与完整 release runtime 镜像尚未实跑，不能标为发布验收通过。`dist/` 是发布时重建的生成目录，不纳入源码工作树。

`20261029201704` 保留旧 Run 的 13,945 条行情补放造成超时、过期意图被风控拒绝的失败；未删除 Outbox 或刷新原时间。新的当前输入在 `20261029202847` 通过，完整复验为 E1。`20261029203212` 保留 sudo 未传递扩展镜像变量的两次失败，私有 env 文件修复后由 E4/E1 复验。`20261029210511` 保留 K8s Secret 遗留 STORAGE 键的首轮失败；改用带 resourceVersion 的完整替换并核对实际键集合后，E2 在预置旧键的情况下两轮通过。

### 一、14 项重构要求

| 项目                                      | 当前实际实现                                                                                                                                                                                                                                                                                                                                                                                                                                            | 实际验收                                                                                                                                                                                                                                                                                                     | 尚未覆盖或明确限制                                                                                                                                                                                                                                                                                         |
| ----------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **1. 数据库与唯一写入方**                 | 保留钱包、不可变账本、余额、仓位、净值表；实体主键及相互依赖外键统一为 UUIDv7，节点序号、消息序列和外部交易所 ID 保留各自领域类型。按 Workflow、Messager、行情、评估、Backtest、Order、Wallet、日志、Notifier、Exporter 分域建表。新增 Inbox/Outbox、序列、检查点、隔离原因、预占、双分录账本、行情投递映射、评估、订单执行及观察游标。账本以约束/触发器禁止改写并要求每资产平衡；余额与仓位可由事实及剩余预占重建。本地 IAM 表和旧库回填脚本均已删除。 | E1 `database` 验证真实 PG 的不可变 journal/posting、借贷平衡和非空 journal；`runtime/recovery` 检查真实余额及执行入账。迁移渲染与数字序号测试通过；R1 验证精确金额、成本、PnL 和业务隔离。                                                                                                                   | 新项目迁移只支持空库最终态，不承担生产旧库升级。领域数据库账号的实际最小授权仍须部署配置，代码 owner 不替代数据库权限。分布式事务使用 PG；不宣称 SQLite 等价。完整多币种估值/NAV 持续计算未验收，不能直接把不同资产相加。                                                                                  |
| **2. sys / Authguard / Helm**             | 接入 Authguard 官方 Rust adapter 的请求身份及授权上下文，保留业务租户绑定；移除本地重复用户权限 CRUD 与旧认证实现，不采用全局当前用户。Helm 引用 Authguard OCI 子 chart，配置与 Secret 引用分离。                                                                                                                                                                                                                                                       | R1 `authenticated_workflow_api` 使用官方签名上下文、实际 TCP HTTP 和 PG，验证未认证、伪造上下文、跨租户、deny、Workflow 保存与运行状态事务。                                                                                                                                                                 | 签名发行方在测试中是明确夹具，不是 Hosted Login。真实 Authguard Application/Gateway 域名、TLS、登录回调、浏览器会话及授权 UI 全链路未通过；B1 明确失败。需要实际域名与有效会话后继续 `web-full`。                                                                                                          |
| **3. Messager**                           | 唯一 v2 topic 枚举覆盖规定的 17 个 Workflow 后缀与 5 个 Account 后缀；统一 scope/node/run/seq/attempt/时间/traceparent。QoS1、持久会话、真实 SUBACK/PUBACK、手动消费 ACK、事务 Inbox/Outbox、重连、背压、补放。重试保留业务身份并更新 attempt/span。`requestSpanId` 仅在有界 TTL 缓存临时配对，不入库。Strategy 对其他目标、边及 run 的广播持久隔离后 ACK。                                                                                             | E1 `acl` 使用实际 EMQX MQTT5 验证非法凭据及跨 env/tenant 发布、订阅拒绝；`rust-messaging` 验证真实应用补放、attempt、新 span、去重与隔离。R1 验证临时配对和三类 Strategy 路由；E1 `recovery` 验证真实消息重投。                                                                                              | 尚未执行 broker 进程/磁盘灾难故障、服务角色细粒度 ACL 和持续高负载背压验收。Local 内存客户端不具备 MQTT 等价的持久恢复/广播保证。临时配对缓存重启后允许丢失，恢复不能依赖它。                                                                                                                              |
| **4. Exchange**                           | `IExecutionAdapter` 统一 Live/Paper/Backtest；Binance、IBKR、Polymarket 使用官方/成熟 SDK。统一 `InstrumentSpec`、账户/scope 隔离、精度与限流；网络提交前保存不可改写的加密 prepared submission。成交观察携真实费用与可选实际 `quote_quantity`，Order 同事务保存观察、游标及 Outbox。Polymarket 校验 finalized 链上回执、归属与实际现金/费用。                                                                                                          | R1 包含 SDK 签名体往返、prepared payload 隔离、IBKR 时区、真实 PG venue 租约/游标/重复成交测试，以及实际 Alloy HTTP 客户端对明确 RPC 边界夹具的结算验证。E1 采集真实公开 Binance 行情，执行用产品 BacktestExchange。                                                                                         | 未使用真实资金向 Binance/IBKR/Polymarket 下单，未完成交易所实盘到账与费率对账。RPC 夹具测试不证明真实链上成交。Binance/Hyperliquid 主动快照已验证；尚不能宣称 IBKR/Polymarket 公共行情及所有产品类别已完整接通；跨所实际财务交易未验收。                                                                   |
| **5. Logger / S3**                        | 租户级组件提供 append/read；SQLite WAL FULL 持久缓冲、S3 条件创建不可变分块、PG 追加游标索引；支持去重、校验、断点重试和晚到日志读取。Python stdout/stderr/异常由 Rust 宿主采集。Controller 要求专属持久卷，禁止用临时盘承诺持久 ACK；生产使用 S3 兼容对象存储，E2E 使用 MinIO。                                                                                                                                                                        | E1 `logs` 验证真实 Python stdout → Rust WAL → MinIO → PG，核对对象哈希；R1 `archive_persistence` 验证重启、重复、晚到游标及隔离；worker 测试验证异常不产生可提交状态。                                                                                                                                       | Strategy 宿主的 Rust tracing 已接线并与 Python 输出共同验收；其他宿主尚未全部统一采集。单宿主持久盘损毁、S3 多副本灾备和生产桶保留策略未验收。                                                                                                                                                             |
| **6. Controller / 宿主隔离**              | 独立中央 Controller 使用 Docker/Bollard、Kubernetes/kube Provider；按不可变 Run Snapshot 生成单 owner worker。Controller 先对每个 Worker 调和 Redis、pgvector、TimescaleDB、EMQX 和迁移任务，再幂等启动九个组件；支持 spec hash、更新/停止、健康重启、资源/PID/网络约束、Secret 注入、Run 独立 MQTT 会话和持久日志卷。Rust/Python worker 清空环境、关闭继承 FD、Landlock/seccomp、时间与资源限制。                                                      | WorkerPlan 测试验证 scope 覆盖防护、边路由、Secret、manifest 单 owner、会话、持久卷和中间件端点绑定；真实 worker 测试验证网络/宿主文件限制及异常回滚。E2 已实测 Kubernetes Provider 的部署/更新/恢复/停止。                                                                                                  | Docker Provider 的完整远程生命周期仍需在目标宿主实测。Docker egress 防火墙、Kubelet PID 策略及生产 Secret/PVC 需要实际部署。                                                                                                                                                                               |
| **7. Notification 重命名与投递**          | 统一 `src/component/notifier` 引用；Email、Telegram、站内通知 provider，版本模板、范围化收件人、持久投递状态和有限重试。Strategy 可通过 typed Effects 发送通知请求，结果回到 `on_data`。                                                                                                                                                                                                                                                                | R1 真实 PG 测试验证站内投递、重复、scope、单 owner、崩溃恢复及严格模板；`service_effects` 验证通知请求与 state 原子提交和结果回调。E1 验证铃铛 UI 可操作。                                                                                                                                                   | 尚未向真实 SMTP/Telegram 收件人执行投递验收；第三方未知结果不能宣称 exactly-once。真实开平仓/爆仓通知在已登录个人中心的完整展示未通过 `web-full`。                                                                                                                                                         |
| **8. Datafeed**                           | 规范 DatafeedEvent 来源、外部事实 ID、事件/可得时间、外部序列、显式 revision、水位与 canonical delivery。Twitter/TruthSocial 的 REST、MCP、A2A，Binance 公共行情，FED/TREASURY 官方 RSS；历史有限查询、LATEST/AS_OF 持久事实快照、有效期/时差验证与查询结果消息。                                                                                                                                                                                       | E1 外部 REST/MCP/A2A/WS 对照、实际 Rust 三种 ingestion transport、PG 源 revision/迟到/未来过滤、快照和 compute 回调；`rust-policy` 实际只读访问官方 Fed/Treasury RSS。                                                                                                                                       | 已通过 Binance/Hyperliquid SDK 主动 LATEST 的实际 API/PG 验收；AS_OF 保持持久历史查询，来源品种必须显式映射，不保证同刻原子快照。两所清算热力图、借贷/资金费率、多空比/量的完整采集管线未实现或未验收。Treasury 当前为发行公告 RSS，不是 Treasury 所有新闻政策。源无显式 revision 时不根据抓取时间造版本。 |
| **9. Evaluator**                          | 异步旁路消费行情/新闻；查询可得时间内的事实和案例，调用 LLM，发布趋势/震荡/企稳/压制/未知五态概率、参数、版本、有效期与案例引用。源事实和模型推断分开存储；引用必须来自本次输入，禁止未来信息和交易工具。模型完成后的实际时间作为输出可得时间。                                                                                                                                                                                                         | E1 `pipeline` 确认真实 Evaluator → 外部 LLM mock → PG snapshot/Outbox → MQTT/Strategy；`boundaries` 检查概率及事实/推断分离；历史回放使用固定 AI 输出并检查未来信息隔离。                                                                                                                                    | LLM 响应来自明确 mock，不证明真实模型分析质量、概率校准或收益。可追溯案例读取已实现，但实际历史案例库质量、案例沉淀/反馈及 pgvector 相似检索未验收。                                                                                                                                                       |
| **10. Strategy / SDK / Compute**          | 两个类方法返回 `Effects{intents,requests,timers}`；只读上下文、可变事务 state、单实例串行、checkpoint 版本 fencing，禁止直接下单。支持行情/新闻/执行/组合/定时及查询结果回调；Snapshot、Compute、Notification、Export typed 请求与结果。超参版本/五态路由；history/window/group/agg/predict 有界 SQL 计划，TimescaleDB 可用时下推，注册确定性预测模型；历史预热及迟到 revision 检查。                                                                   | R1 验证回调串行、异常草稿丢弃、重试一次提交、虚拟 LATEST→AS_OF、未来排除、真实 Python 账户回调/服务 Effects 原子提交；PG 测试验证迟到修订及 sum/count 分片归并等价。E1 实际策略与 snapshot/compute 闭环。                                                                                                    | 当前按请求完整重算有界窗口；未实现 Redis 热缓存、分布式增量分片 worker、通用模型分片调度或任意 Python 自动并行。sum/count 等价测试不等于全部模型分片等价。仓控/rebalance 的具体决策由策略 Effects 表达，不能宣称已交付所有内置策略。                                                                       |
| **11. Order / Backtest / ExecutionGroup** | 持久行情、余额/仓位/精度/硬风控 → Wallet 请求预占 → Exchange；ACK 与成交事实分离，Unknown 先对账。ExecutionGroup 等待权威终态、全部实际成交和 Wallet 结算后决定补偿；补偿重新走 reduce_only 完整链。回放有限 keyset 输入、虚拟时钟、固定顺序/AI/费用、持久屏障；普通限价挂单在后续持久 tick 按固定顺序撮合，成交与 Outbox 同事务，滑点按 price tick 不利取整。                                                                                          | E1 主链实际成交与 Wallet 入账；`groups` 同所双账户真实服务补偿，重启/重投无重复；R1 6 项 coordinator、Unknown 不重下、硬风控、venue polling 测试。`replay` 每轮两个隔离 run 比较相同冻结历史的成交经济结果，共 4 个 run；`rust-resting` 两项真实 PG 测试验证后续 crossing、限价、未来/迟到 tick 及重启去重。 | 多所真实成交、撤单竞态和跨所补偿未验收。同所模拟补偿不能标作跨所验收。模拟器是明确的全量成交模型，未模拟深度队列、部分可用流动性或网络延迟；多独立 query owner 同刻回包的全局确定性仍需额外调度约束。旧缺 owner/冻结条款的挂单不能猜测迁移。                                                               |
| **12. Wallet**                            | 唯一资金/仓位 writer；真实 Funding/Execution 事实触发 Inbox、平衡账本、预占、余额/仓位、版本化组合与 Outbox 同事务。按执行外部 ID 去重；终态先到时等待实际成交累计齐全才释放。实际 quote amount 用于现金、预占和成本基准，完整平仓分配全部剩余成本；历史资产可从不可变分录恢复。                                                                                                                                                                        | E1 不直接种余额，使用真实 FundingFact 开户；主链检查非 funding 的执行 journal、平衡 posting 与 filled 状态；SIGKILL/重复事实不改变金融投影；同所双账户补偿校验真实费用/现金。R1 5 项精度/资产/成本/PnL 测试通过。                                                                                            | 未完成真实账户全量资金、转账、公司行动、衍生品保证金/强平事实及长期对账演练。投影重建能力不代表完整的自动外部对账调度已验收；账户估值仍受完整价格和资产元数据限制。                                                                                                                                        |
| **13. Exporter**                          | 配置化 Kafka Producer、Google Sheets；统一业务消息 key、有限批次、游标、重试/背压，typed request/result。Kafka 强制幂等 producer/acks=all；Sheets 使用官方 ValueRange 的固定 range PUT，凭据来自宿主 env 引用。                                                                                                                                                                                                                                         | E1 `rust-export` 使用真实 Kafka/PG 验证 ACK 后持久状态、重启去重、身份冲突、迟到游标及 scope；R1 `service_effects` 验证导出请求和状态原子提交。                                                                                                                                                              | 未写入真实 Google Sheets，也未验收 Kafka 多 broker 故障切换。Kafka ACK 与 PG commit 之间崩溃可能重复，仍需下游按业务 key 去重；固定 range 不等同于无幂等保障的 append。                                                                                                                                    |
| **14. Web**                               | 重做 Overview→市场行情→Workflow→数据源→交易所导航、近期 run/指标、来源/类别筛选、ReactFlow 节点连线、连接/Secret 引用、通知/个人菜单、run/trace/span/parent span 追踪界面及对应受保护 API；缺少真实数据时展示空态。                                                                                                                                                                                                                                     | E1 `web` 两轮真实 Chromium/Playwright，18 张截图，无页面异常；验证导航、政策源 query ID、通知/个人菜单和真实画布节点/连线，不拦截 API。R1 单独验证认证 HTTP/PG 的 Workflow 事务。                                                                                                                            | UI 截图不证明已登录保存、部署启动及 trace 查询全链路；`web-full` 尚未通过。清算/资金费率等 UI 类别存在，但缺完整真实数据管线；不得用空态截图宣称热力图行情已交付。个人通知真实金融事件、连接认证及生产部署 UI 仍需真实会话验收。                                                                           |

### 二、新增 E2E 要求

| 用户要求                                                                 | 当前实现与证据                                                                                                                                                                                                                                                                                        | 未满足的边界                                                                                                                                                                                   |
| ------------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **2.0 完整 case 项目**                                                   | [marketpulse-autonomy-quantification](../../use-cases/marketpulse-autonomy-quantification/README_CN.md) 沿用相邻 case 的部署/场景/报告结构，统一 `runner.py`，支持多场景、两种部署模式、rounds、reuse-build、timeout 与归属校验后清理。E1/E2 的 `structure` 检查实际目录、Python AST 和配置文件。 | structure 检查不是全仓 Rust 规范审计。Kubernetes 的实际 Pod 生命周期有独立 E2；不能把 Docker 主链标为整条金融链的 K3s 部署验收。                                                               |
| **2.1 Twitter / TruthSocial mock 与官方 schema**                         | 两个独立 mock 提供真实 HTTP REST、WebSocket、官方 SDK MCP；另有 A2A gateway。E1 验证各通道读取同一合成 timeline。X 使用已保存的官方完整 OpenAPI 快照，报告版本 **2.173** 与 SHA-256；合成帖子通过 schema 检查。                                                                                       | 合成 fixture 不是真实最新平台帖子。未取得可公开验证的官方 TruthSocial OpenAPI JSON；现用明确标注的 Mastodon 兼容子集，不能称“官方最新 schema”。“两个平台均按最新官方 schema”这项尚未完全满足。 |
| **2.2 OpenAI mock**                                                      | 独立 mock 按评估响应契约提供五态概率、参数、事实引用和推断；真实 Evaluator 发 HTTP 请求并持久化结果。E1 `boundaries/pipeline` 通过。                                                                                                                                                                  | 不证明真实 LLM 服务、模型效果或交易智能质量；回放使用已记录输出，不在回放期间重新调用模型。                                                                                                    |
| **2.3 Datafeed 三种接入 → MQTT → Evaluator → Strategy → Order → Wallet** | 实际 Rust Datafeed REST/MCP/A2A transport 对外部 mock 执行；真实 EMQX、PG、Python worker、Order/Wallet 预占和产品 BacktestExchange。E1 主链从新增输入核对新增 execution、filled order 和非 funding journal；含查询结果、重复/乱序、SIGKILL 重启、应用补放和独立历史回放。                             | API key 路径验证的是凭据访问，不是平台预付费购买/结算。E2E 不向真实交易所发送资金交易。通用分布式分片、多 broker/多数据库故障等未包含在这条主链中。                                            |
| **3. Playwright 真实完整 UI**                                            | E1 两轮实际浏览器操作和截图；不 mock API。已实现独立 `web-full` 场景，要求真实 Authguard browser storage state，缺少则失败。                                                                                                                                                                          | 当前仅未认证可访问交互验收通过；B1 的认证 UI 门禁未通过，因此“完整功能 UI E2E”不能标为完成。                                                                                                   |

### 尚需继续交付的重点

Kubernetes provider、管理探针/业务 readiness、按 Workflow 隔离的 Order/Exporter owner、最终态领域迁移和主动多所快照均有上述证据。当前主链 PG 未启用 TimescaleDB/pgvector；E4 已验证独立双扩展实例及显式相同分桶 origin，普通 Case Compose 与 Helm 已同步镜像/数据目录/bootstrap。含密连接 URI 的调试日志已删除。Strategy Rust tracing 已接线，日志验收要求 Rust 与 Python 记录同时存在且对象哈希正确；其他服务的全量采集仍需扩展。Backtest Service/网络策略当前有计划测试，E2 的真实 Pod 组合为 Datafeed+Strategy，未把它记作 Order→Backtest 实际 HTTP 网络验收。

1. 提供真实 Authguard Application/Gateway 域名及有效浏览器会话，完成 Hosted Login、受保护的连接/Workflow 保存启动、通知与 trace 查询 `web-full`；补验 API controller 调度与 Docker provider 的真实生命周期；Kubernetes provider 已有 E2。
2. 获取合法可用的 TruthSocial 官方 schema，或明确接受当前兼容接口边界。当前证据不能把这一外部缺口标为完成。
3. 扩展已验证的主动快照至更多交易所，补 Hyperliquid 衍生市场指标采集与完整组合估值；UI 需要以这些真实数据再次验收。
4. 补 Redis 热缓存、增量/修订状态、分片 worker 和模型声明语义的分布式等价验收；明确多个 query owner 的确定性调度。
5. 在明确账户、权限及交易范围后另做实盘/沙盒交易所到账、费用、未知结果、撤单和跨所补偿验收；当前模拟与外部边界测试不足以替代。
6. 将已验证的 Strategy Rust tracing 采集扩大至其他宿主，补真实 Email/Telegram/Google Sheets 投递、broker 灾难持久性和生产数据迁移/恢复演练。

当前可以确认“所列真实组件与场景已通过”，不能由 PASS 总数推导全需求完成或给出可测量的“99.9% 真实”比例。外部 mock、产品模拟撮合、纯逻辑测试、真实中间件和实际外网只读调用的范围已分别记录。

### 补充静态证据

`20261101125053` 的 structure/deployment 为 2/2 PASS，范围仅含当时的目录、Compose、Helm 与双镜像源复核，不等同于最新真实集群验收。
