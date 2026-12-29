use super::{AppConfigProperties, ConfigLoader, StorageProvider};
use serde_json::json;

#[test]
fn internal_api_requires_bounded_configuration_and_secret_references() {
    let mut api = super::InternalApiProperties::default();
    assert!(api.enabled);
    api.validate().unwrap();
    api.timeout_seconds = 0;
    assert!(api.validate().is_err());
    api.timeout_seconds = 10;
    api.endpoint = "http://user:password@api.internal:9000".into();
    assert!(api.validate().is_err());
    api.endpoint = "http://api.internal:9000".into();
    assert!(
        serde_json::from_value::<super::InternalApiProperties>(json!({"token_secret":"runtime_api_token"})).is_err()
    );
    assert!(serde_json::from_value::<super::InternalApiProperties>(json!({"unexpected":true})).is_err());
}
#[test]
fn only_canonical_snake_case_keys_are_accepted() {
    let tenant = "0192f7b2-5c00-7000-8000-000000000501";
    let input =
        json!({"service_name":"sigbot-test","server":{"context_path":"/"},"authguard":{"service_tenant_id":tenant}});
    let normalized = ConfigLoader::normalize(input).unwrap();
    let config = config::Config::builder()
        .add_source(config::File::from_str(
            &serde_json::to_string(&AppConfigProperties::default()).unwrap(),
            config::FileFormat::Json,
        ))
        .add_source(config::File::from_str(
            &normalized.to_string(),
            config::FileFormat::Json,
        ))
        .build()
        .unwrap();
    let result: AppConfigProperties = config.try_deserialize().unwrap();
    assert_eq!(result.service_name, "sigbot-test");
    assert_eq!(
        result.authguard.service_tenant_id.map(|id| id.to_string()),
        Some(tenant.into())
    );
    assert!(ConfigLoader::normalize(json!({"service-name":"one","service_name":"two"})).is_err());
}
#[test]
fn unknown_keys_are_rejected_and_placeholder_defaults_are_explicit() {
    let mut value = serde_json::to_value(AppConfigProperties::default()).unwrap();
    value["unexpected"] = json!(true);
    assert!(serde_json::from_value::<AppConfigProperties>(value).is_err());
    assert_eq!(
        ConfigLoader::normalize(json!("${SIGBOT_TEST_UNSET_CONFIG_VALUE:fallback}")).unwrap(),
        json!("fallback")
    );
    assert!(ConfigLoader::normalize(json!("${SIGBOT_TEST_UNSET_CONFIG_VALUE}")).is_err());
}

#[test]
fn builtin_mcp_configuration_is_retired_in_favor_of_external_openapi_generation() {
    let mut value = serde_json::to_value(AppConfigProperties::default()).unwrap();
    assert!(value["services"]["platform"]["api"].get("mcp").is_none());
    value["services"]["platform"]["api"]["mcp"] = json!({"enabled":true});
    assert!(serde_json::from_value::<AppConfigProperties>(value).is_err());
}

#[test]
fn shipped_configuration_accepts_nested_environment_overrides() {
    let defaults = serde_json::to_string(&AppConfigProperties::default()).unwrap();
    let file = config::Config::builder()
        .add_source(config::File::from_str(
            include_str!("../../../../etc/sigbot.yaml"),
            config::FileFormat::Yaml,
        ))
        .build()
        .unwrap();
    let normalized = ConfigLoader::normalize(file.try_deserialize().unwrap()).unwrap();
    let environment = std::collections::HashMap::from([
        ("SIGBOT__MGMT__PORT".to_owned(), "19490".to_owned()),
        ("SIGBOT__MGMT__OTEL__ENABLED".to_owned(), "false".to_owned()),
        ("SIGBOT__STORAGE__PROVIDER".to_owned(), "Postgres".to_owned()),
        ("SIGBOT_CFG_VERBOSE".to_owned(), "false".to_owned()),
    ]);
    let mut environment: serde_json::Value = config::Config::builder()
        .add_source(
            config::Environment::with_prefix("SIGBOT")
                .separator("__")
                .prefix_separator("__")
                .source(Some(environment)),
        )
        .build()
        .unwrap()
        .try_deserialize()
        .unwrap();
    environment = ConfigLoader::normalize(environment).unwrap();
    let value = config::Config::builder()
        .add_source(config::File::from_str(&defaults, config::FileFormat::Json))
        .add_source(config::File::from_str(
            &normalized.to_string(),
            config::FileFormat::Json,
        ))
        .add_source(config::File::from_str(
            &environment.to_string(),
            config::FileFormat::Json,
        ))
        .build()
        .unwrap();
    let typed = ConfigLoader::deserialize(value).unwrap();
    assert_eq!(typed.mgmt.port, 19490);
    assert!(!typed.mgmt.otel.enabled);
    assert_eq!(typed.storage.provider, StorageProvider::Postgres);
    assert_eq!(typed.services.component.strategy.unwrap().run_mode, "V2");
}

#[test]
fn embedded_strategy_rejects_obsolete_worker_executable_configuration() {
    assert!(
        serde_json::from_value::<super::StrategyProperties>(json!({"worker_binary":"/opt/sigbot/worker"})).is_err()
    );
    assert_eq!(super::StrategyProperties::default().run_mode, "V2");
}

#[test]
fn strategy_network_environment_overrides_yaml_and_is_validated_at_startup() {
    let environment = ConfigLoader::normalize_environment(json!({
        "services":{"component":{"strategy":{"policy":{"network":{
            "mode":"allowlist","allowed":"10.0.0.0/8, 2001:db8::/32", "denied":""
        }}}}}
    }))
    .unwrap();
    let source = config::Config::builder()
        .add_source(config::File::from_str(
            &serde_json::to_string(&AppConfigProperties::default()).unwrap(),
            config::FileFormat::Json,
        ))
        .add_source(config::File::from_str(
            "services:\n  component:\n    strategy:\n      policy:\n        network:\n          mode: none",
            config::FileFormat::Yaml,
        ))
        .add_source(config::File::from_str(
            &environment.to_string(),
            config::FileFormat::Json,
        ))
        .build()
        .unwrap();
    let mut properties = ConfigLoader::deserialize(source).unwrap();
    let network = &properties.services.component.strategy.as_ref().unwrap().policy.network;
    assert_eq!(network.allowed, vec!["10.0.0.0/8", "2001:db8::/32"]);
    super::AppConfig {
        inner: properties.clone(),
    }
    .validate()
    .unwrap();
    properties
        .services
        .component
        .strategy
        .as_mut()
        .unwrap()
        .policy
        .network
        .allowed
        .clear();
    assert!(super::AppConfig { inner: properties }.validate().is_err());
}

#[test]
fn storage_accepts_only_the_canonical_section_and_provider_key() {
    let canonical = ConfigLoader::normalize(
        json!({"storage": {"provider": "SQLite", "sqlite": {"dir": "/tmp/sigbot-config-test"}}}),
    )
    .unwrap();
    let merged = config::Config::builder()
        .add_source(config::File::from_str(
            &serde_json::to_string(&AppConfigProperties::default()).unwrap(),
            config::FileFormat::Json,
        ))
        .add_source(config::File::from_str(&canonical.to_string(), config::FileFormat::Json))
        .build()
        .unwrap();
    let properties = ConfigLoader::deserialize(merged).unwrap();
    assert_eq!(properties.storage.provider, StorageProvider::SQLite);
    for obsolete in [
        json!({"database": {"provider": "SQLite"}}),
        json!({"storage": {"type": "SQLite"}}),
        json!({"storage": {"db_type": "SQLite"}}),
    ] {
        let source = config::Config::builder()
            .add_source(config::File::from_str(&obsolete.to_string(), config::FileFormat::Json))
            .build()
            .unwrap();
        assert!(ConfigLoader::deserialize(source).is_err());
    }
}

#[test]
fn redis_nodes_environment_override_is_typed_without_parsing_other_strings() {
    let environment = config::Config::builder()
        .add_source(
            config::Environment::with_prefix("SIGBOT")
                .separator("__")
                .prefix_separator("__")
                .source(Some(std::collections::HashMap::from([
                    (
                        "SIGBOT__CACHE__REDIS__NODES".to_owned(),
                        "redis://redis-0:6379,redis://redis-1:6379".to_owned(),
                    ),
                    (
                        "SIGBOT__SECRETS__VALUES__NUMERIC_PASSWORD".to_owned(),
                        "123456".to_owned(),
                    ),
                ]))),
        )
        .build()
        .unwrap()
        .try_deserialize()
        .unwrap();
    let normalized = ConfigLoader::normalize_environment(environment).unwrap();
    assert_eq!(
        normalized.pointer("/cache/redis/nodes").unwrap(),
        &json!(["redis://redis-0:6379", "redis://redis-1:6379"])
    );
    assert_eq!(
        normalized.pointer("/secrets/values/numeric_password").unwrap(),
        "123456"
    );
}

#[test]
fn flattened_postgres_tls_environment_flags_are_typed_without_coercing_secrets() {
    for enabled in [false, true] {
        let normalized = ConfigLoader::normalize_environment(json!({
            "storage":{"postgres":{"use_ssl":enabled.to_string()}},
            "llm":{"vecdb":{"pg_vector":{"use_ssl":enabled.to_string()}}},
            "secrets":{"values":{"flag_password":"false"}}
        }))
        .unwrap();
        let source = config::Config::builder()
            .add_source(config::File::from_str(
                &serde_json::to_string(&AppConfigProperties::default()).unwrap(),
                config::FileFormat::Json,
            ))
            .add_source(config::File::from_str(
                &normalized.to_string(),
                config::FileFormat::Json,
            ))
            .build()
            .unwrap();
        let properties = ConfigLoader::deserialize(source).unwrap();
        assert_eq!(properties.storage.postgres.use_ssl, enabled);
        assert_eq!(properties.llm.vecdb.pg_vector.use_ssl, enabled);
        assert_eq!(normalized["secrets"]["values"]["flag_password"], "false");
    }
    assert!(ConfigLoader::normalize_environment(json!({"storage":{"postgres":{"use_ssl":"invalid"}}})).is_err());
}

#[test]
fn oauth_discovery_supports_typed_environment_overrides_and_rejects_unsafe_urls() {
    let environment = serde_json::json!({"authguard":{"oauth":{"issuer":"https://authority.example.test/","discovery_url":"https://authority.example.test/.well-known/openid-configuration","scopes":"sigbot:read,sigbot:write"}}});
    let normalized = ConfigLoader::normalize_environment(environment).unwrap();
    let oauth: crate::config::authguard::OAuthDiscoveryProperties =
        serde_json::from_value(normalized["authguard"]["oauth"].clone()).unwrap();
    oauth.validate().unwrap();
    assert_eq!(oauth.scopes, vec!["sigbot:read", "sigbot:write"]);
    for url in [
        "http://public.example.test/",
        "https://user:password@example.test/",
        "https://example.test/#fragment",
    ] {
        assert!(crate::config::authguard::OAuthDiscoveryProperties::validate_url(url).is_err());
    }
}

#[test]
fn explicit_yaml_path_is_required_and_errors_do_not_expose_values() {
    let directory = std::env::temp_dir().join(format!("sigbot-config-{}", sigbot_types::Uuid::now_v7()));
    std::fs::create_dir(&directory).unwrap();
    let path = directory.join("runtime.yaml");
    assert!(ConfigLoader::load(&path).is_err());
    std::fs::write(
        &path,
        "service_name: yaml-startup\nservices:\n  component:\n    messager:\n      provider: LOCAL\n    wallet: {}\n",
    )
    .unwrap();
    let config = ConfigLoader::load(&path).unwrap();
    assert_eq!(config.service_name, "yaml-startup");
    assert_eq!(config.services.component.messager.provider.as_str(), "LOCAL");
    std::fs::write(&path, "services:\n  component:\n    typo: sensitive-value\n").unwrap();
    let error = ConfigLoader::load(&path).unwrap_err().to_string();
    assert!(!error.contains("sensitive-value"));
    std::fs::remove_dir_all(directory).unwrap();
}
