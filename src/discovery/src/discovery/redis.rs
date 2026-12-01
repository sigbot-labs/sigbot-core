use super::{IDiscovery, RedisOptions, RegistryOptions, ServiceInstance};
use anyhow::{ensure, Result};
use async_trait::async_trait;
use common_context::IProvider;
use redis::{cluster::ClusterClient, cluster_async::ClusterConnection, Script};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;
use tokio::sync::{Mutex, OnceCell};

#[derive(Serialize, Deserialize)]
struct Registration {
    owner: String,
    instance: ServiceInstance,
}

pub struct RedisDiscovery {
    client: ClusterClient,
    connection: OnceCell<ClusterConnection>,
    settings: RegistryOptions,
    owner: String,
    registrations: Mutex<BTreeMap<String, ServiceInstance>>,
}
impl RedisDiscovery {
    pub fn new(options: &RedisOptions, settings: RegistryOptions) -> Result<Self> {
        settings.validate()?;
        let mut builder = ClusterClient::builder(options.nodes.clone());
        if let Some(username) = &options.username {
            builder = builder.username(username.clone());
        }
        if let Some(password) = &options.password {
            builder = builder.password(password.clone());
        }
        Ok(Self {
            client: builder.build()?,
            connection: OnceCell::new(),
            settings,
            owner: uuid::Uuid::now_v7().to_string(),
            registrations: Mutex::new(BTreeMap::new()),
        })
    }
    async fn connection(&self) -> Result<ClusterConnection> {
        Ok(self
            .connection
            .get_or_try_init(|| async { self.client.get_async_connection().await })
            .await?
            .clone())
    }
    fn value(&self, instance: &ServiceInstance) -> Result<String> {
        Ok(serde_json::to_string(&Registration {
            owner: self.owner.clone(),
            instance: instance.clone(),
        })?)
    }
    async fn write(&self, instance: &ServiceInstance, create: bool) -> Result<bool> {
        let key = self.settings.key(instance)?;
        let index = format!("{}:members", self.settings.prefix(&instance.service)?);
        let script = Script::new(
            r#"local old=redis.call('GET',KEYS[1]);if (ARGV[4]=='create' and old and old~=ARGV[1]) or (ARGV[4]=='renew' and old~=ARGV[1]) then return 0 end;local t=redis.call('TIME');local now=t[1]*1000+math.floor(t[2]/1000);redis.call('SET',KEYS[1],ARGV[1],'PX',ARGV[2]);redis.call('ZADD',KEYS[2],now+ARGV[2],ARGV[3]);return 1"#,
        );
        let mut connection = self.connection().await?;
        let result: i64 = script
            .key(&key)
            .key(index)
            .arg(self.value(instance)?)
            .arg(self.settings.ttl_seconds * 1000)
            .arg(&instance.instance_id)
            .arg(if create { "create" } else { "renew" })
            .invoke_async(&mut connection)
            .await?;
        if result == 1 {
            self.registrations.lock().await.insert(key, instance.clone());
        }
        Ok(result == 1)
    }
}
#[async_trait]
impl IDiscovery for RedisDiscovery {
    async fn register(&self, i: &ServiceInstance) -> Result<()> {
        ensure!(
            self.write(i, true).await?,
            "discovery instance already owned by another process"
        );
        Ok(())
    }
    async fn renew(&self, i: &ServiceInstance) -> Result<bool> {
        self.write(i, false).await
    }
    async fn deregister(&self, i: &ServiceInstance) -> Result<()> {
        let key = self.settings.key(i)?;
        let index = format!("{}:members", self.settings.prefix(&i.service)?);
        let mut c = self.connection().await?;
        let _:i64=Script::new("if redis.call('GET',KEYS[1])==ARGV[1] then redis.call('DEL',KEYS[1]);redis.call('ZREM',KEYS[2],ARGV[2]);return 1 end;return 0").key(&key).key(index).arg(self.value(i)?).arg(&i.instance_id).invoke_async(&mut c).await?;
        self.registrations.lock().await.remove(&key);
        Ok(())
    }
    async fn discover(&self, service: &str) -> Result<Vec<ServiceInstance>> {
        let prefix = self.settings.prefix(service)?;
        let index = format!("{prefix}:members");
        let mut c = self.connection().await?;
        let ids:Vec<String>=Script::new("local t=redis.call('TIME');local now=t[1]*1000+math.floor(t[2]/1000);redis.call('ZREMRANGEBYSCORE',KEYS[1],'-inf',now);return redis.call('ZRANGEBYSCORE',KEYS[1],now,'+inf')").key(index).invoke_async(&mut c).await?;
        let mut instances = Vec::new();
        for id in ids {
            let value: Option<String> = redis::cmd("GET")
                .arg(format!("{prefix}:instance:{id}"))
                .query_async(&mut c)
                .await?;
            if let Some(value) = value {
                instances.push(serde_json::from_str::<Registration>(&value)?.instance);
            }
        }
        instances.sort_by(|a, b| a.instance_id.cmp(&b.instance_id));
        Ok(instances)
    }
}
#[async_trait]
impl IProvider for RedisDiscovery {
    async fn init(&self) -> Result<()> {
        self.connection().await?;
        Ok(())
    }
    async fn close(&self) -> Result<()> {
        let items: Vec<_> = self.registrations.lock().await.values().cloned().collect();
        for item in items {
            self.deregister(&item).await?;
        }
        Ok(())
    }
}
