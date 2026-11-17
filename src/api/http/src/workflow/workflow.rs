// SPDX-License-Identifier: GPL-3.0-only
use crate::internal::resource::ResourceHttpApi;
use axum::extract::{Extension, Path, Query, State};
use axum::http::StatusCode;
use axum::response::{IntoResponse, Response};
use axum::{Json, Router};
use serde::Deserialize;
use serde_json::json;
use sigbot_core::config::config::StorageProvider;
use sigbot_core::context::identity::RequestIdentity;
use sigbot_core::context::state::SigbotState;
use sigbot_core::modules::workflow::handler::workflow::{IWorkflowHandler, WorkflowHandler};
use sigbot_types::domain::Domain;
use sigbot_types::Uuid;
use std::sync::Arc;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct WorkflowRunQuery {
    env: String,
}

pub struct WorkflowHttpApi;
impl WorkflowHttpApi {
    pub fn routes() -> Router<SigbotState> {
        ResourceHttpApi::routes(Domain::Workflow)
            .route("/api/v1/workflows/{id}/start", axum::routing::post(Self::start))
            .route("/api/v1/workflows/{id}/stop", axum::routing::post(Self::stop))
    }

    async fn start(
        State(state): State<SigbotState>,
        Extension(identity): Extension<RequestIdentity>,
        Path(id): Path<Uuid>,
        Query(query): Query<WorkflowRunQuery>,
    ) -> Response {
        Self::request_run(state, identity, id, query, true).await
    }

    async fn stop(
        State(state): State<SigbotState>,
        Extension(identity): Extension<RequestIdentity>,
        Path(id): Path<Uuid>,
        Query(query): Query<WorkflowRunQuery>,
    ) -> Response {
        Self::request_run(state, identity, id, query, false).await
    }

    async fn request_run(
        state: SigbotState,
        identity: RequestIdentity,
        id: Uuid,
        query: WorkflowRunQuery,
        start: bool,
    ) -> Response {
        if id.get_version_num() != 7 {
            return StatusCode::BAD_REQUEST.into_response();
        }
        if identity.require_workflow(&query.env, Some(id)).is_err() {
            return StatusCode::FORBIDDEN.into_response();
        }
        if !matches!(state.config.storage.provider, StorageProvider::Postgres) {
            return (
                StatusCode::SERVICE_UNAVAILABLE,
                Json(json!({"error":"workflow_runtime_requires_postgres"})),
            )
                .into_response();
        }
        let result = async {
            let handler = WorkflowHandler::for_identity(Arc::new(state), &identity)?;
            if handler.get(Some(id)).await?.is_none() {
                return Ok::<_, anyhow::Error>(None);
            }
            handler.request_run(&query.env, id, start).await.map(Some)
        }
        .await;
        match result {
            Ok(Some(run_id)) => (StatusCode::ACCEPTED, Json(json!({"run_id":run_id}))).into_response(),
            Ok(None) => StatusCode::NOT_FOUND.into_response(),
            Err(error) => {
                tracing::warn!(workflow_id=%id, start, %error, "workflow lifecycle request rejected");
                (
                    StatusCode::CONFLICT,
                    Json(json!({"error":"workflow_lifecycle_rejected"})),
                )
                    .into_response()
            }
        }
    }
}
