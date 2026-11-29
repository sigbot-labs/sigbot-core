use super::{EtcdOptions, IDiscovery, RegistryOptions, ServiceInstance};
use anyhow::Result;
use async_trait::async_trait;
use common_context::IProvider;
use etcd_client::{Client, Compare, CompareOp, ConnectOptions, GetOptions, PutOptions, Txn, TxnOp};
use std::collections::BTreeMap;
use tokio::sync::{Mutex, OnceCell};

pub struct EtcdDiscovery {
    options: EtcdOptions,
    settings: RegistryOptions,
    client: OnceCell<Client>,
    leases: Mutex<BTreeMap<String, i64>>,
}
impl EtcdDiscovery {
    pub fn new(options: EtcdOptions, settings: RegistryOptions) -> Result<Self> {
        settings.validate()?;
        Ok(Self {
            options,
            settings,
            client: OnceCell::new(),
            leases: Mutex::new(BTreeMap::new()),
        })
    }
    async fn client(&self) -> Result<Client> {
        Ok(self
            .client
            .get_or_try_init(|| async {
                let mut options = ConnectOptions::new()
                    .with_connect_timeout(std::time::Duration::from_secs(5))
                    .with_timeout(std::time::Duration::from_secs(5));
                if let Some(username) = &self.options.username {
                    options = options.with_user(username, self.options.password.as_deref().unwrap_or_default());
                }
                Client::connect(self.options.endpoints.clone(), Some(options)).await
            })
            .await?
            .clone())
    }
}
#[async_trait]
impl IDiscovery for EtcdDiscovery {
    async fn register(&self, i: &ServiceInstance) -> Result<()> {
        let key = self.settings.key(i)?;
        let registered = self.leases.lock().await.contains_key(&key);
        if registered && self.renew(i).await? {
            return Ok(());
        }
        let mut client = self.client().await?;
        let lease = client.lease_grant(self.settings.ttl_seconds as i64, None).await?.id();
        let response = client
            .txn(
                Txn::new()
                    .when([Compare::version(key.clone(), CompareOp::Equal, 0)])
                    .and_then([TxnOp::put(
                        key.clone(),
                        serde_json::to_vec(i)?,
                        Some(PutOptions::new().with_lease(lease)),
                    )]),
            )
            .await?;
        if !response.succeeded() {
            client.lease_revoke(lease).await?;
            anyhow::bail!("discovery instance already owned by another process");
        }
        self.leases.lock().await.insert(key, lease);
        Ok(())
    }
    async fn renew(&self, i: &ServiceInstance) -> Result<bool> {
        let key = self.settings.key(i)?;
        let id = self.leases.lock().await.get(&key).copied();
        let Some(id) = id else { return Ok(false) };
        let result: Result<bool> = async {
            let mut client = self.client().await?;
            let (mut keeper, mut stream) = match client.lease_keep_alive(id).await {
                // The pinned SDK maps the server's zero-TTL reply to this
                // dedicated error. Expiry is normal membership state.
                Err(etcd_client::Error::LeaseKeepAliveError(message)) if message == "lease not found" => {
                    return Ok(false);
                }
                result => result?,
            };
            keeper.keep_alive().await?;
            let response = tokio::time::timeout(std::time::Duration::from_secs(5), stream.message()).await??;
            Ok(response.is_some_and(|r| r.ttl() > 0))
        }
        .await;
        if !matches!(result, Ok(true)) {
            self.leases.lock().await.remove(&key);
        }
        result
    }
    async fn deregister(&self, i: &ServiceInstance) -> Result<()> {
        let lease = self.leases.lock().await.remove(&self.settings.key(i)?);
        if let Some(lease) = lease {
            self.client().await?.lease_revoke(lease).await?;
        }
        Ok(())
    }
    async fn discover(&self, service: &str) -> Result<Vec<ServiceInstance>> {
        let prefix = format!("{}:instance:", self.settings.prefix(service)?);
        let response = self
            .client()
            .await?
            .get(prefix, Some(GetOptions::new().with_prefix()))
            .await?;
        let mut values = response
            .kvs()
            .iter()
            .map(|kv| serde_json::from_slice(kv.value()))
            .collect::<Result<Vec<ServiceInstance>, _>>()?;
        values.sort_by(|a, b| a.instance_id.cmp(&b.instance_id));
        Ok(values)
    }
}
#[async_trait]
impl IProvider for EtcdDiscovery {
    async fn init(&self) -> Result<()> {
        self.client().await?;
        Ok(())
    }
    async fn close(&self) -> Result<()> {
        let leases: Vec<_> = self.leases.lock().await.values().copied().collect();
        for id in leases {
            self.client().await?.lease_revoke(id).await?;
        }
        self.leases.lock().await.clear();
        Ok(())
    }
}
