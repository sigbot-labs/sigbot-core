// SPDX-License-Identifier: GPL-3.0-only

pub mod protocol {
    tonic::include_proto!("sigbot.internal.v1");
}

use anyhow::{ensure, Result};
use std::time::Duration;
use tonic::metadata::MetadataValue;
use tonic::transport::{Channel, ClientTlsConfig, Endpoint};

#[derive(Clone)]
pub struct GrpcTransport {
    pub channel: Channel,
    credential: MetadataValue<tonic::metadata::Ascii>,
    pub timeout: Duration,
}

impl GrpcTransport {
    pub fn new(endpoint: &str, token: &str, timeout: Duration) -> Result<Self> {
        ensure!(
            !token.is_empty() && timeout.as_millis() > 0,
            "internal API credential and deadline required"
        );
        let mut endpoint = Endpoint::from_shared(endpoint.to_owned())?
            .connect_timeout(timeout)
            .timeout(timeout);
        if endpoint.uri().scheme_str() == Some("https") {
            endpoint = endpoint.tls_config(ClientTlsConfig::new().with_native_roots())?;
        }
        Ok(Self {
            channel: endpoint.connect_lazy(),
            credential: format!("Bearer {token}").parse()?,
            timeout,
        })
    }

    pub fn request<T>(&self, body: T) -> tonic::Request<T> {
        let mut request = tonic::Request::new(body);
        request.metadata_mut().insert("authorization", self.credential.clone());
        request
    }
}
