// SPDX-License-Identifier: GPL-3.0-only

use authguard_sdk_rust::sdk::authn::workloadidentity::{WorkloadIdentityClient, WorkloadIdentityOptions};
use authguard_sdk_rust::sdk::authz::{
    sign_access_context, AccessContext, AccessContextInput, HeaderAccessContextResolver, ACCESS_CONTEXT_HEADER,
};
use axum::{
    extract::{Form, Request, State},
    middleware::Next,
    response::{IntoResponse, Response},
    Json,
};
use chrono::Utc;
use reqwest::{Client, Method, StatusCode};
use serde_json::{json, Value};
use sigbot_core::transport::{IRuntimeApi, RuntimeApiClient};
use sigbot_core::{
    config::config::{AppConfig, AppConfigProperties},
    context::{authguard::AuthguardProvider, state::SigbotState},
};
use sigbot_http::http::{IHttpApi, SigbotPlatformApiServer};
use sigbot_types::{
    datafeed::event::DatafeedEvent,
    messager::{
        envelope::{DurableMessage, MessageKind},
        topic::MessageScope,
    },
    Uuid,
};
use std::{collections::HashMap, path::PathBuf};
use std::{
    sync::Arc,
    time::{Duration, SystemTime, UNIX_EPOCH},
};

struct Fixture {
    endpoint: String,
    client: Client,
    tenant: Uuid,
    issuer: Arc<OidcFixture>,
}

struct OidcFixture {
    key_file: PathBuf,
    public_key: Vec<u8>,
}
impl OidcFixture {
    fn new() -> anyhow::Result<Self> {
        use std::io::Write;
        let key = openssl::pkey::PKey::from_rsa(openssl::rsa::Rsa::generate(2048)?)?;
        let key_file = std::env::temp_dir().join(format!("sigbot-workload-{}.pem", Uuid::now_v7()));
        let mut options = std::fs::OpenOptions::new();
        options.write(true).create_new(true);
        #[cfg(unix)]
        {
            use std::os::unix::fs::OpenOptionsExt;
            options.mode(0o600);
        }
        options.open(&key_file)?.write_all(&key.private_key_to_pem_pkcs8()?)?;
        Ok(Self {
            key_file,
            public_key: key.public_key_to_pem()?,
        })
    }
    async fn token(State(issuer): State<Arc<Self>>, Form(form): Form<HashMap<String, String>>) -> Json<Value> {
        let mut validation = jsonwebtoken::Validation::new(jsonwebtoken::Algorithm::RS256);
        validation.set_issuer(&[&form["client_id"]]);
        validation.validate_aud = false;
        let claims = jsonwebtoken::decode::<Value>(
            &form["client_assertion"],
            &jsonwebtoken::DecodingKey::from_rsa_pem(&issuer.public_key).unwrap(),
            &validation,
        )
        .unwrap()
        .claims;
        assert_eq!(claims["sub"], form["client_id"]);
        assert_eq!(form["grant_type"], "client_credentials");
        Json(json!({"access_token": form["client_id"], "token_type":"Bearer", "expires_in":300}))
    }
}
impl Drop for OidcFixture {
    fn drop(&mut self) {
        let _ = std::fs::remove_file(&self.key_file);
    }
}

#[tokio::test]
async fn rejects_invalid_credentials_and_workflow_mismatches_without_database_access() -> anyhow::Result<()> {
    let mut properties = AppConfigProperties::default();
    properties.storage.postgres.inner.url = Some("postgresql://invalid:invalid@127.0.0.1:1/unavailable".into());
    let config = AppConfig::new(&properties);
    let mut state = SigbotState::new(&config).await;
    state.authguard = Arc::new(AuthguardProvider::with_resolver(
        config.authguard.clone(),
        Arc::new(HeaderAccessContextResolver::new(Fixture::KEY)?),
    ));
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await?;
    let address = listener.local_addr()?;
    let server = tokio::spawn(async move {
        axum::serve(listener, SigbotPlatformApiServer::new(state).router(None, None))
            .await
            .unwrap()
    });
    let now = Utc::now();
    let tenant = Uuid::now_v7();
    let body = json!({"version":2,"scope":{"env":"dev","tenant_id":tenant},"workflow_id":Uuid::now_v7(),"account_id":null,"node_id":1,"target_node_id":null,"run_id":Uuid::now_v7(),"seq":0,"attempt_no":0,"kind":MessageKind::Event,"event_time":now,"available_time":now,"produced_at":now,"traceparent":"00-11111111111111111111111111111111-2222222222222222-01","payload":{"source":"binance"}});
    let client = Client::new();
    let response = client
        .post(format!("http://{address}/internal/datafeed"))
        .json(&body)
        .send()
        .await?;
    assert_eq!(response.status(), StatusCode::UNAUTHORIZED);

    let path = format!("/internal/datafeed/workflows/{}", Uuid::now_v7());
    let response = client
        .post(format!("http://{address}{path}"))
        .header(ACCESS_CONTEXT_HEADER, Fixture::context(&path, Method::POST, tenant))
        .json(&body)
        .send()
        .await?;
    assert_eq!(response.status(), StatusCode::FORBIDDEN);

    server.abort();
    let _ = server.await;
    Ok(())
}

impl Fixture {
    const KEY: &'static [u8] = b"isolated-runtime-test-signing-key-32-bytes";

    fn context(path: &str, method: Method, tenant: Uuid) -> String {
        let resource = format!("urn:iam:default:sigbot:{tenant}:{}", path.trim_start_matches('/'));
        let context = AccessContext::new(
            AccessContextInput {
                principal_id: "runtime-api-test".into(),
                action: if method == Method::GET {
                    "sigbot:read"
                } else {
                    "sigbot:write"
                }
                .into(),
                resource_urn: resource.clone(),
                allow_resource_urns: vec![resource, format!("urn:iam:default:sigbot:{tenant}:environment/dev/**")],
                deny_resource_urns: vec![],
                policies: vec![],
                policy_revision: 1,
            },
            SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_secs(),
            Duration::from_secs(300),
        );
        sign_access_context(&context, Self::KEY).unwrap()
    }

    // This fixture models the Gateway/IAM boundary; actual JWT verification is exercised
    // by the Authguard receiver tests and both independent full-stack E2E deployments.
    async fn gateway(mut request: Request, next: Next) -> Response {
        if request.uri().path().starts_with("/internal/") {
            let tenant = request
                .headers()
                .get("authorization")
                .and_then(|value| value.to_str().ok())
                .and_then(|value| value.strip_prefix("Bearer "))
                .and_then(|value| value.parse::<Uuid>().ok());
            let Some(tenant) = tenant else {
                return StatusCode::UNAUTHORIZED.into_response();
            };
            let context = Self::context(request.uri().path(), request.method().clone(), tenant);
            request
                .headers_mut()
                .insert(ACCESS_CONTEXT_HEADER, context.parse().unwrap());
        }
        next.run(request).await
    }
    fn runtime(&self, client_id: String) -> anyhow::Result<RuntimeApiClient> {
        let identity = WorkloadIdentityClient::new(WorkloadIdentityOptions {
            token_endpoint: format!("{}/oidc/token", self.endpoint),
            client_id,
            key_id: "test-primary".into(),
            private_key_file: self.issuer.key_file.clone(),
            allow_insecure_loopback: true,
            ..WorkloadIdentityOptions::default()
        })?;
        RuntimeApiClient::with_workload_identity(&self.endpoint, Duration::from_secs(5), Arc::new(identity))
    }

    async fn request(&self, method: Method, path: &str, body: Value) -> reqwest::Response {
        self.client
            .request(method.clone(), format!("{}{path}?env=dev", self.endpoint))
            .header(ACCESS_CONTEXT_HEADER, Self::context(path, method, self.tenant))
            .json(&body)
            .send()
            .await
            .unwrap()
    }

    async fn create(&self, collection: &str, body: Value) -> anyhow::Result<Uuid> {
        let response = self.request(Method::POST, &format!("/api/v1/{collection}"), body).await;
        assert_eq!(
            response.status(),
            StatusCode::CREATED,
            "{collection}: {}",
            response.text().await?
        );
        Ok(response.json::<Value>().await?["id"].as_str().unwrap().parse()?)
    }

    async fn outbox_state(pool: &sqlx::PgPool, run: Uuid) -> anyhow::Result<String> {
        Ok(sqlx::query_scalar("SELECT state FROM msg_outbox WHERE run_id=$1")
            .bind(run)
            .fetch_one(pool)
            .await?)
    }
}

#[tokio::test]
#[ignore = "requires isolated migrated MARKETPULSE_DATABASE_URL; actual HTTP/WebSocket and PostgreSQL"]
async fn http_configuration_and_ingestion_preserve_transactions() -> anyhow::Result<()> {
    let mut properties = AppConfigProperties::default();
    properties.storage.postgres.inner.url = Some(std::env::var("MARKETPULSE_DATABASE_URL")?);
    properties.storage.postgres.inner.schema = "public".into();
    let config = AppConfig::new(&properties);
    let mut state = SigbotState::new(&config).await;
    state.authguard = Arc::new(AuthguardProvider::with_resolver(
        config.authguard.clone(),
        Arc::new(HeaderAccessContextResolver::new(Fixture::KEY)?),
    ));
    let pool = state.postgres_pool().await?;
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await?;
    let fixture = Fixture {
        endpoint: format!("http://{}", listener.local_addr()?),
        client: Client::new(),
        tenant: Uuid::now_v7(),
        issuer: Arc::new(OidcFixture::new()?),
    };
    let router = SigbotPlatformApiServer::new(state)
        .router(None, None)
        .layer(axum::middleware::from_fn(Fixture::gateway))
        .merge(
            axum::Router::new()
                .route("/oidc/token", axum::routing::post(OidcFixture::token))
                .with_state(fixture.issuer.clone()),
        );
    let server = tokio::spawn(async move {
        axum::serve(listener, router).await.unwrap();
    });

    // Configuration is authored over real HTTP, including tenant ownership and all nine node types.
    assert_eq!(
        fixture.create("tenants", json!({"name":"runtime tenant"})).await?,
        fixture.tenant
    );
    fixture.create("clusters", json!({"name":"runtime cluster","provider":"docker","conn_url":"http://127.0.0.1:2375",
        "auth_config":{"auth_type":"docker_anonymous"},"configuration":{"runtime_type":"docker","network":"runtime-isolated",
            "environment_file":format!("tenant-{}-runtime",fixture.tenant)}})).await?;
    fixture.create("datasources", json!({"name":"market source","provider":"binance","transport":"rest","configuration":{"symbol":"BTCUSDT"}})).await?;
    fixture
        .create(
            "strategies",
            json!({"name":"deterministic strategy","code":"class Strategy: pass"}),
        )
        .await?;
    let nodes: Vec<Value> = ["datafeed", "evaluator", "strategy", "order", "wallet", "notifier", "exporter", "logger", "backtest"]
        .iter().enumerate().map(|(index, module)| json!({"id":index+1,"name":module,"stage":"DEFAULT@TRANSACTION","position":{"x":0,"y":0},
            "config":{"module":module,"argument_json":if *module=="order" {json!({"properties":{"runtime_config":json!({"exchange":{"mode":"paper"}}).to_string()}})} else {json!({})}}})).collect();
    let flow = json!({"nodes":nodes,"connections":[{"id":"market","source":"1","target":"2","kind":"feed_market"},{"id":"evaluation","source":"2","target":"3","kind":"evaluation_snapshot"},{"id":"intent","source":"3","target":"4","kind":"strategy_signal"}]});
    let workflow = fixture
        .create(
            "workflows",
            json!({"name":"first runtime","properties":{"mode":"paper"},"dag_config":flow}),
        )
        .await?;
    let path = format!("/api/v1/workflows/{workflow}/start");
    let response = fixture.request(Method::POST, &path, json!({})).await;
    assert_eq!(response.status(), StatusCode::ACCEPTED, "{}", response.text().await?);
    let run: Uuid = serde_json::from_value(response.json::<Value>().await?["run_id"].clone())?;
    let repeated = fixture.request(Method::POST, &path, json!({})).await;
    assert_eq!(repeated.status(), StatusCode::ACCEPTED);
    assert_eq!(repeated.json::<Value>().await?["run_id"], json!(run));
    let snapshot: Value = sqlx::query_scalar("SELECT params->'dag_config' FROM wf_run WHERE run_id=$1")
        .bind(run)
        .fetch_one(&pool)
        .await?;
    assert_eq!(snapshot, flow);
    let response = fixture
        .request(
            Method::PUT,
            &format!("/api/v1/workflows/{workflow}"),
            json!({"name":"must remain frozen"}),
        )
        .await;
    assert!(!response.status().is_success());

    let now = Utc::now();
    let event: DatafeedEvent = serde_json::from_value(
        json!({"source":"binance","source_event_id":"trade-1","symbol":"BTCUSDT","event_type":"market", "event_time":now,"available_time":now,"seq":1,"content":null,"raw":{"price":"50000"}}),
    )?;
    let message = DurableMessage {
        version: 2,
        scope: MessageScope {
            env: "dev".into(),
            tenant_id: fixture.tenant,
        },
        workflow_id: Some(workflow),
        account_id: None,
        node_id: 1,
        target_node_id: None,
        run_id: run,
        seq: 0,
        attempt_no: 0,
        kind: MessageKind::Event,
        event_time: now,
        available_time: now,
        produced_at: now,
        traceparent: "00-11111111111111111111111111111111-2222222222222222-01".into(),
        payload: event,
    };
    let rpc = fixture.runtime(fixture.tenant.to_string())?;
    rpc.ingest(&message).await?;
    rpc.ingest(&message).await?;
    let count: i64 = sqlx::query_scalar("SELECT count(*) FROM mkt_event WHERE run_id=$1")
        .bind(run)
        .fetch_one(&pool)
        .await?;
    assert_eq!(count, 1);
    assert_eq!(Fixture::outbox_state(&pool, run).await?, "pending");
    let unauthenticated = fixture.runtime("invalid".into())?;
    assert_eq!(
        unauthenticated
            .ingest(&message)
            .await
            .unwrap_err()
            .downcast_ref::<reqwest::Error>()
            .unwrap()
            .status()
            .unwrap(),
        StatusCode::UNAUTHORIZED
    );
    let other = fixture.runtime(Uuid::now_v7().to_string())?;
    assert_eq!(
        other
            .ingest(&message)
            .await
            .unwrap_err()
            .downcast_ref::<reqwest::Error>()
            .unwrap()
            .status()
            .unwrap(),
        StatusCode::FORBIDDEN
    );
    let mut forged = message.clone();
    forged.node_id = 2;
    assert_eq!(
        rpc.ingest(&forged)
            .await
            .unwrap_err()
            .downcast_ref::<reqwest::Error>()
            .unwrap()
            .status()
            .unwrap(),
        StatusCode::FORBIDDEN
    );

    let relay_identity = message.clone().map_payload(|_| json!({"source":"binance"}));
    // Failed broker delivery drops the stream: the API rolls back its row claim.
    let failed = rpc
        .relay(
            &relay_identity,
            |_, _| async { anyhow::bail!("simulated broker outage") },
            |_| {},
        )
        .await;
    assert!(failed.is_err());
    assert_eq!(Fixture::outbox_state(&pool, run).await?, "pending");
    let relay = tokio::spawn(async move {
        rpc.relay(
            &relay_identity,
            |topic, bytes| async move {
                assert!(topic.ends_with("/feed/market"));
                let wire: Value = serde_json::from_str(&bytes)?;
                assert_eq!(wire["run_id"], json!(run));
                Ok(()) // Explicit test broker confirmation; this test does not claim a real EMQX boundary.
            },
            |_| {},
        )
        .await
    });
    tokio::time::timeout(Duration::from_secs(5), async {
        while Fixture::outbox_state(&pool, run).await.unwrap() != "sent" {
            tokio::time::sleep(Duration::from_millis(20)).await;
        }
    })
    .await?;
    relay.abort();
    let _ = relay.await;
    let response = fixture
        .request(Method::POST, &format!("/api/v1/workflows/{workflow}/stop"), json!({}))
        .await;
    assert_eq!(response.status(), StatusCode::ACCEPTED);
    assert_eq!(response.json::<Value>().await?["run_id"], json!(run));
    let status: String = sqlx::query_scalar("SELECT status FROM workflow_info WHERE id=$1")
        .bind(workflow)
        .fetch_one(&pool)
        .await?;
    assert_eq!(status, "STOPPING");
    server.abort();
    let _ = server.await;
    Ok(())
}
