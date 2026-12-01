use anyhow::{ensure, Result};
use async_trait::async_trait;
use common_context::IProvider;
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

pub mod etcd;
pub mod redis;

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct ServiceInstance {
    pub service: String,
    pub instance_id: String,
    pub endpoint: String,
    #[serde(default)]
    pub metadata: BTreeMap<String, String>,
}
impl ServiceInstance {
    pub fn validate(&self) -> Result<()> {
        RegistryOptions::identifier(&self.service)?;
        RegistryOptions::identifier(&self.instance_id)?;
        let endpoint = url::Url::parse(&self.endpoint)?;
        ensure!(
            matches!(endpoint.scheme(), "http" | "https")
                && endpoint.host_str().is_some()
                && endpoint.username().is_empty()
                && endpoint.password().is_none()
                && endpoint.query().is_none()
                && endpoint.fragment().is_none(),
            "invalid discovery endpoint"
        );
        Ok(())
    }
}
#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct RegistryOptions {
    pub namespace: String,
    pub ttl_seconds: u64,
}
impl Default for RegistryOptions {
    fn default() -> Self {
        Self {
            namespace: "sigbot.discovery".into(),
            ttl_seconds: 30,
        }
    }
}
impl RegistryOptions {
    pub fn identifier(value: &str) -> Result<()> {
        ensure!(
            !value.is_empty()
                && value.len() <= 128
                && value
                    .bytes()
                    .all(|c| c.is_ascii_alphanumeric() || matches!(c, b'_' | b'-' | b'.')),
            "invalid discovery identifier"
        );
        Ok(())
    }
    pub fn validate(&self) -> Result<()> {
        Self::identifier(&self.namespace)?;
        ensure!(
            (3..=300).contains(&self.ttl_seconds),
            "discovery TTL must be 3..300 seconds"
        );
        Ok(())
    }
    pub fn prefix(&self, service: &str) -> Result<String> {
        self.validate()?;
        Self::identifier(service)?;
        Ok(format!("{}:{{{service}}}", self.namespace))
    }
    pub fn key(&self, instance: &ServiceInstance) -> Result<String> {
        instance.validate()?;
        Ok(format!(
            "{}:instance:{}",
            self.prefix(&instance.service)?,
            instance.instance_id
        ))
    }
}
#[derive(Clone, Copy, Debug, Serialize, Deserialize)]
pub enum DiscoveryProvider {
    Redis,
    Etcd,
}
#[derive(Clone, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct RedisOptions {
    pub nodes: Vec<String>,
    pub username: Option<String>,
    pub password: Option<String>,
}
impl Default for RedisOptions {
    fn default() -> Self {
        Self {
            nodes: vec!["redis://127.0.0.1:6379".into()],
            username: None,
            password: None,
        }
    }
}
impl std::fmt::Debug for RedisOptions {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("RedisOptions")
            .field("nodes", &self.nodes)
            .field("credentials", &"[REDACTED]")
            .finish()
    }
}
#[derive(Clone, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct EtcdOptions {
    pub endpoints: Vec<String>,
    pub username: Option<String>,
    pub password: Option<String>,
}
impl Default for EtcdOptions {
    fn default() -> Self {
        Self {
            endpoints: vec!["http://127.0.0.1:2379".into()],
            username: None,
            password: None,
        }
    }
}
impl std::fmt::Debug for EtcdOptions {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("EtcdOptions")
            .field("endpoints", &self.endpoints)
            .field("credentials", &"[REDACTED]")
            .finish()
    }
}
#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct DiscoveryConfig {
    pub enabled: bool,
    pub provider: DiscoveryProvider,
    pub registry: RegistryOptions,
    pub redis: RedisOptions,
    pub etcd: EtcdOptions,
    pub instance_id: Option<String>,
    pub advertise_endpoint: String,
}
impl Default for DiscoveryConfig {
    fn default() -> Self {
        Self {
            enabled: true,
            provider: DiscoveryProvider::Redis,
            registry: RegistryOptions::default(),
            redis: RedisOptions::default(),
            etcd: EtcdOptions::default(),
            instance_id: None,
            advertise_endpoint: "http://127.0.0.1:9091".into(),
        }
    }
}
impl DiscoveryConfig {
    pub fn validate(&self) -> Result<()> {
        self.registry.validate()?;
        if let Some(id) = &self.instance_id {
            RegistryOptions::identifier(id)?;
        }
        ensure!(self.enabled, "controller discovery must be enabled");
        match self.provider {
            DiscoveryProvider::Redis => {
                ensure!(!self.redis.nodes.is_empty(), "Redis discovery nodes required");
                for node in &self.redis.nodes {
                    let url = url::Url::parse(node)?;
                    ensure!(
                        matches!(url.scheme(), "redis" | "rediss")
                            && url.host_str().is_some()
                            && url.username().is_empty()
                            && url.password().is_none(),
                        "invalid Redis discovery node; use credential fields"
                    );
                }
            }
            DiscoveryProvider::Etcd => {
                ensure!(!self.etcd.endpoints.is_empty(), "etcd discovery endpoints required");
                for endpoint in &self.etcd.endpoints {
                    let url = url::Url::parse(endpoint)?;
                    ensure!(
                        matches!(url.scheme(), "http" | "https")
                            && url.host_str().is_some()
                            && url.username().is_empty()
                            && url.password().is_none(),
                        "invalid etcd discovery endpoint"
                    );
                }
            }
        }
        Ok(())
    }
}

#[async_trait]
pub trait IDiscovery: IProvider {
    async fn register(&self, instance: &ServiceInstance) -> Result<()>;
    async fn renew(&self, instance: &ServiceInstance) -> Result<bool>;
    async fn deregister(&self, instance: &ServiceInstance) -> Result<()>;
    async fn discover(&self, service: &str) -> Result<Vec<ServiceInstance>>;
}
