//! HTTP/WebSocket transport for runtime operations on the API's normal listener.
use anyhow::{ensure, Result};
use authguard_sdk_rust::sdk::authn::{workloadidentity::WorkloadIdentityClient, AuthguardAuthnClient};
use rustls::pki_types::{pem::PemObject, CertificateDer};
use std::sync::Arc;
use std::time::Duration;
use tokio_tungstenite::tungstenite::client::IntoClientRequest;
use tokio_tungstenite::Connector;

#[derive(Clone)]
enum RuntimeCredentials {
    Local(Arc<str>),
    Workload(Arc<WorkloadIdentityClient>),
}

#[derive(Clone)]
pub(crate) struct HttpTransport {
    pub client: reqwest::Client,
    endpoint: url::Url,
    credentials: RuntimeCredentials,
    pub connector: Option<Connector>,
    pub timeout: Duration,
}

impl HttpTransport {
    pub fn from_env(endpoint: &str, timeout: Duration) -> Result<Self> {
        let credentials = if let Ok(token) = std::env::var("SIGBOT_STANDALONE_TOKEN") {
            ensure!(token.len() >= 32, "standalone token must contain at least 32 bytes");
            RuntimeCredentials::Local(token.into())
        } else {
            ensure!(
                std::env::var_os("AUTHGUARD__SDK__AUTHN__TOKEN_ENDPOINT").is_some(),
                "runtime authentication requires a standalone token or AuthGuard workload credentials"
            );
            RuntimeCredentials::Workload(AuthguardAuthnClient::from_env()?.for_workload_identity())
        };
        Self::with_credentials(endpoint, timeout, credentials)
    }

    pub fn new(endpoint: &str, timeout: Duration, credentials: Arc<WorkloadIdentityClient>) -> Result<Self> {
        Self::with_credentials(endpoint, timeout, RuntimeCredentials::Workload(credentials))
    }

    fn with_credentials(endpoint: &str, timeout: Duration, credentials: RuntimeCredentials) -> Result<Self> {
        let endpoint = url::Url::parse(endpoint)?;
        ensure!(
            matches!(endpoint.scheme(), "http" | "https")
                && endpoint.host_str().is_some()
                && endpoint.username().is_empty()
                && endpoint.password().is_none()
                && endpoint.query().is_none()
                && endpoint.fragment().is_none(),
            "invalid runtime HTTP endpoint"
        );
        ensure!(timeout.as_millis() > 0, "runtime deadline required");
        let mut client = reqwest::Client::builder()
            .redirect(reqwest::redirect::Policy::none())
            .connect_timeout(timeout)
            .timeout(timeout);
        let mut connector = None;
        if let Some(path) = std::env::var_os("AUTHGUARD__SDK__AUTHN__TLS_CA_FILE").filter(|path| !path.is_empty()) {
            let pem = std::fs::read(path)?;
            for certificate in reqwest::Certificate::from_pem_bundle(&pem)? {
                client = client.add_root_certificate(certificate);
            }
            let mut roots = rustls::RootCertStore::empty();
            for certificate in CertificateDer::pem_slice_iter(&pem) {
                roots.add(certificate?)?;
            }
            let tls = rustls::ClientConfig::builder_with_provider(Arc::new(rustls::crypto::ring::default_provider()))
                .with_safe_default_protocol_versions()?
                .with_root_certificates(roots)
                .with_no_client_auth();
            connector = Some(Connector::Rustls(Arc::new(tls)));
        }
        Ok(Self {
            client: client.build()?,
            endpoint,
            credentials,
            connector,
            timeout,
        })
    }

    pub async fn access_token(&self) -> Result<String> {
        match &self.credentials {
            RuntimeCredentials::Local(token) => Ok(token.to_string()),
            RuntimeCredentials::Workload(client) => Ok(client.get_access_token().await?),
        }
    }

    pub async fn invalidate_access_token(&self, token: &str) {
        if let RuntimeCredentials::Workload(client) = &self.credentials {
            client.invalidate_access_token(Some(token)).await;
        }
    }

    pub fn post(&self, path: &str, token: &str) -> Result<reqwest::RequestBuilder> {
        Ok(self.client.post(self.endpoint.join(path)?).bearer_auth(token))
    }

    pub fn websocket(&self, path: &str, token: &str) -> Result<tokio_tungstenite::tungstenite::http::Request<()>> {
        let mut endpoint = self.endpoint.join(path)?;
        let scheme = if endpoint.scheme() == "https" { "wss" } else { "ws" };
        endpoint
            .set_scheme(scheme)
            .map_err(|_| anyhow::anyhow!("invalid WebSocket endpoint"))?;
        let mut request = endpoint.as_str().into_client_request()?;
        request
            .headers_mut()
            .insert("authorization", format!("Bearer {token}").parse()?);
        Ok(request)
    }
}
