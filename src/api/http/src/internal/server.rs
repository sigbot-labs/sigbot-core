// SPDX-License-Identifier: GPL-3.0-only

use super::datafeed::DatafeedGrpcApi;
use anyhow::{ensure, Result};
use async_trait::async_trait;
use common_context::IProvider;
use sigbot_core::context::state::SigbotState;
use sigbot_core::transport::grpc::protocol::datafeed_server::DatafeedServer;
use std::{net::SocketAddr, sync::Arc, time::Duration};
use tokio::{net::TcpListener, sync::Mutex, task::JoinHandle};
use tokio_stream::wrappers::TcpListenerStream;

#[async_trait]
pub trait IInternalApi: IProvider {
    fn address(&self) -> SocketAddr;
}

pub struct TonicInternalApi {
    address: SocketAddr,
    task: Mutex<Option<JoinHandle<()>>>,
    shutdown: tokio_util::sync::CancellationToken,
}

impl TonicInternalApi {
    pub async fn bind(state: Arc<SigbotState>, address: &str) -> Result<Arc<Self>> {
        ensure!(
            state.authguard.is_configured(),
            "internal API requires Authguard verification"
        );
        let listener = TcpListener::bind(address).await?;
        let address = listener.local_addr()?;
        let shutdown = tokio_util::sync::CancellationToken::new();
        let service = DatafeedServer::new(DatafeedGrpcApi::new(state, shutdown.clone()))
            .max_decoding_message_size(2 * 1024 * 1024)
            .max_encoding_message_size(2 * 1024 * 1024);
        let task = tokio::spawn(async move {
            let readiness = common_telemetry::readiness::RuntimeReadiness::task("api.grpc");
            readiness.set(true);
            if let Err(error) = tonic::transport::Server::builder()
                .concurrency_limit_per_connection(32)
                .max_concurrent_streams(32)
                .timeout(Duration::from_secs(15))
                .add_service(service)
                .serve_with_incoming(TcpListenerStream::new(listener))
                .await
            {
                tracing::error!(%error, "internal API listener failed");
            }
        });
        Ok(Arc::new(Self {
            address,
            task: Mutex::new(Some(task)),
            shutdown,
        }))
    }
}

impl IInternalApi for TonicInternalApi {
    fn address(&self) -> SocketAddr {
        self.address
    }
}

#[async_trait]
impl IProvider for TonicInternalApi {
    async fn close(&self) -> Result<()> {
        self.shutdown.cancel();
        if let Some(task) = self.task.lock().await.take() {
            task.abort();
            let _ = task.await;
        }
        Ok(())
    }
}
