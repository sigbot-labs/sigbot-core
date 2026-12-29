//! Typed runtime HTTP requests and delivery acknowledgements; no protobuf or business gRPC API.
use super::http::HttpTransport;
use anyhow::{Context, Result};
use async_trait::async_trait;
use authguard_sdk_rust::sdk::authn::workloadidentity::WorkloadIdentityClient;
use common_context::IProvider;
use futures::{SinkExt, StreamExt};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use sigbot_types::datafeed::event::DatafeedEvent;
use sigbot_types::messager::envelope::{DurableMessage, MessageEnvelope};
use sigbot_types::Uuid;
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
    pub const DATAFEED_PATH: &'static str = "/internal/datafeed";
    pub const DATAFEED_WORKFLOW_PATH: &'static str = "/internal/datafeed/workflows/{workflow_id}";
    pub const DATAFEED_WORKFLOW_RELAY_PATH: &'static str = "/internal/datafeed/workflows/{workflow_id}/relay";

    pub fn new(endpoint: &str, timeout: Duration) -> Result<Self> {
        Ok(Self {
            transport: HttpTransport::from_env(endpoint, timeout)?,
        })
    }

    pub fn with_workload_identity(
        endpoint: &str,
        timeout: Duration,
        identity: std::sync::Arc<WorkloadIdentityClient>,
    ) -> Result<Self> {
        Ok(Self {
            transport: HttpTransport::new(endpoint, timeout, identity)?,
        })
    }

    fn workflow_path(workflow_id: Option<Uuid>) -> Result<String> {
        let workflow_id = workflow_id.context("Datafeed workflow required")?;
        Ok(format!("{}/workflows/{workflow_id}", Self::DATAFEED_PATH))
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
        let path = Self::workflow_path(identity.workflow_id)?;
        let token = self.transport.access_token().await?;
        let mut request = self.transport.websocket(&format!("{path}/relay"), &token)?;
        request
            .headers_mut()
            .insert("traceparent", identity.traceparent.parse()?);
        let connected = tokio::time::timeout(
            self.transport.timeout,
            tokio_tungstenite::connect_async_tls_with_config(request, None, false, self.transport.connector.clone()),
        )
        .await?;
        let (mut socket, _) = match connected {
            Ok(connection) => connection,
            Err(error) => {
                if matches!(&error, tokio_tungstenite::tungstenite::Error::Http(response) if response.status().as_u16() == 401)
                {
                    self.transport.invalidate_access_token(&token).await;
                }
                return Err(error.into());
            }
        };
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
        let path = Self::workflow_path(message.workflow_id)?;
        let token = self.transport.access_token().await?;
        let response = self
            .transport
            .post(&path, &token)?
            .header("traceparent", &message.traceparent)
            .json(message)
            .send()
            .await?;
        if response.status().as_u16() == 401 {
            self.transport.invalidate_access_token(&token).await;
        }
        Ok(response.error_for_status()?.json().await?)
    }
}
#[async_trait]
impl IProvider for RuntimeApiClient {
    async fn close(&self) -> Result<()> {
        Ok(())
    }
}
