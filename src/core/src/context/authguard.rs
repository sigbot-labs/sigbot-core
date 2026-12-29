//! Delegates authentication and policy grants to the official Authguard SDK.
use crate::config::authguard::AuthguardProperties;
use crate::config::authguard::AuthguardProviderKind;
use crate::context::identity::RequestIdentity;
use anyhow::ensure;
use anyhow::Result;
use authguard_sdk_rust::sdk::authz::GrpcAccessContextResolver;
use authguard_sdk_rust::sdk::authz::HeaderAccessContextResolver;
use authguard_sdk_rust::sdk::authz::HttpHeaderAccessFilter;
use authguard_sdk_rust::sdk::authz::IAccessContextResolver;
use authguard_sdk_rust::sdk::authz::{AccessGrantSet, AuthguardAuthzClient, RequestAccess};
use axum::http::Method;
use axum::http::{header, HeaderMap};
use std::sync::Arc;

pub struct AuthguardProvider {
    filter: Option<HttpHeaderAccessFilter>,
    config: AuthguardProperties,
    local_token: Option<[u8; 32]>,
}

impl AuthguardProvider {
    pub fn from_config(config: &AuthguardProperties) -> Result<Self> {
        if !config.enabled {
            let mut provider = Self::deny_all(config.clone());
            if let Ok(token) = std::env::var("SIGBOT_STANDALONE_TOKEN") {
                ensure!(token.len() >= 32, "standalone token must contain at least 32 bytes");
                config.message_scope()?;
                ensure!(
                    config.service_principal_id.as_ref().is_some_and(|id| !id.is_empty()),
                    "standalone principal required"
                );
                provider.local_token = Some(openssl::sha::sha256(token.as_bytes()));
            }
            return Ok(provider);
        }
        let resolver: Arc<dyn IAccessContextResolver> = match config.provider {
            AuthguardProviderKind::SignedHeader => Arc::new(HeaderAccessContextResolver::from_env()?),
            AuthguardProviderKind::Grpc => Arc::new(GrpcAccessContextResolver::from_env()?),
        };
        let client = AuthguardAuthzClient::new(vec![resolver]).for_application(&config.application_id)?;
        Ok(Self {
            config: config.clone(),
            filter: Some(client.for_http_filter()),
            local_token: None,
        })
    }

    pub fn with_resolver(config: AuthguardProperties, resolver: Arc<dyn IAccessContextResolver>) -> Self {
        Self {
            config,
            filter: Some(AuthguardAuthzClient::new(vec![resolver]).for_http_filter()),
            local_token: None,
        }
    }

    /// Workers have no HTTP authentication surface and need not receive gateway signing keys.
    /// An API host explicitly checks this before binding its listener.
    pub fn deny_all(config: AuthguardProperties) -> Self {
        Self {
            config,
            filter: None,
            local_token: None,
        }
    }
    pub fn is_configured(&self) -> bool {
        self.filter.is_some() || self.local_token.is_some()
    }

    pub async fn authenticate(&self, headers: &HeaderMap, method: &Method, path: &str) -> Result<RequestIdentity> {
        let access = if let Some(filter) = &self.filter {
            filter
                .enter_headers(headers)
                .await?
                .request_access()
                .cloned()
                .ok_or_else(|| anyhow::anyhow!("missing trusted Authguard context"))?
        } else {
            self.local_access(headers, method, path)?
        };
        let mut identity = RequestIdentity::new(access)?;
        identity.environment.clone_from(&self.config.service_env);
        let read = *method == Method::GET || *method == Method::HEAD;
        if identity.access.grants.policies.is_empty() {
            let action = if read { "sigbot:read" } else { "sigbot:write" };
            ensure!(identity.access.action == action, "action mismatch");
        } else {
            ensure!(
                identity
                    .access
                    .grants
                    .policies
                    .iter()
                    .all(|policy| policy.scope == identity.access.action
                        && policy
                            .method
                            .as_deref()
                            .is_none_or(|allowed| allowed == method.as_str())),
                "policy operation mismatch"
            );
        }
        ensure!(identity.resource.service == self.config.service, "service mismatch");
        ensure!(
            identity.resource.partition == self.config.partition,
            "partition mismatch"
        );
        ensure!(
            identity.resource.path_string() == path.trim_start_matches('/'),
            "request resource mismatch"
        );
        if let Some(tenant) = headers.get("x-sigbot-tenant-id") {
            ensure!(tenant.to_str()? == identity.tenant_id(), "tenant mismatch");
        }
        Ok(identity)
    }

    fn local_access(&self, headers: &HeaderMap, method: &Method, path: &str) -> Result<RequestAccess> {
        let expected = self
            .local_token
            .as_ref()
            .ok_or_else(|| anyhow::anyhow!("local authentication unavailable"))?;
        let token = headers
            .get(header::AUTHORIZATION)
            .and_then(|value| value.to_str().ok())
            .and_then(|value| value.strip_prefix("Bearer "))
            .ok_or_else(|| anyhow::anyhow!("local bearer token required"))?;
        ensure!(
            openssl::memcmp::eq(expected, &openssl::sha::sha256(token.as_bytes())),
            "invalid local token"
        );
        let scope = self.config.message_scope()?;
        let principal_id = self.config.service_principal_id.clone().unwrap_or_default();
        let prefix = format!(
            "urn:iam:{}:{}:{}",
            self.config.partition, self.config.service, scope.tenant_id
        );
        let resource_urn = format!("{prefix}:{}", path.trim_matches('/'));
        let action = if *method == Method::GET || *method == Method::HEAD {
            "sigbot:read"
        } else {
            "sigbot:write"
        }
        .into();
        let grants = AccessGrantSet::new(
            vec![resource_urn.clone(), format!("{prefix}:environment/{}/**", scope.env)],
            Vec::new(),
        );
        Ok(RequestAccess {
            principal_id,
            action,
            resource_urn,
            grants,
        })
    }
}
