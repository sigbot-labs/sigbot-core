// SPDX-License-Identifier: GPL-3.0-only

use super::grpc::{protocol::*, GrpcTransport};
use anyhow::Result;
use async_trait::async_trait;
use common_context::IProvider;
use sigbot_types::datafeed::event::DatafeedEvent;
use sigbot_types::messager::envelope::DurableMessage;
use std::future::Future;
use std::time::Duration;
use tokio::sync::mpsc;
use tokio_stream::wrappers::ReceiverStream;

#[async_trait]
pub trait IRuntimeApi: IProvider {
    async fn ingest(&self, message: &DurableMessage<DatafeedEvent>) -> Result<DatafeedEvent>;
}

#[derive(Clone)]
pub struct RuntimeApiClient {
    transport: GrpcTransport,
}

impl RuntimeApiClient {
    pub fn new(endpoint: &str, token: &str, timeout: Duration) -> Result<Self> {
        Ok(Self {
            transport: GrpcTransport::new(endpoint, token, timeout)?,
        })
    }

    fn client(&self) -> datafeed_client::DatafeedClient<tonic::transport::Channel> {
        datafeed_client::DatafeedClient::new(self.transport.channel.clone())
            .max_decoding_message_size(2 * 1024 * 1024)
            .max_encoding_message_size(2 * 1024 * 1024)
    }

    pub async fn relay<F, Fut>(
        &self,
        identity: &DurableMessage<serde_json::Value>,
        publish: F,
        ready: impl Fn(bool) + Send,
    ) -> Result<()>
    where
        F: Fn(String, String) -> Fut + Send,
        Fut: Future<Output = Result<()>> + Send,
    {
        ready(false);
        let (sender, receiver) = mpsc::channel(1);
        sender
            .send(RelayRequest {
                message_json: serde_json::to_vec(identity)?,
                delivered: false,
            })
            .await?;
        let mut stream = self
            .client()
            .relay(self.transport.request(ReceiverStream::new(receiver)))
            .await?
            .into_inner();
        ready(true);
        while let Some(frame) = tokio::time::timeout(self.transport.timeout, stream.message()).await?? {
            let delivered = if frame.idle {
                tokio::time::sleep(Duration::from_millis(200)).await;
                false
            } else {
                publish(frame.topic, String::from_utf8(frame.envelope_json)?).await?;
                true
            };
            sender
                .send(RelayRequest {
                    message_json: Vec::new(),
                    delivered,
                })
                .await?;
        }
        Ok(())
    }
}

#[async_trait]
impl IRuntimeApi for RuntimeApiClient {
    async fn ingest(&self, message: &DurableMessage<DatafeedEvent>) -> Result<DatafeedEvent> {
        let mut request = self.transport.request(EventRequest {
            message_json: serde_json::to_vec(message)?,
        });
        request.set_timeout(self.transport.timeout);
        let response = self.client().ingest(request).await?.into_inner();
        Ok(serde_json::from_slice(&response.event_json)?)
    }
}

#[async_trait]
impl IProvider for RuntimeApiClient {
    async fn close(&self) -> Result<()> {
        Ok(())
    }
}
