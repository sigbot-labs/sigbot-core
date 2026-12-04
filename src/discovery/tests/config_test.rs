use sigbot_discovery::{DiscoveryConfig, RegistryOptions, ServiceInstance};
use std::collections::BTreeMap;

#[test]
fn registry_rejects_ambiguous_keys_and_invalid_ttls() {
    for name in ["", "service:{other}", "service/*", "with space"] {
        assert!(RegistryOptions::identifier(name).is_err());
    }
    let mut options = RegistryOptions::default();
    options.ttl_seconds = 0;
    assert!(options.validate().is_err());
    let instance = ServiceInstance {
        service: "controller".into(),
        instance_id: "replica-1".into(),
        endpoint: "http://user:password@host:9001".into(),
        metadata: BTreeMap::new(),
    };
    assert!(instance.validate().is_err());
}
#[test]
fn provider_configuration_is_strict_and_redacts_credentials() {
    let mut config = DiscoveryConfig::default();
    config.redis.password = Some("private-discovery-password".into());
    assert!(!format!("{config:?}").contains("private-discovery-password"));
    assert!(serde_json::from_value::<DiscoveryConfig>(serde_json::json!({"provider":"Unknown"})).is_err());
    assert!(serde_json::from_value::<DiscoveryConfig>(serde_json::json!({"unknown":true})).is_err());
    config.redis.nodes = vec!["redis://user:password@host:6379".into()];
    assert!(config.validate().is_err());
}
