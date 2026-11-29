// SPDX-License-Identifier: GPL-3.0-only
use crate::internal::resource::ResourceHttpApi;
use axum::extract::{Extension, Query, State};
use axum::http::StatusCode;
use axum::response::{IntoResponse, Response};
use axum::{Json, Router};
use serde::Deserialize;
use sigbot_core::context::identity::{RequestIdentity, ScopeQuery};
use sigbot_core::context::state::SigbotState;
use sigbot_core::modules::datafeed::handler::market::MarketHandler;
use sigbot_types::domain::Domain;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct MarketQuery {
    env: String,
    #[serde(default = "MarketQuery::all")]
    source: String,
    #[serde(default = "MarketQuery::all")]
    category: String,
}
impl MarketQuery {
    fn all() -> String {
        "all".into()
    }
}

pub struct DatasourceHttpApi;
impl DatasourceHttpApi {
    pub fn routes() -> Router<SigbotState> {
        ResourceHttpApi::routes(Domain::Datasource).route("/api/v1/market", axum::routing::get(Self::market))
    }

    async fn market(
        State(state): State<SigbotState>,
        Extension(identity): Extension<RequestIdentity>,
        Query(query): Query<MarketQuery>,
    ) -> Response {
        let scope = ScopeQuery { env: query.env };
        if scope.authorize(&identity, "market").is_err() {
            return StatusCode::FORBIDDEN.into_response();
        }
        if !MarketHandler::supports_category(&query.category) {
            return StatusCode::BAD_REQUEST.into_response();
        }
        match MarketHandler::recent(&state, &identity, &scope, &query.source, &query.category).await {
            Ok(records) => Json(serde_json::json!({"data": records})).into_response(),
            Err(error) => {
                tracing::warn!(%error, "market query failed");
                (
                    StatusCode::SERVICE_UNAVAILABLE,
                    Json(serde_json::json!({"error":"market_query_unavailable"})),
                )
                    .into_response()
            }
        }
    }
}
