use authguard_sdk_rust::sdk::authz::model::PolicyAccessRecord;
use authguard_sdk_rust::sdk::authz::sign_access_context;
use authguard_sdk_rust::sdk::authz::AccessContext;
use authguard_sdk_rust::sdk::authz::AccessContextInput;
use authguard_sdk_rust::sdk::authz::HeaderAccessContextResolver;
use authguard_sdk_rust::sdk::authz::ACCESS_CONTEXT_HEADER;
use authguard_sdk_rust::sdk::authz::SCOPE_TOKEN_HEADER;
use axum::http::HeaderMap;
use axum::http::HeaderValue;
use axum::http::Method;
use sigbot_core::config::authguard::AuthguardProperties;
use sigbot_core::context::authguard::AuthguardProvider;
use std::sync::Arc;
use std::time::Duration;
use std::time::SystemTime;
use std::time::UNIX_EPOCH;

struct Fixture;
impl Fixture {
    const KEY: &'static [u8] = b"sigbot-authguard-test-key-32-bytes-only";
    fn provider() -> AuthguardProvider {
        AuthguardProvider::with_resolver(
            AuthguardProperties::default(),
            Arc::new(HeaderAccessContextResolver::new(Self::KEY).unwrap()),
        )
    }
    fn context(tenant: &str, subject: &str) -> AccessContext {
        let resource = format!("urn:iam:default:sigbot:{tenant}:api/v1/workflows");
        AccessContext::new(
            AccessContextInput {
                principal_id: subject.into(),
                action: "sigbot:read".into(),
                resource_urn: resource.clone(),
                allow_resource_urns: vec![resource],
                deny_resource_urns: vec![],
                policies: vec![],
                policy_revision: 1,
            },
            SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_secs(),
            Duration::from_secs(60),
        )
    }
    fn headers(context: &AccessContext) -> HeaderMap {
        let mut headers = HeaderMap::new();
        headers.insert(
            ACCESS_CONTEXT_HEADER,
            HeaderValue::from_str(&sign_access_context(context, Self::KEY).unwrap()).unwrap(),
        );
        headers
    }
}

struct ScopeTokenFixture {
    encoded: String,
}

#[async_trait::async_trait]
impl authguard_sdk_rust::sdk::authz::ScopeTokenClient for ScopeTokenFixture {
    async fn resolve_scope(&self, token: &str) -> Result<String, authguard_sdk_rust::sdk::authz::AccessError> {
        if token == "isolated-scope-token" {
            Ok(self.encoded.clone())
        } else {
            Err(authguard_sdk_rust::sdk::authz::AccessError::InvalidContext(
                "invalid fixture token".into(),
            ))
        }
    }
}

#[tokio::test]
async fn rejects_conflicting_direct_context_and_scope_token_headers() {
    let provider = Fixture::provider();
    let mut headers = Fixture::headers(&Fixture::context("10", "alice"));
    assert!(provider
        .authenticate(&headers, &Method::GET, "/api/v1/workflows")
        .await
        .is_ok());
    headers.insert(SCOPE_TOKEN_HEADER, HeaderValue::from_static("opaque-context"));
    assert!(provider
        .authenticate(&headers, &Method::GET, "/api/v1/workflows")
        .await
        .is_err());
}

#[tokio::test]
async fn uses_the_selected_official_header_and_grpc_scope_resolvers() {
    let context = Fixture::context("10", "alice");
    let identity = Fixture::provider()
        .authenticate(&Fixture::headers(&context), &Method::GET, "/api/v1/workflows")
        .await
        .unwrap();
    assert_eq!(identity.principal_id(), "alice");
    let config = AuthguardProperties {
        provider: sigbot_core::config::authguard::AuthguardProviderKind::Grpc,
        ..Default::default()
    };
    let resolver = authguard_sdk_rust::sdk::authz::GrpcAccessContextResolver::new(Arc::new(ScopeTokenFixture {
        encoded: authguard_sdk_rust::sdk::authz::encode_access_context(&context).unwrap(),
    }));
    let provider = AuthguardProvider::with_resolver(config, Arc::new(resolver));
    let mut headers = HeaderMap::new();
    headers.insert(SCOPE_TOKEN_HEADER, HeaderValue::from_static("isolated-scope-token"));
    assert_eq!(
        provider
            .authenticate(&headers, &Method::GET, "/api/v1/workflows")
            .await
            .unwrap()
            .principal_id(),
        "alice"
    );
    assert!(provider
        .authenticate(&headers, &Method::GET, "/api/v1/other")
        .await
        .is_err());
    headers.insert(SCOPE_TOKEN_HEADER, HeaderValue::from_static("wrong-token"));
    assert!(provider
        .authenticate(&headers, &Method::GET, "/api/v1/workflows")
        .await
        .is_err());
}

#[tokio::test]
async fn identities_are_isolated_across_concurrent_requests() {
    let provider = Arc::new(Fixture::provider());
    let mut tasks = Vec::new();
    for index in 1..=32 {
        let provider = provider.clone();
        tasks.push(tokio::spawn(async move {
            let tenant = index.to_string();
            let context = Fixture::context(&tenant, &format!("user-{index}"));
            let identity = provider
                .authenticate(&Fixture::headers(&context), &Method::GET, "/api/v1/workflows")
                .await
                .unwrap();
            tokio::task::yield_now().await;
            assert_eq!(identity.tenant_id(), tenant);
            assert_eq!(identity.principal_id(), format!("user-{index}"));
        }));
    }
    for task in tasks {
        task.await.unwrap();
    }
}

#[tokio::test]
async fn rejects_signature_expiry_and_context_replay() {
    let provider = Fixture::provider();
    let context = Fixture::context("10", "alice");
    let headers = Fixture::headers(&context);
    assert!(provider
        .authenticate(&headers, &Method::POST, "/api/v1/workflows")
        .await
        .is_err());
    assert!(provider
        .authenticate(&headers, &Method::GET, "/api/v1/identity")
        .await
        .is_err());
    let mut headers = headers;
    headers.insert("x-sigbot-tenant-id", HeaderValue::from_static("11"));
    assert!(provider
        .authenticate(&headers, &Method::GET, "/api/v1/workflows")
        .await
        .is_err());
    let mut expired = context.clone();
    expired.issued_at_epoch_seconds = 1;
    expired.expires_at_epoch_seconds = 2;
    assert!(provider
        .authenticate(&Fixture::headers(&expired), &Method::GET, "/api/v1/workflows")
        .await
        .is_err());
    headers.insert(ACCESS_CONTEXT_HEADER, HeaderValue::from_static("agctx1.forged.invalid"));
    assert!(provider
        .authenticate(&headers, &Method::GET, "/api/v1/workflows")
        .await
        .is_err());
}

#[tokio::test]
async fn deny_overrides_allow_and_missing_context_fails_closed() {
    let provider = Fixture::provider();
    let mut context = Fixture::context("10", "alice");
    context.deny_resource_urns = context.allow_resource_urns.clone();
    assert!(provider
        .authenticate(&Fixture::headers(&context), &Method::GET, "/api/v1/workflows")
        .await
        .is_err());
    assert!(provider
        .authenticate(&HeaderMap::new(), &Method::GET, "/api/v1/workflows")
        .await
        .is_err());
}

struct GatewayFixture {
    key: jsonwebtoken::EncodingKey,
    environment: Vec<(&'static str, Option<std::ffi::OsString>)>,
}

impl GatewayFixture {
    fn new() -> Self {
        use base64::Engine;
        let key = openssl::pkey::PKey::from_rsa(openssl::rsa::Rsa::generate(2048).unwrap()).unwrap();
        let variables = [
            (
                "AUTHGUARD__SDK__AUTHZ__TOKEN_PUBLIC_KEY_BASE64",
                base64::engine::general_purpose::STANDARD.encode(key.public_key_to_pem().unwrap()),
            ),
            (
                "AUTHGUARD__AUTHZ__SCOPE_DELIVERY__DIRECT_CONTEXT_HMAC_KEY",
                String::from_utf8(Fixture::KEY.to_vec()).unwrap(),
            ),
        ];
        let environment = variables
            .iter()
            .map(|(name, _)| (*name, std::env::var_os(name)))
            .collect();
        for (name, value) in variables {
            std::env::set_var(name, value);
        }
        Self {
            key: jsonwebtoken::EncodingKey::from_rsa_pem(&key.private_key_to_pem_pkcs8().unwrap()).unwrap(),
            environment,
        }
    }

    fn headers(&self, claims: &serde_json::Value) -> HeaderMap {
        let mut headers = Fixture::headers(&Fixture::context("10", "alice"));
        let token = jsonwebtoken::encode(
            &jsonwebtoken::Header::new(jsonwebtoken::Algorithm::RS256),
            claims,
            &self.key,
        )
        .unwrap();
        headers.insert("authorization", format!("Bearer {token}").parse().unwrap());
        headers
    }
}

impl Drop for GatewayFixture {
    fn drop(&mut self) {
        for (name, value) in &self.environment {
            if let Some(value) = value {
                std::env::set_var(name, value);
            } else {
                std::env::remove_var(name);
            }
        }
    }
}

#[tokio::test]
async fn configured_receiver_requires_the_gateway_signature_application_and_same_principal() {
    let fixture = GatewayFixture::new();
    let provider = AuthguardProvider::from_config(&AuthguardProperties {
        enabled: true,
        ..Default::default()
    })
    .unwrap();
    let now = SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_secs();
    let claims = serde_json::json!({"iss":"authguard-authz","aud":"sigbot","sub":"alice","principal_id":"alice","authguardOrigin":true,"exp":now+60});
    assert!(provider
        .authenticate(&fixture.headers(&claims), &Method::GET, "/api/v1/workflows")
        .await
        .is_ok());
    for (field, value) in [
        ("aud", serde_json::json!("another-application")),
        ("iss", serde_json::json!("canonical-authentication-server")),
        ("authguardOrigin", serde_json::json!(false)),
        ("sub", serde_json::json!("bob")),
        ("exp", serde_json::json!(now - 1)),
    ] {
        let mut invalid = claims.clone();
        invalid[field] = value;
        assert!(
            provider
                .authenticate(&fixture.headers(&invalid), &Method::GET, "/api/v1/workflows")
                .await
                .is_err(),
            "accepted invalid {field}"
        );
    }
    let mut another = claims.clone();
    another["sub"] = serde_json::json!("bob");
    another["principal_id"] = serde_json::json!("bob");
    assert!(provider
        .authenticate(&fixture.headers(&another), &Method::GET, "/api/v1/workflows")
        .await
        .is_err());
    let mut forged = fixture.headers(&claims);
    let original = forged["authorization"].to_str().unwrap();
    let mut parts = original.split('.').map(str::to_owned).collect::<Vec<_>>();
    let replacement = if parts[2].starts_with('A') { "B" } else { "A" };
    parts[2].replace_range(..1, replacement);
    forged.insert("authorization", parts.join(".").parse().unwrap());
    assert!(provider
        .authenticate(&forged, &Method::GET, "/api/v1/workflows")
        .await
        .is_err());
    assert!(provider
        .authenticate(
            &Fixture::headers(&Fixture::context("10", "alice")),
            &Method::GET,
            "/api/v1/workflows"
        )
        .await
        .is_err());
}

#[tokio::test]
async fn policy_bound_workload_cannot_cross_environment_or_workflow() {
    let tenant = uuid::Uuid::now_v7();
    let workflow = uuid::Uuid::now_v7();
    let mut context = Fixture::context(&tenant.to_string(), "worker");
    context.action = "workflow.read".into();
    context.policies = vec![PolicyAccessRecord {
        urn: context.resource_urn.clone(),
        scope: context.action.clone(),
        method: Some("GET".into()),
        resource_filter: None,
        path_parameters: Default::default(),
        row_constraints: [("project_id".into(), workflow.to_string())].into(),
    }];
    let provider = AuthguardProvider::with_resolver(
        AuthguardProperties {
            service_env: Some("dev".into()),
            ..Default::default()
        },
        Arc::new(HeaderAccessContextResolver::new(Fixture::KEY).unwrap()),
    );
    let headers = Fixture::headers(&context);
    let identity = provider
        .authenticate(&headers, &Method::GET, "/api/v1/workflows")
        .await
        .unwrap();
    assert!(identity.require_workflow("dev", Some(workflow)).is_ok());
    assert!(identity.require_workflow("prod", Some(workflow)).is_err());
    assert!(identity.require_workflow("dev", Some(uuid::Uuid::now_v7())).is_err());
    assert!(provider
        .authenticate(&headers, &Method::POST, "/api/v1/workflows")
        .await
        .is_err());
}

#[tokio::test]
async fn standalone_authenticates_local_credentials_without_iam_context() {
    const TOKEN: &str = "standalone-test-credential-with-at-least-32-bytes";
    let tenant = uuid::Uuid::now_v7();
    let config = AuthguardProperties {
        provider: sigbot_core::config::authguard::AuthguardProviderKind::Grpc,
        service_tenant_id: Some(tenant),
        service_env: Some("dev".into()),
        service_principal_id: Some("local-operator".into()),
        ..Default::default()
    };
    let previous = std::env::var_os("SIGBOT_STANDALONE_TOKEN");
    std::env::set_var("SIGBOT_STANDALONE_TOKEN", TOKEN);
    let provider = AuthguardProvider::from_config(&config);
    if let Some(previous) = previous {
        std::env::set_var("SIGBOT_STANDALONE_TOKEN", previous);
    } else {
        std::env::remove_var("SIGBOT_STANDALONE_TOKEN");
    }
    let provider = provider.unwrap();
    let mut headers = HeaderMap::new();
    assert!(provider
        .authenticate(&headers, &Method::GET, "/api/v1/workflows")
        .await
        .is_err());
    headers.insert("authorization", format!("Bearer {TOKEN}").parse().unwrap());
    let identity = provider
        .authenticate(&headers, &Method::GET, "/api/v1/workflows")
        .await
        .unwrap();
    assert_eq!(identity.principal_id(), "local-operator");
    assert_eq!(identity.tenant_id(), tenant.to_string());
    assert!(identity.require_workflow("dev", None).is_ok());
    assert!(identity.require_workflow("prod", None).is_err());
    headers.insert("x-sigbot-tenant-id", uuid::Uuid::now_v7().to_string().parse().unwrap());
    assert!(provider
        .authenticate(&headers, &Method::GET, "/api/v1/workflows")
        .await
        .is_err());
    headers.remove("x-sigbot-tenant-id");
    headers.insert(
        "authorization",
        HeaderValue::from_static("Bearer invalid-local-credential"),
    );
    assert!(provider
        .authenticate(&headers, &Method::GET, "/api/v1/workflows")
        .await
        .is_err());
}
