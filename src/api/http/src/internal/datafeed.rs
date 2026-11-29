// SPDX-License-Identifier: GPL-3.0-only

use axum::http::Method;
use common_telemetry::tracing_context::MessageTrace;
use serde_json::Value;
use sigbot_core::context::state::SigbotState;
use sigbot_core::modules::datafeed::handler::datafeed::DatafeedHandler;
use sigbot_core::modules::messager::handler::messager::MessagerHandler;
use sigbot_core::transport::grpc::protocol::{datafeed_server::Datafeed, *};
use sigbot_types::datafeed::event::{DatafeedEvent, DatafeedPublication};
use sigbot_types::messager::envelope::{DurableMessage, MessageEnvelope, MessageKind};
use std::pin::Pin;
use std::sync::Arc;
use std::time::Duration;
use tokio::sync::mpsc;
use tokio_stream::{wrappers::ReceiverStream, Stream};
use tonic::{Request, Response, Status, Streaming};

#[derive(Clone)]
pub struct DatafeedGrpcApi {
    state: Arc<SigbotState>,
    shutdown: tokio_util::sync::CancellationToken,
    streams: Arc<tokio::sync::Semaphore>,
}

impl DatafeedGrpcApi {
    pub const AUTH_PATH: &'static str = "/internal/datafeed";

    pub fn new(state: Arc<SigbotState>, shutdown: tokio_util::sync::CancellationToken) -> Self {
        Self {
            state,
            shutdown,
            streams: Arc::new(tokio::sync::Semaphore::new(16)),
        }
    }

    async fn authorize<T>(
        &self,
        request: &Request<T>,
    ) -> Result<sigbot_core::context::identity::RequestIdentity, Status> {
        let token = request
            .metadata()
            .get("authorization")
            .and_then(|value| value.to_str().ok())
            .and_then(|value| value.strip_prefix("Bearer "))
            .ok_or_else(|| Status::unauthenticated("service credential required"))?;
        self.state
            .authguard
            .authenticate_bearer(token, &Method::POST, Self::AUTH_PATH)
            .await
            .map_err(|_| Status::unauthenticated("invalid service credential"))
    }

    async fn publication(
        &self,
        identity: &sigbot_core::context::identity::RequestIdentity,
        bytes: &[u8],
    ) -> Result<(DurableMessage<Value>, String), Status> {
        let message: DurableMessage<Value> =
            serde_json::from_slice(bytes).map_err(|_| Status::invalid_argument("invalid durable message"))?;
        message
            .validate()
            .map_err(|_| Status::invalid_argument("invalid message identity"))?;
        let workflow = message
            .workflow_id
            .ok_or_else(|| Status::invalid_argument("workflow required"))?;
        identity
            .require_tenant(message.scope.tenant_id)
            .and_then(|_| identity.require_workflow(&message.scope.env, Some(workflow)))
            .map_err(|_| Status::permission_denied("workflow scope denied"))?;
        if message.kind != MessageKind::Event || message.target_node_id.is_some() {
            return Err(Status::invalid_argument("source event required"));
        }
        let source = message.payload["source"]
            .as_str()
            .filter(|source| {
                !source.is_empty()
                    && source.len() <= 64
                    && source
                        .bytes()
                        .all(|c| c.is_ascii_alphanumeric() || matches!(c, b'_' | b'-'))
            })
            .ok_or_else(|| Status::invalid_argument("source required"))?;
        let pool = self
            .state
            .postgres_pool()
            .await
            .map_err(|_| Status::unavailable("runtime database unavailable"))?;
        if !sigbot_core::modules::datafeed::handler::datafeed::DatafeedHandler::authorized_node(
            &pool,
            &message.scope,
            workflow,
            &message.run_id,
            message.node_id,
        )
        .await
        .map_err(|_| Status::unavailable("workflow lookup unavailable"))?
        {
            return Err(Status::permission_denied("active Datafeed node required"));
        }
        let producer = format!(
            "datafeed:{}:{}:{}:{}:{source}",
            message.scope.env, message.scope.tenant_id, workflow, message.node_id
        );
        Ok((message, producer))
    }

    fn failure(error: anyhow::Error) -> Status {
        tracing::warn!(%error, "internal Datafeed operation failed");
        Status::unavailable("datafeed operation could not commit")
    }

    async fn relay_pending(
        &self,
        message: DurableMessage<Value>,
        producer: String,
        mut incoming: Streaming<RelayRequest>,
        sender: mpsc::Sender<Result<RelayResponse, Status>>,
    ) -> Result<(), Status> {
        let pool = self.state.postgres_pool().await.map_err(Self::failure)?;
        let handler = MessagerHandler::new(pool);
        let started = std::time::Instant::now();
        loop {
            if started.elapsed() >= Duration::from_secs(30) || self.shutdown.is_cancelled() {
                return Ok(());
            }
            let mut pending = handler.claim(&producer).await.map_err(Self::failure)?;
            let frame = if let Some(pending) = pending.as_mut() {
                let attempt = pending.attempt();
                let topic = pending.topic().to_owned();
                let durable = pending.message_mut();
                // Stable producer ids may retain older runs, all within the authorized Workflow.
                if durable.scope != message.scope
                    || durable.workflow_id != message.workflow_id
                    || durable.node_id != message.node_id
                {
                    return Err(Status::permission_denied("outbox owner mismatch"));
                }
                if attempt > durable.attempt_no as i32 {
                    durable.attempt_no = (attempt - 1)
                        .try_into()
                        .map_err(|_| Status::internal("invalid stored attempt"))?;
                    durable
                        .retry(
                            MessageTrace::child("datafeed.rpc.retry", &durable.traceparent).traceparent(),
                            chrono::Utc::now(),
                        )
                        .map_err(Self::failure)?;
                }
                let envelope = MessageEnvelope::from_durable(durable.clone()).map_err(Self::failure)?;
                RelayResponse {
                    topic,
                    envelope_json: serde_json::to_vec(&envelope)
                        .map_err(|_| Status::internal("invalid stored message"))?,
                    idle: false,
                }
            } else {
                RelayResponse {
                    topic: String::new(),
                    envelope_json: Vec::new(),
                    idle: true,
                }
            };
            if sender.send(Ok(frame)).await.is_err() {
                return Ok(());
            }
            let ack = tokio::select! {
                _ = self.shutdown.cancelled() => return Ok(()),
                ack = tokio::time::timeout(Duration::from_secs(15), incoming.message()) => ack
                    .map_err(|_| Status::deadline_exceeded("broker confirmation deadline"))??,
            };
            let Some(ack) = ack else {
                return Ok(());
            };
            if !ack.message_json.is_empty() {
                return Err(Status::invalid_argument("relay identity is immutable"));
            }
            if let Some(pending) = pending {
                pending.complete(ack.delivered).await.map_err(Self::failure)?;
            }
        }
    }
}

#[tonic::async_trait]
impl Datafeed for DatafeedGrpcApi {
    #[tracing::instrument(skip_all, fields(component = "api.grpc.datafeed", operation = "ingest"))]
    async fn ingest(&self, request: Request<EventRequest>) -> Result<Response<EventResponse>, Status> {
        let identity = self.authorize(&request).await?;
        let (message, producer) = self.publication(&identity, &request.into_inner().message_json).await?;
        let event: DatafeedEvent =
            serde_json::from_value(message.payload).map_err(|_| Status::invalid_argument("invalid data event"))?;
        if event.event_time != message.event_time || event.available_time != message.available_time {
            return Err(Status::invalid_argument("source timestamps differ from the envelope"));
        }
        let pool = self.state.postgres_pool().await.map_err(Self::failure)?;
        let handler = DatafeedHandler::from_pool(pool);
        let event = handler
            .ingest(
                &DatafeedPublication {
                    scope: &message.scope,
                    workflow_id: message.workflow_id.unwrap(),
                    node_id: message.node_id,
                    run_id: &message.run_id,
                    producer: &producer,
                    traceparent: &message.traceparent,
                },
                event,
            )
            .await
            .map_err(Self::failure)?;
        Ok(Response::new(EventResponse {
            event_json: serde_json::to_vec(&event).map_err(|_| Status::internal("event serialization failed"))?,
        }))
    }

    type RelayStream = Pin<Box<dyn Stream<Item = Result<RelayResponse, Status>> + Send>>;
    #[tracing::instrument(skip_all, fields(component = "api.grpc.datafeed", operation = "relay"))]
    async fn relay(&self, request: Request<Streaming<RelayRequest>>) -> Result<Response<Self::RelayStream>, Status> {
        let identity = self.authorize(&request).await?;
        let permit = self
            .streams
            .clone()
            .try_acquire_owned()
            .map_err(|_| Status::resource_exhausted("relay capacity reached"))?;
        let mut incoming = request.into_inner();
        let first = tokio::time::timeout(Duration::from_secs(5), incoming.message())
            .await
            .map_err(|_| Status::deadline_exceeded("relay identity deadline"))??
            .ok_or_else(|| Status::invalid_argument("relay identity required"))?;
        let (message, producer) = self.publication(&identity, &first.message_json).await?;
        let (sender, receiver) = mpsc::channel(1);
        let service = self.clone();
        tokio::spawn(async move {
            let _permit = permit;
            if let Err(error) = service.relay_pending(message, producer, incoming, sender.clone()).await {
                let _ = sender.send(Err(error)).await;
            }
        });
        Ok(Response::new(Box::pin(ReceiverStream::new(receiver))))
    }
}
