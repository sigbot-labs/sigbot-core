//! Typed runtime HTTP requests and delivery acknowledgements; no protobuf or business gRPC API.
use super::http::HttpTransport;
use anyhow::Result;
use async_trait::async_trait;
use common_context::IProvider;
use futures::{SinkExt, StreamExt};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use sigbot_types::datafeed::event::DatafeedEvent;
use sigbot_types::messager::envelope::{DurableMessage, MessageEnvelope};
use std::{future::Future, time::Duration};
use tokio_tungstenite::tungstenite::Message;

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RelayFrame {
    pub topic: String,
    pub envelope: Option<MessageEnvelope<Value>>,
}
#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RelayConfirmation {
    pub delivered: bool,
}

#[async_trait]
pub trait IRuntimeApi: IProvider {
    async fn ingest(&self, message: &DurableMessage<DatafeedEvent>) -> Result<DatafeedEvent>;
}

#[derive(Clone)]
pub struct RuntimeApiClient {
    transport: HttpTransport,
}

impl RuntimeApiClient {
    pub fn new(endpoint: &str, token: &str, timeout: Duration) -> Result<Self> {
        Ok(Self {
            transport: HttpTransport::new(endpoint, token, timeout)?,
        })
    }

    pub async fn relay<F, Fut>(
        &self,
        identity: &DurableMessage<Value>,
        publish: F,
        ready: impl Fn(bool) + Send,
    ) -> Result<()>
    where
        F: Fn(String, String) -> Fut + Send,
        Fut: Future<Output = Result<()>> + Send,
    {
        ready(false);
        let mut request = self.transport.websocket("/internal/datafeed/relay")?;
        request
            .headers_mut()
            .insert("traceparent", identity.traceparent.parse()?);
        let (mut socket, _) =
            tokio::time::timeout(self.transport.timeout, tokio_tungstenite::connect_async(request)).await??;
        socket
            .send(Message::Text(serde_json::to_string(identity)?.into()))
            .await?;
        let mut confirmed = false;
        let result: Result<()> = async {
            while let Some(message) = tokio::time::timeout(self.transport.timeout, socket.next()).await? {
                let message = message?;
                match message {
                    Message::Text(text) => {
                        let frame: RelayFrame = serde_json::from_str(&text)?;
                        if !confirmed {
                            ready(true);
                            confirmed = true;
                        }
                        let delivered = if let Some(envelope) = frame.envelope {
                            publish(frame.topic, serde_json::to_string(&envelope)?).await?;
                            true
                        } else {
                            tokio::time::sleep(Duration::from_millis(200)).await;
                            false
                        };
                        socket
                            .send(Message::Text(
                                serde_json::to_string(&RelayConfirmation { delivered })?.into(),
                            ))
                            .await?;
                    }
                    Message::Ping(bytes) => socket.send(Message::Pong(bytes)).await?,
                    Message::Close(_) => break,
                    _ => anyhow::bail!("unexpected runtime relay frame"),
                }
            }
            Ok(())
        }
        .await;
        ready(false);
        result
    }
}

#[async_trait]
impl IRuntimeApi for RuntimeApiClient {
    async fn ingest(&self, message: &DurableMessage<DatafeedEvent>) -> Result<DatafeedEvent> {
        Ok(self
            .transport
            .post("/internal/datafeed")?
            .header("traceparent", &message.traceparent)
            .json(message)
            .send()
            .await?
            .error_for_status()?
            .json()
            .await?)
    }
}
#[async_trait]
impl IProvider for RuntimeApiClient {
    async fn close(&self) -> Result<()> {
        Ok(())
    }
}
