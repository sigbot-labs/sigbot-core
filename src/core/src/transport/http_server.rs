//! Shared HTTP listener with optional server TLS and graceful shutdown.
use crate::config::config::ServerTlsProperties;
use anyhow::Result;
use axum::Router;
use axum_server::tls_rustls::RustlsConfig;
use rustls::pki_types::{pem::PemObject, CertificateDer, PrivateKeyDer};
use std::{future::Future, sync::Arc, time::Duration};
use tokio::net::TcpListener;

pub struct HttpServer;

impl HttpServer {
    pub async fn serve(
        listener: TcpListener,
        router: Router,
        tls: Option<&ServerTlsProperties>,
        shutdown: impl Future<Output = ()> + Send + 'static,
    ) -> Result<()> {
        if let Some(tls) = tls {
            let certificates = tokio::fs::read(&tls.certificate_file).await?;
            let key = tokio::fs::read(&tls.private_key_file).await?;
            let mut config =
                rustls::ServerConfig::builder_with_provider(Arc::new(rustls::crypto::ring::default_provider()))
                    .with_safe_default_protocol_versions()?
                    .with_no_client_auth()
                    .with_single_cert(
                        CertificateDer::pem_slice_iter(&certificates).collect::<std::result::Result<Vec<_>, _>>()?,
                        PrivateKeyDer::from_pem_slice(&key)?,
                    )?;
            config.alpn_protocols = vec![b"h2".to_vec(), b"http/1.1".to_vec()];
            let handle = axum_server::Handle::new();
            let stopping = handle.clone();
            let waiter = tokio::spawn(async move {
                shutdown.await;
                stopping.graceful_shutdown(Some(Duration::from_secs(30)));
            });
            let result =
                axum_server::from_tcp_rustls(listener.into_std()?, RustlsConfig::from_config(Arc::new(config)))
                    .handle(handle)
                    .serve(router.into_make_service())
                    .await;
            waiter.abort();
            result?;
        } else {
            axum::serve(listener, router).with_graceful_shutdown(shutdown).await?;
        }
        Ok(())
    }
}
