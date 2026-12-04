use anyhow::Result;
use sigbot_discovery::{
    discovery::{etcd::EtcdDiscovery, redis::RedisDiscovery, EtcdOptions, RedisOptions},
    IDiscovery, RegistryOptions, ServiceInstance,
};
use std::{collections::BTreeMap, sync::Arc, time::Duration};

struct Fixture;
impl Fixture {
    async fn verify(first: Arc<dyn IDiscovery>, second: Arc<dyn IDiscovery>, third: Arc<dyn IDiscovery>) -> Result<()> {
        first.init().await?;
        second.init().await?;
        third.init().await?;
        let a = ServiceInstance {
            service: "controller".into(),
            instance_id: "controller-a".into(),
            endpoint: "http://127.0.0.1:9001".into(),
            metadata: BTreeMap::new(),
        };
        let mut b = a.clone();
        b.instance_id = "controller-b".into();
        b.endpoint = "http://127.0.0.1:9002".into();
        first.register(&a).await?;
        second.register(&b).await?;
        assert_eq!(first.discover("controller").await?.len(), 2);
        assert!(
            third.register(&a).await.is_err(),
            "one replica must not overwrite another lease"
        );
        third.deregister(&a).await?;
        assert_eq!(second.discover("controller").await?.len(), 2);
        assert!(first.renew(&a).await?);
        second.deregister(&b).await?;
        assert_eq!(first.discover("controller").await?, vec![a.clone()]);
        // No heartbeat after a process failure: expiry is enforced by the registry server.
        tokio::time::sleep(Duration::from_secs(5)).await;
        assert!(third.discover("controller").await?.is_empty());
        assert!(!first.renew(&a).await?);
        first.register(&a).await?;
        first.close().await?;
        assert!(second.discover("controller").await?.is_empty());
        second.close().await?;
        third.close().await?;
        Ok(())
    }
    fn settings() -> RegistryOptions {
        RegistryOptions {
            namespace: format!("test-{}", uuid::Uuid::now_v7()),
            ttl_seconds: 3,
        }
    }
}
#[tokio::test]
#[ignore = "requires actual Redis Cluster; run through the case runner"]
async fn redis_discovery_membership_ownership_ttl_and_cleanup() -> Result<()> {
    let nodes = std::env::var("SIGBOT_TEST_DISCOVERY_REDIS_NODES")?
        .split(',')
        .map(str::to_owned)
        .collect();
    let options = RedisOptions {
        nodes,
        username: None,
        password: Some(std::env::var("SIGBOT_TEST_DISCOVERY_REDIS_PASSWORD")?),
    };
    let settings = Fixture::settings();
    Fixture::verify(
        Arc::new(RedisDiscovery::new(&options, settings.clone())?),
        Arc::new(RedisDiscovery::new(&options, settings.clone())?),
        Arc::new(RedisDiscovery::new(&options, settings)?),
    )
    .await
}
#[tokio::test]
#[ignore = "requires actual etcd; run through the case runner"]
async fn etcd_discovery_membership_ownership_ttl_and_cleanup() -> Result<()> {
    let options = EtcdOptions {
        endpoints: std::env::var("SIGBOT_TEST_DISCOVERY_ETCD_ENDPOINTS")?
            .split(',')
            .map(str::to_owned)
            .collect(),
        username: Some("root".into()),
        password: Some(std::env::var("SIGBOT_TEST_DISCOVERY_ETCD_PASSWORD")?),
    };
    let settings = Fixture::settings();
    Fixture::verify(
        Arc::new(EtcdDiscovery::new(options.clone(), settings.clone())?),
        Arc::new(EtcdDiscovery::new(options.clone(), settings.clone())?),
        Arc::new(EtcdDiscovery::new(options, settings)?),
    )
    .await
}
