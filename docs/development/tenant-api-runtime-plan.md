# 平台 API 与租户 API 拆分实施方案

日期：2026-12-01。本文是待实施的改造契约，不将现有 CRUD、Handler 集成测试或旧 E2E 结果作为新物理隔离架构的完成证明。项目尚未上线，本次直接切换新结构，不提供旧部署、旧接口或旧 Redis 数据的兼容工具。

2026-12-29 更新：信任域已确认采用统一 Authguard 签发与策略中心、各租户 Envoy 和 API 固定租户绑定。当前集成为 Authguard **6.2.0**，官方 SDK 固定提交 `5d10a4a97fd90ace4bd940ca8cca246f331a0f25`。原生 OIDC WORKLOAD `client_credentials` + `private_key_jwt`、SDK 内存缓存和 single-flight 续约已接入并通过 Docker E2E；工作负载私钥只留在对应业务 Pod。下文 2.3.2 的能力分析及新增机器认证端点建议保留为历史记录，不再作为上游待交付项；继续实施时复用现有官方 SDK，不新增 Sigbot issuer 或第二身份提供方。独立 Tenant API 与九组件数据库路径迁移仍未完成，不能由本轮 IAM 验收推导完成。

## 1. 目标与必要改动边界

平台入口统一命名 `SigbotPlatformApiServer`；每个租户运行一个独立部署、可多副本的 `SigbotTenantApiServer`。API 加九组件组成十种服务角色，不要求恰好十个 Pod，也不为每个 Workflow 再复制一套 API。所有 Workflow 共用本租户受授权的 API、存储和中间件。

```text
浏览器 / A2A
     │ 用户 canonical JWT
平台 Envoy → SigbotPlatformApiServer → HTTPS → 租户 Envoy
                    │                         │ Authguard 重新鉴权
               平台目录库                     ▼
                                     SigbotTenantApiServer
九个组件 ── WORKLOAD JWT ── 租户 Envoy ───────┤
                                              ▼
                              core/modules/<domain>/handler
                                              ▼
                              core/modules/<domain>/storage
                                              ▼
                                   本租户业务 DB / pgvector
```

`TenantApiServer` 是租户业务库的唯一访问者。平台只持有租户目录/运行集群目录及受控 API 地址；不持有租户 DB 密码。九组件保留计算、模型调用、策略执行、交易所交互、渠道发送和外部导出，通过类型化 HTTP 命令提交状态。

主要改动在两个 API crate。以下是实现目标必需的接线，不能用“只移动 API 文件”省略：cmd 启动命令、强类型配置、共享 HTTP 客户端、组件当前 Handler 的调用点、Controller 的工作负载配置、Secret/网络权限、Docker/Helm 和 E2E。已有 DAO、记账/风控/撮合算法优先原样复用；不重写 Provider 注册、Discovery 或业务模型，不增加远程 SQL、事务句柄、双写或本地 DB 回退。

Flowgent 的参考点是业务表归 API 所有、其他组件通过客户端提交状态；其文档中的内部 dummy scope 入口不适用于本次跨公网信任边界，不能照搬为免认证端口。

## 2. 文件与职责

```text
src/api/http/src/
  lib.rs
  http.rs                      # SigbotPlatformApiServer，平台路由装配
  tenant/                      # 平台租户目录
  cluster/                     # 平台运行集群/API endpoint 目录
  proxy/                       # 基于已验证 tenant/env 的固定目标代理
  swagger/                     # 汇总接口说明

src/component/api/
  Cargo.toml
  src/
    lib.rs
    api.rs                     # SigbotTenantApiServer，IProvider 生命周期
    api/
      middleware.rs            # 租户固定绑定、Authguard 访问上下文
      resource.rs              # 八个租户领域的通用 CRUD，复用 Core Handler → DAO
      workflow.rs              # 生命周期、overview、events
      notifier.rs              # 收件箱及投递状态命令
      datafeed.rs              # Ingest、查询及结果提交
      evaluator.rs             # Evidence 与结果原子提交
      strategy.rs              # State、Effects、Checkpoint
      order.rs                 # Prepare、claim、执行事实
      wallet.rs                # 预占、账务、投影
      backtest.rs              # 虚拟时钟、历史与撮合结果提交
      logger.rs                # 归档索引与游标
      messager.rs              # 持久 Inbox/Outbox 命令，不搬运 MQTT 实现
  tests/                       # 与生产目录镜像，真实 TCP/存储契约

src/core/src/transport/         # 共享 HTTP、Authguard WORKLOAD 凭据生命周期
src/types/src/                 # 复用既有领域类型，确需新增的命令/响应归对应领域
src/cmd/src/startup/component/api.rs
```

`src/component/api` 不依赖 `sigbot-http`；平台只通过 HTTP 契约调用租户 API，不把租户 Router merge 到平台进程。每个文件遵守行数上限；按领域、路由/服务边界拆分，不按任意行数切片。

通用 CRUD 按领域注册路由，不继续保留只有一行转发的空领域包装模块；只有存在实际领域逻辑的文件才独立存在。具体 SQL、账务和幂等规则继续由 Core Handler/DAO 拥有，不在 API crate 复制。

现有 Datafeed HTTP Ingest/WS Relay、Workflow 生命周期/overview/events、业务查询、通知收件箱及八个租户领域 CRUD 从平台 HTTP crate 迁入租户 API。Tenant、Cluster 的平台目录操作保留平台；不能把平台集群路由目录迁到必须先依赖该目录才能访问的租户 API。

平台鉴权通过后，以受信 identity 的 tenant_id 与已授权 env 查目录，选出唯一租户入口。入口作为现有 Cluster/Worker 注册信息的类型化字段管理，不另做一套服务发现系统。客户端不得提交上游 URL、Host、SQL 或凭据。目录无记录、未就绪或目标不可达时明确失败，不退回平台数据库。A2A 目前直接调用 ResourceHandler，也必须改为相同租户 API 客户端，否则仍存在旁路。

平台 Tenant 目录是平台资源；租户业务库若因外键需要本租户身份行，由 Tenant API 的受控初始化创建。不能让平台直接写入租户数据库来维持这类引用。

## 3. Authguard 2.3.2 能力事实（历史记录）

当时核对的 SDK 提交为 `56f00ee51a33136dae7e83beba558cdbf05c4a85`，对应 Authguard 的 `v2.3.2` 源码：

- AuthN 签发 RS256 canonical JWT，包含 issuer、audience、principal、kind、iat/exp；签名私钥只由 AuthN 持有。
- Gateway 验证 canonical JWT，AuthZ 根据请求方法/路径/主体判断授权，再向后端传递短期签名 context 或 opaque scope token；官方 Rust SDK 验证/解析后端上下文。
- `POST /auth/oauth2/{provider}/token-exchange` 的入参只有 subjectToken/kind，用于外部身份登录；它不是已经实现的 RFC 8693 用户委托降权服务，没有可直接传入的目标 audience/scope/actor 契约。
- 该版本 canonical audience/TTL 属于 AuthN 实例配置，不能声称已支持按每个请求动态签发任意租户 audience。原始 JWT 也不能等同于已授权的数据范围。
- token-exchange 的 kind 是请求参数，不能据此信任任意调用者自称 WORKLOAD。组件采用事先配置且绑定明确 Grant 的 WORKLOAD Principal，并验证真实 Provider 映射，不给自动出现的新主体默认业务权限。
- HMAC access-context 验证密钥具有签名能力，不能把它当作 JWKS 公钥分发给九组件或所有租户。opaque scope-token RPC 同样需要部署级可信 TLS/访问限制。

因此首版采用统一 Authguard 签发与策略中心、各租户 Envoy 重新授权，并在 Tenant API 固定绑定 tenant/env。租户限制由 Authguard 资源 Grant 与 API 本地绑定共同执行，不能伪称为已有的“每租户 audience JWT”。若要求 token 本身必须具有独立租户 audience，需要明确升级 Authguard 的签发/委托能力，或采用独立 issuer；不在 Sigbot 内自建 JWT issuer。

后端默认采用官方 SDK 的 opaque scope-token resolver。中央 AuthZ 的 scope RPC 经受限 TLS/mTLS 入口提供给 Tenant API，九组件只持有自己的机器凭据，不持有 scope HMAC 签名密钥。不能把当前单一 direct-context HMAC key 复制给所有物理租户，否则验证者也能伪造其他租户上下文。2.3.2 的实际 RPC listener、Gateway TLS 终止和 SDK 客户端证书能力须一并接线验证；必要的客户端适配复用官方 ScopeTokenClient 契约及 tonic TLS，不复制 SDK 协议或自建签名格式。

## 4. 三种调用链

| 调用 | 身份与授权 | 行为 |
| --- | --- | --- |
| 平台代用户访问租户业务 | 原用户 canonical JWT；平台到租户入口使用受信 TLS 客户端身份 | 平台先验证用户，转发同一用户凭据；租户 Envoy 再做 Authguard 判定。租户 API 再验证 context、tenant/env 和领域资源，不将用户改成平台超级账号 |
| 九组件访问 Tenant API | 每个 tenant/env/component 独立的 WORKLOAD Principal | 对应角色只允许本组件命令和必要查询；Workflow/node/run 必须与该身份的冻结绑定及服务端记录一致 |
| 租户向平台上报 | 独立的租户 reporting WORKLOAD Principal | 只能写自己的运行状态/健康摘要。平台验证来源租户，不能接受请求体任意指定其他租户；平台管理 API 仍独立授权 |

用户代理按原方法、路径、查询和必要业务 Header 转发到目录中的租户 Gateway；不缓存用户响应，不接受任意重定向，不转发浏览器自带的 x-authguard-* 或 hop-by-hop Header。平台自己的入口 context 不作为跨集群通行证。Cookie 登录时只提取 Authguard canonical cookie 作为上游 Bearer，不把整包浏览器 Cookie 发给租户服务。

平台 Gateway 的 JWT filter 必须配置为在成功验证后向平台代理保留 canonical Bearer；不能假设当前 filter 默认会转发 Authorization。tenant/env Header 只能来自已验证身份与授权查询，不作为租户选择的独立信任来源。平台用户代理禁止任意 URL/Host 覆盖，避免把用户 token 泄露给非目录目标。

客户端凭据不能授予用户委托权限。如果以后改用标准 token exchange，权限必须是用户权限、调用服务权限和目标租户权限的交集，并由 Authguard 签发，而不是 Sigbot 自签一个包含 principal_id 的 Header。现阶段不实现假 OBO。

## 5. 10 分钟与自动续约

本节机器身份提供方与新增 `/auth/token` 的建议属于 2.3.2 时的方案；6.2.0 已使用原生 OIDC `private_key_jwt` 和官方 SDK 实现，见文首更新。以下权限、过期和写操作重试边界仍需在独立 Tenant API 中验收。

“10 分钟 token”与“鉴权结果缓存 10 分钟”是两回事。本方案将 WORKLOAD canonical JWT 的目标有效期设为 600 秒；实际缓存有效期不得超过响应 expiresIn/JWT exp 或源凭据有效期。当前 AuthN TTL 为实例级，若浏览器和机器需要不同 TTL，则是 Authguard 必须补齐的按客户端能力，不能通过缓存延长短 token。

机器认证过程：运行时凭 Kubernetes projected ServiceAccount token 或受信 OIDC client-credentials 获取外部身份凭据，调用 Authguard 的真实 WORKLOAD 登录/交换链路，得到 canonical JWT。不能假设 Authguard 2.3.2 已内置 Kubernetes TokenReview；需配置它实际支持的 OIDC 校验/Introspection Provider 和稳定 WORKLOAD 映射。E2E 应加入真实身份提供方或明确的外部 IdP 协议夹具，Authguard 本身必须真实运行。

若项目没有现成机器身份提供方，优先在 Authguard 增加原生 WORKLOAD client-credentials 签发，复用它的 Principal、凭据存储、密码哈希校验、TokenIssuer 与 AuthZ，而不是为了这次拆 API 强行引入另一套 IAM 中间件。该能力属于 Authguard 的独立交付：预配置的 client 绑定 WORKLOAD Principal、租户、允许的 audience/权限上限，认证成功签发默认 600 秒 token；不允许注册 USER 密码账号冒充机器身份。Sigbot 仍只做标准客户端。不能把尚未实现的上游能力写成现有配置已支持。

该上游交付的最小 HTTP 契约建议为 `POST /auth/token`，使用 client-secret Basic 认证与 `grant_type=client_credentials`，返回标准 `access_token/token_type/expires_in`。机器 TTL 独立于浏览器登录 TTL；Principal kind 由服务器绑定固定为 WORKLOAD，客户端不能选择。凭据仅保存哈希并支持轮换，不新增 Sigbot 自有 IAM 表或 JWT 私钥；E2E 必须真实覆盖正确/错误凭据、权限范围、过期与续约。

客户端凭据缓存按 issuer/client_id/audience 隔离，只驻留进程内存。提前 `min(60 秒, TTL/10)` 续取；并发请求共用一次刷新，测试环境可缩短 TTL 实际验证续约。首次启动、刷新失败或旧 token 过期后，不以旧 token 继续请求。401 使缓存失效，可重新认证一次；403 直接返回。变更请求只有在带既有业务幂等键并被服务端保障幂等时才重试；交易所 submit 等外部操作不得盲目重放。

机器身份续约不弹登录页，也不保存用户密码。用户 JWT 过期由 Hosted Login/受信 IdP 会话处理。不能用用户定时重新提交密码来维持平台到租户的代理权限。

AuthZ 仍逐请求执行；SDK access context 保持秒级短期。任何缓存都不能越过 JWT/context 自身到期，不能复用其他 method/path/tenant 的授权结果。撤销的传播期限应按策略刷新与 token TTL 分别测量，不能声称立刻撤销所有离线 bearer。

依据：[OAuth 2.0 Client Credentials](https://www.rfc-editor.org/rfc/rfc6749#section-4.4)、[Token Exchange](https://www.rfc-editor.org/rfc/rfc8693)、[OAuth 安全最佳实践](https://www.rfc-editor.org/rfc/rfc9700)。这些是目标协议原则，不代表 Authguard 2.3.2 已实现全部扩展。

## 6. 领域原子命令

现有 Evaluator/Exporter Claim、Backtest Transaction 和 MQTT Outbox 包含真实数据库事务。不能把 begin/commit 按函数名机械转成远程调用，也不能把数据库事务跨 HTTP 存在全局 Map 中等待客户端。

| 领域 | API 所有的状态命令 | 组件保留的处理 |
| --- | --- | --- |
| Datafeed | Ingest、历史/快照/计算查询、查询结果与 Checkpoint/Outbox 原子提交 | 外部采集、转换、指标计算 |
| Evaluator | 读取有界 evidence；基于输入身份/期望版本提交 snapshot、Inbox 和 Outbox | 模型调用、答案及引用校验 |
| Strategy | 加载 state/portfolio；基于 checkpoint version 原子提交 state、Effects、Inbox/Outbox | 运行受限 Python、生成 Effects |
| Order | 风控准入、持久 prepare、claim-submit、终态/费用事实和预占命令 | 交易所 SDK、提交及按稳定身份对账 |
| Wallet | 预占/释放、执行/资金事实、复式账与余额/仓位投影的单事务处理 | 消息编排与业务调用 |
| Backtest | 有界历史页、虚拟时钟、Replay Checkpoint；期望版本下提交一批撮合结果与 Outbox | 虚拟时钟驱动、撮合算法 |
| Notifier | claim 待发送记录、幂等入队、带期望状态的成功/拒绝/未知结果 | Email/Telegram/站内渠道处理 |
| Exporter | 连接范围查询、claim、幂等任务提交/结果与 Checkpoint | Kafka/Sheets 等外部写入 |
| Logger | 归档索引、游标及查询 | 日志接收、对象上传；本地 SQLite WAL 是否保留为私有 spool 须显式定义 |
| 共享 Messager | 受 producer/consumer/run 绑定的 Inbox/Outbox 读取、确认、隔离 | MQTT 订阅、PUBACK 和网络通信 |

所有命令的租户来自验证身份和服务器固定配置；env/workflow/run/node、期望版本、输入身份均在执行 DAO 前校验。API 以一个短事务提交业务事实、Checkpoint 与 Outbox；超时后重试返回已存在结果，不生成第二笔业务事实。执行算法继续放原组件；Handler 必须通过现有 domain DAO，不能在路由层重新写 SQL。

长时间外部 I/O 的 claim 不能继续依赖调用进程中的数据库连接。需要先定义最小 lease/fencing 或版本 compare-and-set 契约，再释放事务进行计算，最后条件提交；过期或被替换的 owner 返回冲突。这里只保留并发/幂等必需的规则，不引入通用远程事务服务或工作流引擎。

## 7. 物理隔离与部署

- 每个租户独立集群或独立 Worker 物理边界、数据库/凭据和服务入口；Namespace 本身不能当作跨物理集群证明。
- Tenant API 启动时必须有明确 tenant_id 和允许的环境集合，不能由第一条请求决定归属。所有副本共享该租户存储和一致的绑定；单个 API 可服务本租户的多个获授权环境，不为每个 Workflow 或交易模式复制 API。
- 业务数据库、pgvector 的网络与凭据仅授予 Tenant API；九组件不挂载业务 DB 密钥，并从实际 Pod 探测证明无法直连。Redis/MQTT/对象存储按其实际用途另设最小权限。
- Tenant API 后端仅允许本租户 Envoy 入口；跨公网使用 HTTPS，校验证书与目标名。平台到租户的调用者约束使用 mTLS，与用户授权分开。为租户 API 发放独立服务证书，不向组件分发 AuthN 私钥。
- E2E 使用生成 CA 和 mock 域名，两个租户使用不同 DB/凭据/入口。Docker、Kubernetes 的有效配置从同一 case 配置派生；无生产域名、已有会话或固定机器依赖。
- 平台 Controller 从平台目录发现租户入口，通过受限客户端协调租户状态，不从平台进程连接租户业务库。避免在分离后继续扫描原共享 wf_run 表。

## 8. 实施顺序与完成条件

1. 先修复上一轮远端 Docker/Kubernetes E2E 的实际失败，保留报告；不把旧本地 PASS 当作当前 CI 成功。
2. API crate 拆分、入口命名、租户 CRUD/查询/生命周期迁移；平台/A2A 使用同一代理客户端。先以两套实际服务和独立存储证明代理路径，删除原实现与路由。
3. 落地统一 Authguard WORKLOAD 身份、续约、双向请求和固定租户绑定。校验未授权/跨租户/过期/伪造 context/错误 audience 的真实拒绝结果。
4. 按领域把组件调用收敛到类型化原子命令，保持原 DAO 和算法；每迁移一类立即去掉该类 DB 凭据及网络权限。最后去掉所有九组件共享业务库路径，不保留回退开关。
5. Controller、Docker/Helm 与 E2E 接线同步。新的主链必须从真实 HTTP/UI 创建 Run，经 Controller 启动 Tenant API 与九组件，再关联同一 run_id 的成交、日志和 UI 证据。
6. 运行两种完整默认矩阵、真实浏览器截图、租户 A/B 隔离、凭据过期/自动续约和恢复重放。只以新源码、新镜像和本轮报告验收；远端 CI 结果另列。

完成标准：平台及九组件没有租户业务库凭据；没有平台直接执行租户 Handler/DAO 的 API 旁路；两个物理租户的相同资源 ID 不串读写；伪造身份/tenant/env/node 被拒绝；JWT 续约不改变 Principal 和 Grant；版本冲突、超时、重试和重启不破坏账务/Checkpoint/Outbox 原子性。

## 9. 已确认的部署契约与剩余问题

1. Authguard 信任域已确认：统一 issuer/策略中心、各租户 Envoy 和 API 固定租户绑定，不向租户分发签发私钥。
2. WORKLOAD 使用 Authguard 6.2.0 原生 OIDC 客户端及 `private_key_jwt`，每个参与服务独立注册并绑定最小角色；续约复用官方 SDK。
3. 仍需明确 Logger 私有 SQLite WAL 是否允许作为本地 spool；这决定是否需要改动日志耐久实现，不影响已确认的 IAM 接线。
