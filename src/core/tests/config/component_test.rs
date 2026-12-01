use super::{StrategyNetworkMode, StrategyNetworkPolicy, StrategyProperties};
use serde_json::json;

#[test]
fn worker_namespaces_keep_the_tenant_identity_and_reject_invalid_prefixes() {
    let tenant = sigbot_types::Uuid::parse_str("0192f7b2-5c00-7000-8000-000000000001").unwrap();
    let mut workers = super::WorkerDeployProperties::default();
    assert_eq!(workers.namespace_for(tenant).unwrap(), format!("sigbot-t{tenant}"));
    workers.namespace_prefix = "e2e-sigbot-t".into();
    assert_eq!(workers.namespace_for(tenant).unwrap(), format!("e2e-sigbot-t{tenant}"));
    for prefix in ["", "-invalid", "Invalid", "x".repeat(28).as_str()] {
        workers.namespace_prefix = prefix.into();
        assert!(workers.namespace_for(tenant).is_err());
    }
}

#[test]
fn strategy_network_defaults_to_none_and_accepts_canonical_dual_stack_cidrs() {
    let strategy = StrategyProperties::default();
    assert_eq!(strategy.policy.network.mode, StrategyNetworkMode::None);
    strategy.policy.network.validate().unwrap();
    for value in [
        json!({"mode":"allowlist","allowed":["10.0.0.0/8", "2001:db8::/32"]}),
        json!({"mode":"denylist","denied":["169.254.169.254/32", "::/0"]}),
    ] {
        serde_json::from_value::<StrategyNetworkPolicy>(value)
            .unwrap()
            .validate()
            .unwrap();
    }
}

#[test]
fn strategy_network_rejects_ambiguous_modes_lists_and_unsupported_destinations() {
    for value in [
        json!({"mode":"disabled"}),
        json!({"mode":"allowlist","allowd":[]}),
        json!({"mode":"none","allowed":["0.0.0.0/0"]}),
        json!({"mode":"allowlist"}),
        json!({"mode":"denylist"}),
        json!({"mode":"allowlist","allowed":["10.0.0.0/8"],"denied":["10.0.0.1/32"]}),
        json!({"mode":"denylist","allowed":["10.0.0.0/8"],"denied":["10.0.0.1/32"]}),
        json!({"mode":"allowlist","allowed":["api.example.com"]}),
        json!({"mode":"allowlist","allowed":["https://example.com"]}),
        json!({"mode":"allowlist","allowed":["10.0.0.1:443"]}),
        json!({"mode":"allowlist","allowed":["10.1.2.3/8"]}),
        json!({"mode":"allowlist","allowed":["10.0.0.0/33"]}),
    ] {
        let result = serde_json::from_value::<StrategyNetworkPolicy>(value.clone())
            .map_err(anyhow::Error::from)
            .and_then(|policy| policy.validate());
        assert!(result.is_err(), "{value}");
    }
    let oversized = StrategyNetworkPolicy {
        mode: StrategyNetworkMode::Allowlist,
        allowed: vec!["10.0.0.0/8".into(); 129],
        denied: Vec::new(),
    };
    assert!(oversized.validate().is_err());
}
