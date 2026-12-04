//! HTTP/WebSocket transport for runtime operations on the API's normal listener.
use anyhow::{ensure, Result};
use std::time::Duration;
use tokio_tungstenite::tungstenite::client::IntoClientRequest;

#[derive(Clone)]
pub(crate) struct HttpTransport {
    pub client: reqwest::Client,
    endpoint: url::Url,
    token: String,
    pub timeout: Duration,
}

impl HttpTransport {
    pub fn new(endpoint: &str, token: &str, timeout: Duration) -> Result<Self> {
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
        ensure!(
            !token.is_empty() && timeout.as_millis() > 0,
            "runtime credential and deadline required"
        );
        Ok(Self {
            client: reqwest::Client::builder()
                .connect_timeout(timeout)
                .timeout(timeout)
                .build()?,
            endpoint,
            token: token.to_owned(),
            timeout,
        })
    }

    pub fn post(&self, path: &str) -> Result<reqwest::RequestBuilder> {
        Ok(self.client.post(self.endpoint.join(path)?).bearer_auth(&self.token))
    }

    pub fn websocket(&self, path: &str) -> Result<tokio_tungstenite::tungstenite::http::Request<()>> {
        let mut endpoint = self.endpoint.join(path)?;
        let scheme = if endpoint.scheme() == "https" { "wss" } else { "ws" };
        endpoint
            .set_scheme(scheme)
            .map_err(|_| anyhow::anyhow!("invalid WebSocket endpoint"))?;
        let mut request = endpoint.as_str().into_client_request()?;
        request
            .headers_mut()
            .insert("authorization", format!("Bearer {}", self.token).parse()?);
        Ok(request)
    }
}
