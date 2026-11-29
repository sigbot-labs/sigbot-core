// SPDX-License-Identifier: GNU GENERAL PUBLIC LICENSE Version 3
//
// Copyright (c) 2027 James Wong. This file is part of James Wong.
// is free software: you can redistribute it and/or modify it under
// the terms of the GNU General Public License as published by the
// Free Software Foundation, either version 3 of the License, or
// (at your option) any later version.
//
// James Wong is distributed in the hope that it will be useful,
// but WITHOUT ANY WARRANTY; without even the implied warranty of
// MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
// GNU General Public License for more details.
//
// You should have received a copy of the GNU General Public License
// along with James Wong.  If not, see <https://www.gnu.org/licenses/>.
//
// IMPORTANT: Any software that fully or partially contains or uses materials
// covered by this license must also be released under the GNU GPL license.
// This includes modifications and derived works.

use serde::Deserialize;
use serde::Serialize;
use sigbot_types::backtest::BacktestProvider;
use sigbot_types::controller::{MiddlewareDeployment, MiddlewareResources, TenantMiddlewareConfiguration};
use sigbot_types::datafeed::datafeed::DatafeedProvider;
use sigbot_types::messager::messager::MessagerConfig;
use std::collections::HashMap;
use std::sync::Arc;

// Services Properties.

#[derive(Debug, Serialize, Deserialize, Clone)]
#[serde(default, deny_unknown_fields)]
#[derive(Default)]
pub struct ServicesProperties {
    pub platform: PlatformServicesProperties,
    pub component: ComponentServicesProperties,
}

#[derive(Debug, Serialize, Deserialize, Clone, Default)]
#[serde(default, deny_unknown_fields)]
pub struct PlatformServicesProperties {
    pub api: ApiProperties,
    pub controller: ControllerProperties,
}

#[derive(Debug, Serialize, Deserialize, Clone, Default)]
#[serde(default, deny_unknown_fields)]
pub struct ComponentServicesProperties {
    pub messager: Arc<MessagerConfig>,
    pub exchange: ExchangeProperties,
    pub datafeed: Option<DatafeedProperties>,
    pub evaluator: Option<RuntimeComponentProperties>,
    pub strategy: Option<StrategyProperties>,
    pub order: Option<RuntimeComponentProperties>,
    pub wallet: Option<RuntimeComponentProperties>,
    pub exporter: Option<RuntimeComponentProperties>,
    pub logger: Option<RuntimeComponentProperties>,
    pub notifier: Option<RuntimeComponentProperties>,
    pub backtest: Option<BacktestProperties>,
}

// Deploy Properties.

#[derive(Debug, Serialize, Deserialize, Clone)]
#[serde(deny_unknown_fields)]
pub struct ControllerProperties {
    #[serde(default)]
    pub discovery: sigbot_discovery::DiscoveryConfig,
    #[serde(default)]
    pub workers: WorkerDeployProperties,
    #[serde(flatten)]
    pub inner: ScheduledPropertiesBase,
    #[serde(default = "DeployImagesProperties::default")]
    pub images: DeployImagesProperties,
    #[serde(default = "ControllerProperties::default_middleware")]
    pub middleware: TenantMiddlewareConfiguration,
}

#[derive(Debug, Serialize, Deserialize, Clone)]
#[serde(deny_unknown_fields)]
pub struct ScheduledPropertiesBase {
    pub cron: String,
    pub channel_size: usize,
}

#[derive(Debug, Serialize, Deserialize, Clone)]
#[serde(deny_unknown_fields)]
pub struct DeployImagesProperties {
    pub sigbot: String,
}

// Exchange Properties.

#[derive(Debug, Serialize, Deserialize, Clone)]
#[serde(deny_unknown_fields)]
#[derive(Default)]
pub struct ExchangeProperties {
    #[serde(rename = "binance", default = "BinanceProperties::default")]
    pub binance: BinanceProperties,
}

#[derive(Debug, Serialize, Deserialize, Clone)]
#[serde(deny_unknown_fields)]
pub struct BinanceProperties {
    // Spot
    pub spot_api_mainnet_endpoint: String,
    pub spot_api_testnet_endpoint: String,
    pub spot_ws_mainnet_endpoint: String,
    pub spot_ws_testnet_endpoint: String,
    // Spot-market
    pub spot_market_api_mainnet_endpoint: String,
    pub spot_market_ws_mainnet_endpoint: String,
    // USDS-derivatives
    pub usds_api_mainnet_endpoint: String,
    pub usds_api_testnet_endpoint: String,
    pub usds_ws_mainnet_endpoint: String,
    pub usds_ws_testnet_endpoint: String,
    // USDS-derivatives-market
    pub usds_market_api_mainnet_endpoint: String,
    pub usds_market_ws_mainnet_endpoint: String,
    // Coin-derivatives
    pub coin_api_mainnet_endpoint: String,
    pub coin_api_testnet_endpoint: String,
    pub coin_ws_mainnet_endpoint: String,
    pub coin_ws_testnet_endpoint: String,
    // Coin-derivatives-market
    pub coin_market_api_mainnet_endpoint: String,
    pub coin_market_ws_mainnet_endpoint: String,
}

// Component runtime properties.

#[derive(Debug, Serialize, Deserialize, Clone, Default)]
#[serde(default, deny_unknown_fields)]
pub struct RuntimeComponentProperties {
    pub properties: Option<HashMap<String, String>>,
    pub secrets: Option<HashMap<String, String>>,
}

#[derive(Debug, Serialize, Deserialize, Clone, Default)]
#[serde(default, deny_unknown_fields)]
pub struct DatafeedProperties {
    pub providers: Vec<DatafeedProvider>,
    pub provider: Option<DatafeedProvider>,
    pub properties: Option<HashMap<String, String>>,
    pub secrets: Option<HashMap<String, String>>,
}

#[derive(Debug, Serialize, Deserialize, Clone)]
#[serde(default, deny_unknown_fields)]
pub struct StrategyProperties {
    pub sys_environment: Option<HashMap<String, String>>,
    pub run_mode: String,
    pub properties: Option<HashMap<String, String>>,
    pub policy: StrategyPolicyProperties,
}

impl Default for StrategyProperties {
    fn default() -> Self {
        Self {
            sys_environment: None,
            run_mode: String::from("V2"),
            properties: None,
            policy: StrategyPolicyProperties::default(),
        }
    }
}

#[derive(Debug, Serialize, Deserialize, Clone, Default)]
#[serde(default, deny_unknown_fields)]
pub struct StrategyPolicyProperties {
    pub network: StrategyNetworkPolicy,
}

/// Pod egress policy. Runtime DNS, tenant middleware and the internal API are
/// separate host capabilities; these CIDRs govern additional service egress.
#[derive(Debug, Serialize, Deserialize, Clone, Default)]
#[serde(default, deny_unknown_fields)]
pub struct StrategyNetworkPolicy {
    pub mode: StrategyNetworkMode,
    pub allowed: Vec<String>,
    pub denied: Vec<String>,
}

#[derive(Debug, Serialize, Deserialize, Clone, Copy, Default, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum StrategyNetworkMode {
    #[default]
    None,
    Allowlist,
    Denylist,
}

impl StrategyNetworkPolicy {
    pub fn validate(&self) -> anyhow::Result<()> {
        use anyhow::ensure;
        ensure!(
            self.allowed.len() + self.denied.len() <= 128,
            "strategy network policy exceeds 128 CIDRs"
        );
        ensure!(
            match self.mode {
                StrategyNetworkMode::None => self.allowed.is_empty() && self.denied.is_empty(),
                StrategyNetworkMode::Allowlist => !self.allowed.is_empty() && self.denied.is_empty(),
                StrategyNetworkMode::Denylist => self.allowed.is_empty() && !self.denied.is_empty(),
            },
            "strategy network lists must match mode none/allowlist/denylist"
        );
        for cidr in self.allowed.iter().chain(&self.denied) {
            let network: ipnet::IpNet = cidr.parse().map_err(|_| {
                anyhow::anyhow!("strategy network entries must be IPv4/IPv6 CIDRs; DNS names are unsupported")
            })?;
            ensure!(
                network == network.trunc(),
                "strategy network CIDRs must use network addresses"
            );
        }
        Ok(())
    }
}

#[derive(Debug, Serialize, Deserialize, Clone)]
#[serde(default, deny_unknown_fields)]
pub struct BacktestProperties {
    #[serde(flatten)]
    pub inner: ScheduledPropertiesBase,
    pub provider: Option<BacktestProvider>,
    pub properties: Option<HashMap<String, String>>,
    pub secrets: Option<HashMap<String, String>>,
}

impl Default for BacktestProperties {
    fn default() -> Self {
        Self {
            inner: ScheduledPropertiesBase::default(),
            provider: None,
            properties: None,
            secrets: None,
        }
    }
}

// HTTP and A2A API properties. MCP exposure is generated externally from OpenAPI.

#[derive(Debug, Serialize, Deserialize, Clone)]
#[serde(deny_unknown_fields)]
pub struct ApiProperties {
    #[serde(default)]
    pub internal: InternalApiProperties,
    #[serde(default = "HttpApiProperties::default")]
    pub http: HttpApiProperties,
    #[serde(rename = "a2a", default = "A2AProperties::default")]
    pub a2a: A2AProperties,
}

#[derive(Debug, Serialize, Deserialize, Clone)]
#[serde(default, deny_unknown_fields)]
pub struct HttpApiProperties {
    pub upload_temp_dir: String,
}

impl Default for ApiProperties {
    fn default() -> Self {
        Self {
            internal: InternalApiProperties::default(),
            http: HttpApiProperties::default(),
            a2a: A2AProperties::default(),
        }
    }
}

#[derive(Debug, Serialize, Deserialize, Clone)]
#[serde(default, deny_unknown_fields)]
pub struct InternalApiProperties {
    pub enabled: bool,
    pub namespace: String,
    pub endpoint: String,
    pub token_secret: String,
    pub timeout_seconds: u64,
}

impl Default for InternalApiProperties {
    fn default() -> Self {
        Self {
            enabled: true,
            namespace: "sigbot-system".into(),
            endpoint: "http://127.0.0.1:9000".into(),
            token_secret: "runtime_api_token".into(),
            timeout_seconds: 10,
        }
    }
}

impl InternalApiProperties {
    pub fn validate(&self) -> anyhow::Result<()> {
        if !self.enabled {
            return Ok(());
        }
        anyhow::ensure!(
            !self.namespace.is_empty()
                && self.namespace.len() <= 63
                && self
                    .namespace
                    .bytes()
                    .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == b'-')
                && self.namespace.as_bytes()[0].is_ascii_alphanumeric()
                && self.namespace.as_bytes()[self.namespace.len() - 1].is_ascii_alphanumeric(),
            "invalid internal API namespace"
        );
        let endpoint = url::Url::parse(&self.endpoint)?;
        anyhow::ensure!(
            matches!(endpoint.scheme(), "http" | "https")
                && endpoint.host_str().is_some()
                && endpoint.username().is_empty()
                && endpoint.password().is_none()
                && endpoint.fragment().is_none(),
            "invalid internal API endpoint"
        );
        anyhow::ensure!(
            (1..=120).contains(&self.timeout_seconds),
            "invalid internal API timeout"
        );
        anyhow::ensure!(
            !self.token_secret.is_empty()
                && self.token_secret.len() <= 128
                && self
                    .token_secret
                    .bytes()
                    .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == b'_'),
            "internal API credentials must reference a Secret key"
        );
        Ok(())
    }
}

impl Default for HttpApiProperties {
    fn default() -> Self {
        Self {
            upload_temp_dir: "/tmp/sigbot/knowledge_upload".to_owned(),
        }
    }
}

// A2A (Agent-to-Agent) Properties.

#[derive(Debug, Serialize, Deserialize, Clone)]
#[serde(deny_unknown_fields)]
pub struct A2AProperties {
    /// Enable A2A server for agent collaboration
    #[serde(rename = "enabled")]
    pub enabled: bool,
    /// Gateway bind address
    pub bind_address: String,
    /// Externally reachable JSON-RPC endpoint advertised by the Agent Card.
    pub public_url: String,
    /// Authentication enabled
    pub auth_enabled: bool,
    /// Registered local agents
    #[serde(rename = "agents")]
    pub agents: Vec<AgentConfig>,
}

#[derive(Debug, Serialize, Deserialize, Clone)]
#[serde(deny_unknown_fields)]
pub struct AgentConfig {
    pub name: String,
    pub description: String,
    pub version: String,
    pub capabilities: Vec<AgentCapabilityConfig>,
}

#[derive(Debug, Serialize, Deserialize, Clone)]
#[serde(deny_unknown_fields)]
pub struct AgentCapabilityConfig {
    pub name: String,
    pub description: String,
}

impl Default for A2AProperties {
    fn default() -> Self {
        Self {
            enabled: false,
            bind_address: "0.0.0.0:8081".to_string(),
            public_url: "http://127.0.0.1:8081/a2a".to_string(),
            auth_enabled: true,
            agents: vec![],
        }
    }
}

// Services Properties impls.

impl Default for ScheduledPropertiesBase {
    fn default() -> Self {
        ScheduledPropertiesBase {
            cron: String::from("0/30 * * * * * *"), // Every half minute
            channel_size: 200,
        }
    }
}

impl Default for BinanceProperties {
    fn default() -> Self {
        BinanceProperties {
            // Spot, see:https://developers.binance.com/docs/zh-CN/binance-spot-api-docs/rest-api/general-api-information
            spot_api_mainnet_endpoint: String::from("https://api.binance.com/api/v3"), // https://api-gcp.binance.com,https://api2.binance.com,https://api3.binance.com,https://api4.binance.com
            spot_api_testnet_endpoint: String::from("wss://stream.testnet.binance.vision/ws"),
            // see:https://developers.binance.com/docs/zh-CN/binance-spot-api-docs/websocket-api/general-api-information
            spot_ws_mainnet_endpoint: String::from("wss://ws-api.binance.com:443/ws-api/v3"),
            spot_ws_testnet_endpoint: String::from("wss://ws-api.testnet.binance.vision/ws-api/v3"),
            // Spot-market
            spot_market_api_mainnet_endpoint: String::from("https://api.binance.com/api/v3"),
            // see:https://developers.binance.com/docs/zh-CN/binance-spot-api-docs/web-socket-streams
            spot_market_ws_mainnet_endpoint: String::from("wss://stream.binance.com:443"),
            // USDS-derivatives, see:https://developers.binance.com/docs/zh-CN/derivatives/usds-margined-futures/general-info
            usds_api_mainnet_endpoint: String::from("https://fapi.binance.com/fapi/v1"),
            usds_api_testnet_endpoint: String::from("https://demo-fapi.binance.com"),
            // see:https://developers.binance.com/docs/zh-CN/derivatives/usds-margined-futures/websocket-api-general-info
            usds_ws_mainnet_endpoint: String::from("wss://ws-fapi.binance.com/ws-fapi/v1"),
            usds_ws_testnet_endpoint: String::from("wss://fstream.binancefuture.com"), // wss://testnet.binancefuture.com/ws-fapi/v1
            // USDS-derivatives-market, see:https://developers.binance.com/docs/zh-CN/derivatives/usds-margined-futures/websocket-market-streams
            usds_market_api_mainnet_endpoint: String::from("https://fapi.binance.com"),
            usds_market_ws_mainnet_endpoint: String::from("wss://fstream.binance.com"),
            // Coin-derivatives, see:https://developers.binance.com/docs/zh-CN/derivatives/coin-margined-futures/general-info
            coin_api_mainnet_endpoint: String::from("https://dapi.binance.com/dapi/v1"),
            coin_api_testnet_endpoint: String::from("https://testnet.binancefuture.com"),
            // see:https://developers.binance.com/docs/zh-CN/derivatives/coin-margined-futures/websocket-api-general-info
            coin_ws_mainnet_endpoint: String::from("wss://ws-dapi.binance.com/ws-dapi/v1"),
            coin_ws_testnet_endpoint: String::from("wss://dstream.binancefuture.com"), // wss://testnet.binancefuture.com/ws-dapi/v1
            // Coin-derivatives-market
            coin_market_api_mainnet_endpoint: String::from("https://dapi.binance.com/dapi/v1"),
            coin_market_ws_mainnet_endpoint: String::from("wss://ws-dapi.binance.com/ws-dapi/v1"),
        }
    }
}

// Deploy Properties impls.

impl Default for DeployImagesProperties {
    fn default() -> Self {
        DeployImagesProperties {
            sigbot: "sigbot:latest".to_string(),
        }
    }
}

impl ControllerProperties {
    fn deployment(image: &str, cpu_millis: u32, memory_mb: u32, storage_gb: u32) -> MiddlewareDeployment {
        MiddlewareDeployment {
            image: image.into(),
            resources: MiddlewareResources {
                cpu_millis,
                memory_mb,
                storage_gb,
            },
        }
    }

    pub fn default_middleware() -> TenantMiddlewareConfiguration {
        TenantMiddlewareConfiguration {
            postgres: Some(Self::deployment(
                "registry-1.docker.io/bitnami/postgresql:latest",
                1000,
                2048,
                20,
            )),
            redis: Some(Self::deployment(
                "docker.io/bitnamilegacy/redis-cluster:7.0.14-debian-11-r3",
                500,
                512,
                8,
            )),
            pgvector: Some(Self::deployment("docker.io/pgvector/pgvector:pg18", 1000, 2048, 20)),
            timescaledb: Some(Self::deployment(
                "docker.io/timescale/timescaledb-ha:pg18",
                1000,
                2048,
                50,
            )),
            emqx: Some(Self::deployment("docker.io/emqx/emqx:6.3.2", 1000, 1024, 20)),
        }
    }
}

impl Default for ControllerProperties {
    fn default() -> Self {
        Self {
            workers: WorkerDeployProperties::default(),
            discovery: sigbot_discovery::DiscoveryConfig::default(),
            inner: ScheduledPropertiesBase::default(),
            images: DeployImagesProperties::default(),
            middleware: Self::default_middleware(),
        }
    }
}

/// Runtime hosts are reconciled after their tenant middleware is ready.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct WorkerDeployProperties {
    pub enabled: bool,
    pub namespace_prefix: String,
    pub cpu_millis: u32,
    pub memory_mb: u32,
    pub pids_limit: i64,
    pub reconciliation_timeout_seconds: u64,
}
impl Default for WorkerDeployProperties {
    fn default() -> Self {
        Self {
            enabled: false,
            namespace_prefix: "sigbot-t".into(),
            cpu_millis: 1000,
            memory_mb: 512,
            pids_limit: 64,
            reconciliation_timeout_seconds: 45,
        }
    }
}

impl WorkerDeployProperties {
    pub fn namespace_for(&self, tenant_id: sigbot_types::Uuid) -> anyhow::Result<String> {
        let namespace = format!("{}{tenant_id}", self.namespace_prefix);
        anyhow::ensure!(
            !self.namespace_prefix.is_empty()
                && namespace.len() <= 63
                && namespace
                    .bytes()
                    .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == b'-')
                && namespace.as_bytes()[0].is_ascii_alphanumeric(),
            "invalid tenant namespace prefix"
        );
        Ok(namespace)
    }
}

#[cfg(test)]
#[path = "../../tests/config/component_test.rs"]
mod tests;
