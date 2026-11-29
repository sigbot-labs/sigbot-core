// SPDX-License-Identifier: GPL-3.0-only
use crate::internal::resource::ResourceHttpApi;
use crate::internal::workspace::WorkspaceMode;
use axum::extract::{Extension, Query, State};
use axum::http::{HeaderMap, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::{Json, Router};
use sigbot_core::context::identity::{RequestIdentity, ScopeQuery};
use sigbot_core::context::state::SigbotState;
use sigbot_core::modules::notifier::handler::inbox::{InAppInboxHandler, InboxReadOutcome};
use sigbot_types::domain::Domain;
use sigbot_types::notifier::inbox::InAppNotificationKey;

pub struct NotifierHttpApi;
impl NotifierHttpApi {
    pub fn routes() -> Router<SigbotState> {
        ResourceHttpApi::routes(Domain::Notifier)
            .route("/api/v1/notifications", axum::routing::get(Self::inbox))
            .route("/api/v1/notifications/read", axum::routing::post(Self::read))
    }

    async fn inbox(
        State(state): State<SigbotState>,
        Extension(identity): Extension<RequestIdentity>,
        Query(scope): Query<ScopeQuery>,
        headers: HeaderMap,
    ) -> Response {
        let mode = match WorkspaceMode::read(&headers) {
            Ok(mode) => mode,
            Err(status) => return status.into_response(),
        };
        if scope.authorize(&identity, "notifier").is_err() {
            return StatusCode::FORBIDDEN.into_response();
        }
        match InAppInboxHandler::recent(&state, &identity, &scope, mode).await {
            Ok(rows) => Json(serde_json::json!({"data": rows})).into_response(),
            Err(error) => Self::unavailable(error),
        }
    }

    async fn read(
        State(state): State<SigbotState>,
        Extension(identity): Extension<RequestIdentity>,
        Query(scope): Query<ScopeQuery>,
        Json(key): Json<InAppNotificationKey>,
    ) -> Response {
        if scope.authorize(&identity, "notifier").is_err() {
            return StatusCode::FORBIDDEN.into_response();
        }
        if key.validate().is_err() {
            return StatusCode::BAD_REQUEST.into_response();
        }
        match InAppInboxHandler::read(&state, &identity, &scope, &key).await {
            Ok(InboxReadOutcome::Read) => Json(serde_json::json!({"read": true})).into_response(),
            Ok(InboxReadOutcome::Missing) => StatusCode::NOT_FOUND.into_response(),
            Ok(InboxReadOutcome::Forbidden) => StatusCode::FORBIDDEN.into_response(),
            Err(error) => Self::unavailable(error),
        }
    }

    fn unavailable(error: anyhow::Error) -> Response {
        tracing::warn!(%error, "in-app inbox unavailable");
        (
            StatusCode::SERVICE_UNAVAILABLE,
            Json(serde_json::json!({"error":"inbox_unavailable"})),
        )
            .into_response()
    }
}
