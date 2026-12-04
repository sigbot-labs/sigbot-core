//! Authenticated runtime HTTP ingestion and WebSocket relay on the existing API listener.
use axum::{
    extract::{
        ws::{Message, WebSocket},
        State, WebSocketUpgrade,
    },
    http::{HeaderMap, Method, StatusCode},
    response::{IntoResponse, Response},
    routing::{get, post},
    Json, Router,
};
use common_telemetry::tracing_context::MessageTrace;
use serde_json::{json, Value};
use sigbot_core::{
    context::{identity::RequestIdentity, state::SigbotState},
    modules::{datafeed::handler::datafeed::DatafeedHandler, messager::handler::messager::MessagerHandler},
    transport::runtime::{RelayConfirmation, RelayFrame},
};
use sigbot_types::{
    datafeed::event::{DatafeedEvent, DatafeedPublication},
    messager::envelope::{DurableMessage, MessageEnvelope, MessageKind},
};
use std::{
    sync::Arc,
    time::{Duration, Instant},
};
use tracing::Instrument;

type Failure = (StatusCode, Json<Value>);
#[derive(Clone)]
pub struct DatafeedHttpApi {
    state: Arc<SigbotState>,
    streams: Arc<tokio::sync::Semaphore>,
}

impl DatafeedHttpApi {
    pub const AUTH_PATH: &'static str = "/internal/datafeed";
    pub fn router(state: SigbotState) -> Router {
        Router::new()
            .route(Self::AUTH_PATH, post(Self::ingest))
            .route("/internal/datafeed/relay", get(Self::relay))
            .layer(
                tower_http::trace::TraceLayer::new_for_http()
                    .make_span_with(crate::http::SigbotPlatformApiServer::request_span),
            )
            .with_state(Self {
                state: Arc::new(state),
                streams: Arc::new(tokio::sync::Semaphore::new(16)),
            })
    }
    fn error(status: StatusCode, message: &str) -> Failure {
        (status, Json(json!({"message":message})))
    }
    fn failure(error: anyhow::Error) -> Failure {
        tracing::warn!(%error, "runtime Datafeed operation failed");
        Self::error(StatusCode::SERVICE_UNAVAILABLE, "Datafeed operation could not commit")
    }
    async fn authorize(&self, headers: &HeaderMap) -> Result<RequestIdentity, Failure> {
        let token = headers
            .get("authorization")
            .and_then(|v| v.to_str().ok())
            .and_then(|v| v.strip_prefix("Bearer "))
            .ok_or_else(|| Self::error(StatusCode::UNAUTHORIZED, "service credential required"))?;
        self.state
            .authguard
            .authenticate_bearer(token, &Method::POST, Self::AUTH_PATH)
            .await
            .map_err(|_| Self::error(StatusCode::UNAUTHORIZED, "invalid service credential"))
    }
    async fn publication(
        &self,
        identity: &RequestIdentity,
        message: DurableMessage<Value>,
    ) -> Result<(DurableMessage<Value>, String), Failure> {
        message
            .validate()
            .map_err(|_| Self::error(StatusCode::BAD_REQUEST, "invalid message identity"))?;
        let workflow = message
            .workflow_id
            .ok_or_else(|| Self::error(StatusCode::BAD_REQUEST, "workflow required"))?;
        identity
            .require_tenant(message.scope.tenant_id)
            .and_then(|_| identity.require_workflow(&message.scope.env, Some(workflow)))
            .map_err(|_| Self::error(StatusCode::FORBIDDEN, "workflow scope denied"))?;
        if message.kind != MessageKind::Event || message.target_node_id.is_some() {
            return Err(Self::error(StatusCode::BAD_REQUEST, "source event required"));
        }
        let source = message.payload["source"]
            .as_str()
            .filter(|s| {
                !s.is_empty()
                    && s.len() <= 64
                    && s.bytes().all(|c| c.is_ascii_alphanumeric() || matches!(c, b'_' | b'-'))
            })
            .ok_or_else(|| Self::error(StatusCode::BAD_REQUEST, "source required"))?;
        let pool = self.state.postgres_pool().await.map_err(Self::failure)?;
        if !DatafeedHandler::authorized_node(&pool, &message.scope, workflow, &message.run_id, message.node_id)
            .await
            .map_err(Self::failure)?
        {
            return Err(Self::error(StatusCode::FORBIDDEN, "active Datafeed node required"));
        }
        let producer = format!(
            "datafeed:{}:{}:{}:{}:{source}",
            message.scope.env, message.scope.tenant_id, workflow, message.node_id
        );
        Ok((message, producer))
    }
    async fn ingest(
        State(api): State<Self>,
        headers: HeaderMap,
        Json(message): Json<DurableMessage<Value>>,
    ) -> Result<Json<DatafeedEvent>, Failure> {
        let identity = api.authorize(&headers).await?;
        let (message, producer) = api.publication(&identity, message).await?;
        let event: DatafeedEvent = serde_json::from_value(message.payload)
            .map_err(|_| Self::error(StatusCode::BAD_REQUEST, "invalid data event"))?;
        if event.event_time != message.event_time || event.available_time != message.available_time {
            return Err(Self::error(
                StatusCode::BAD_REQUEST,
                "source timestamps differ from envelope",
            ));
        }
        let pool = api.state.postgres_pool().await.map_err(Self::failure)?;
        let event = DatafeedHandler::from_pool(pool)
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
        Ok(Json(event))
    }
    async fn relay(
        State(api): State<Self>,
        headers: HeaderMap,
        upgrade: WebSocketUpgrade,
    ) -> Result<Response, Failure> {
        let identity = api.authorize(&headers).await?;
        let permit = api
            .streams
            .clone()
            .try_acquire_owned()
            .map_err(|_| Self::error(StatusCode::TOO_MANY_REQUESTS, "relay capacity reached"))?;
        let span = tracing::Span::current();
        Ok(upgrade
            .max_message_size(2 * 1024 * 1024)
            .max_frame_size(2 * 1024 * 1024)
            .on_upgrade(move |mut socket| {
                async move {
                    let _permit = permit;
                    if let Err(error) = api.relay_pending(&identity, &mut socket).await {
                        tracing::warn!(%error,"runtime relay ended before confirmation");
                        let _ = socket.send(Message::Close(None)).await;
                    }
                }
                .instrument(span)
            })
            .into_response())
    }
    async fn relay_pending(&self, identity: &RequestIdentity, socket: &mut WebSocket) -> anyhow::Result<()> {
        let first = tokio::time::timeout(Duration::from_secs(5), socket.recv())
            .await?
            .ok_or_else(|| anyhow::anyhow!("relay identity required"))??;
        let Message::Text(first) = first else {
            anyhow::bail!("relay identity must be JSON text")
        };
        let (message, producer) = self
            .publication(identity, serde_json::from_str(&first)?)
            .await
            .map_err(|error| anyhow::anyhow!("relay identity rejected: {}", error.0))?;
        let handler = MessagerHandler::new(self.state.postgres_pool().await?);
        let started = Instant::now();
        while started.elapsed() < Duration::from_secs(30) {
            let mut pending = handler.claim(&producer).await?;
            let frame = if let Some(pending) = pending.as_mut() {
                let attempt = pending.attempt();
                let topic = pending.topic().to_owned();
                let durable = pending.message_mut();
                anyhow::ensure!(
                    durable.scope == message.scope
                        && durable.workflow_id == message.workflow_id
                        && durable.node_id == message.node_id,
                    "outbox owner mismatch"
                );
                if attempt > durable.attempt_no as i32 {
                    durable.attempt_no = (attempt - 1).try_into()?;
                    durable.retry(
                        MessageTrace::child("datafeed.http.retry", &durable.traceparent).traceparent(),
                        chrono::Utc::now(),
                    )?;
                }
                RelayFrame {
                    topic,
                    envelope: Some(MessageEnvelope::from_durable(durable.clone())?),
                }
            } else {
                RelayFrame {
                    topic: String::new(),
                    envelope: None,
                }
            };
            socket
                .send(Message::Text(serde_json::to_string(&frame)?.into()))
                .await?;
            let ack = tokio::time::timeout(Duration::from_secs(15), socket.recv()).await?;
            let Some(Ok(Message::Text(ack))) = ack else {
                return Ok(());
            };
            let ack: RelayConfirmation = serde_json::from_str(&ack)?;
            if let Some(pending) = pending {
                pending.complete(ack.delivered).await?;
            }
        }
        socket.send(Message::Close(None)).await?;
        Ok(())
    }
}
