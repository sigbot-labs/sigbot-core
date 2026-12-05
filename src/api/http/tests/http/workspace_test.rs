//! Actual TCP, SQLite, migrations and signed identity; no stubbed business responses.
use authguard_sdk_rust::sdk::authz::{
    sign_access_context, AccessContext, AccessContextInput, HeaderAccessContextResolver, ACCESS_CONTEXT_HEADER,
};
use reqwest::{Client, Method, StatusCode};
use serde_json::{json, Value};
use sigbot_core::{
    config::config::{AppConfig, AppConfigProperties, StorageProvider},
    context::{authguard::AuthguardProvider, state::SigbotState},
};
use sigbot_http::http::{IHttpApi, SigbotPlatformApiServer};
use sigbot_types::Uuid;
use std::{
    sync::Arc,
    time::{Duration, SystemTime, UNIX_EPOCH},
};

struct WorkspaceFixture {
    state: SigbotState,
    endpoint: String,
    client: Client,
    pool: sqlx::SqlitePool,
    directory: std::path::PathBuf,
    server: tokio::task::JoinHandle<()>,
}
impl WorkspaceFixture {
    const KEY: &'static [u8] = b"workspace-http-test-only-signing-key";

    async fn new() -> anyhow::Result<Self> {
        use sqlx::ConnectOptions;
        let directory = std::env::temp_dir().join(format!("sigbot-workspace-http-{}", Uuid::now_v7()));
        std::fs::create_dir(&directory)?;
        let url = sqlx::sqlite::SqliteConnectOptions::new()
            .filename(directory.join("sqlite.db"))
            .create_if_missing(true)
            .to_url_lossy();
        sigbot_core::storage::migration::MigrationPlan::load(
            &std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../migration"),
            StorageProvider::SQLite,
        )?
        .apply(url.as_str(), true)
        .await?;
        let mut properties = AppConfigProperties::default();
        properties.storage.provider = StorageProvider::SQLite;
        properties.storage.sqlite.dir = Some(directory.to_string_lossy().into());
        let config = AppConfig::new(&properties);
        let mut state = SigbotState::new(&config).await;
        state.authguard = Arc::new(AuthguardProvider::with_resolver(
            config.authguard.clone(),
            Arc::new(HeaderAccessContextResolver::new(Self::KEY)?),
        ));
        let pool = state.sqlite_pool().await?;
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await?;
        let endpoint = format!("http://{}", listener.local_addr()?);
        let router = SigbotPlatformApiServer::new(state.clone()).router(None, None);
        let server = tokio::spawn(async move {
            axum::serve(listener, router).await.unwrap();
        });
        Ok(Self {
            state,
            endpoint,
            client: Client::builder().timeout(Duration::from_secs(10)).build()?,
            pool,
            directory,
            server,
        })
    }

    async fn request(
        &self,
        method: Method,
        path: &str,
        tenant: Uuid,
        viewer: &str,
        body: Option<Value>,
        deny: bool,
    ) -> reqwest::Response {
        let resource = format!(
            "urn:iam:default:sigbot:global:{tenant}:{}",
            path.split('?').next().unwrap().trim_start_matches('/')
        );
        let grant = format!("urn:iam:default:sigbot:global:{tenant}:environment/dev/**");
        let context = AccessContext::new(
            AccessContextInput {
                principal_id: viewer.into(),
                action: if method == Method::GET {
                    "sigbot:read"
                } else {
                    "sigbot:write"
                }
                .into(),
                resource_urn: resource.clone(),
                allow_resource_urns: vec![resource, grant.clone()],
                deny_resource_urns: if deny { vec![grant] } else { vec![] },
                policy_revision: 1,
            },
            SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_secs(),
            Duration::from_secs(60),
        );
        let mut request = self
            .client
            .request(method, format!("{}{path}", self.endpoint))
            .header(ACCESS_CONTEXT_HEADER, sign_access_context(&context, Self::KEY).unwrap());
        if let Some(body) = body {
            request = request.json(&body);
        }
        request.send().await.unwrap()
    }

    async fn seed(&self, tenant: Uuid, env: &str) -> anyhow::Result<(Uuid, Uuid)> {
        let workflow = Uuid::now_v7();
        let run = Uuid::now_v7();
        sqlx::query("INSERT INTO tenant_info(id,name) VALUES(?1,'workspace test') ON CONFLICT DO NOTHING")
            .bind(tenant.to_string())
            .execute(&self.pool)
            .await?;
        sqlx::query("INSERT INTO workflow_info(id,tenant_id,env,name,status,dag_config,properties,created_by,updated_by) VALUES(?1,?2,?3,'Workspace facts','RUNNING','{\"nodes\":[],\"connections\":[]}','{\"mode\":\"paper\"}','test','test')")
            .bind(workflow.to_string()).bind(tenant.to_string()).bind(env).execute(&self.pool).await?;
        sqlx::query("INSERT INTO wf_run(run_id,workflow_id,env,tenant_id,state) VALUES(?1,?2,?3,?4,'running')")
            .bind(run.to_string())
            .bind(workflow.to_string())
            .bind(env)
            .bind(tenant.to_string())
            .execute(&self.pool)
            .await?;
        sqlx::query("INSERT INTO mkt_event(env,tenant_id,source,source_event_id,symbol,event_type,event_at,available_at,seq,payload,run_id) VALUES(?1,?2,'binance','trade-1','BTCUSDT','market','2026-11-25T00:00:00Z','2026-11-25T00:00:00Z',0,'{\"price\":\"75000\"}',?3)")
            .bind(env).bind(tenant.to_string()).bind(run.to_string()).execute(&self.pool).await?;
        sqlx::query("INSERT INTO ntf_delivery(env,tenant_id,workflow_id,owner_node_id,producer_node_id,run_id,seq,channel,recipient,template_version,payload,state) VALUES(?1,?2,?3,11,5,?4,0,'in_app','trader','v1','{\"title\":\"Fill\",\"body\":\"BTCUSDT filled\"}','delivered')")
            .bind(env).bind(tenant.to_string()).bind(workflow.to_string()).bind(run.to_string()).execute(&self.pool).await?;
        let message =
            json!({"workflow_id":workflow,"traceparent":format!("00-{}-{}-01","a".repeat(32),"b".repeat(16))});
        sqlx::query("INSERT INTO msg_inbox(env,tenant_id,consumer,node_id,run_id,seq,topic,payload,state) VALUES(?1,?2,'test',5,?3,0,'strategy/signal',?4,'done')")
            .bind(env).bind(tenant.to_string()).bind(run.to_string()).bind(message.to_string()).execute(&self.pool).await?;
        Ok((workflow, run))
    }

    async fn close(self) {
        self.server.abort();
        self.pool.close().await;
        std::fs::remove_dir_all(self.directory).unwrap();
    }
}

#[tokio::test]
async fn workspace_views_preserve_scope_trace_and_per_viewer_read_idempotency() -> anyhow::Result<()> {
    let fixture = WorkspaceFixture::new().await?;
    let tenant = Uuid::now_v7();
    let foreign = Uuid::now_v7();
    let (workflow, run) = fixture.seed(tenant, "dev").await?;
    fixture.seed(foreign, "dev").await?;
    fixture.seed(tenant, "sit").await?;
    assert_eq!(
        fixture
            .client
            .get(format!("{}/api/v1/overview?env=dev", fixture.endpoint))
            .send()
            .await?
            .status(),
        StatusCode::UNAUTHORIZED
    );
    let overview = fixture
        .request(Method::GET, "/api/v1/overview?env=dev", tenant, "alice", None, false)
        .await;
    assert_eq!(overview.status(), StatusCode::OK);
    let overview: Value = overview.json().await?;
    assert_eq!(overview["workflows_total"], 1);
    assert_eq!(overview["recent_runs"][0]["run_id"], run.to_string());
    let market = fixture
        .request(
            Method::GET,
            "/api/v1/market?env=dev&source=binance&category=market",
            tenant,
            "alice",
            None,
            false,
        )
        .await;
    assert_eq!(market.status(), StatusCode::OK);
    let market: Value = market.json().await?;
    assert_eq!(market["data"].as_array().unwrap().len(), 1);
    assert_eq!(market["data"][0]["value"], "75000");
    let path = format!("/api/v1/workflows/{workflow}/events?env=dev");
    use sigbot_core::modules::workflow::handler::workflow::{IWorkflowHandler, WorkflowHandler};
    let resource = format!("urn:iam:default:sigbot:global:{tenant}:api/v1/workflows/{workflow}/events");
    let identity =
        sigbot_core::context::identity::RequestIdentity::new(authguard_sdk_rust::sdk::authz::RequestAccess {
            principal_id: "alice".into(),
            action: "sigbot:read".into(),
            resource_urn: resource.clone(),
            grants: authguard_sdk_rust::sdk::authz::AccessGrantSet::new(
                vec![
                    resource,
                    format!("urn:iam:default:sigbot:global:{tenant}:environment/dev/**"),
                ],
                vec![],
            ),
        })?;
    assert!(
        WorkflowHandler::for_identity(Arc::new(fixture.state.clone()), &identity)?
            .get(Some(workflow))
            .await?
            .is_some()
    );
    let events = fixture.request(Method::GET, &path, tenant, "alice", None, false).await;
    assert_eq!(events.status(), StatusCode::OK);
    let events: Value = events.json().await?;
    assert_eq!(events["data"][0]["trace_id"], "a".repeat(32));
    assert_eq!(events["data"][0]["span_id"], "b".repeat(16));
    assert_eq!(
        fixture
            .request(Method::GET, &path, foreign, "alice", None, false)
            .await
            .status(),
        StatusCode::NOT_FOUND
    );
    assert_eq!(
        fixture
            .request(Method::GET, "/api/v1/market?env=sit", tenant, "alice", None, false)
            .await
            .status(),
        StatusCode::FORBIDDEN
    );
    assert_eq!(
        fixture
            .request(
                Method::GET,
                "/api/v1/market?env=dev&category=made-up",
                tenant,
                "alice",
                None,
                false
            )
            .await
            .status(),
        StatusCode::BAD_REQUEST
    );
    let key = json!({"run_id":run,"producer_node_id":5,"seq":0,"recipient":"trader"});
    for _ in 0..2 {
        assert_eq!(
            fixture
                .request(
                    Method::POST,
                    "/api/v1/notifications/read?env=dev",
                    tenant,
                    "alice",
                    Some(key.clone()),
                    false
                )
                .await
                .status(),
            StatusCode::OK
        );
    }
    let count: i64 = sqlx::query_scalar("SELECT count(*) FROM ntf_in_app_read")
        .fetch_one(&fixture.pool)
        .await?;
    assert_eq!(count, 1);
    for (viewer, read) in [("alice", true), ("bob", false)] {
        let response = fixture
            .request(
                Method::GET,
                "/api/v1/notifications?env=dev",
                tenant,
                viewer,
                None,
                false,
            )
            .await;
        assert_eq!(response.status(), StatusCode::OK);
        let body: Value = response.json().await?;
        assert_eq!(body["data"].as_array().unwrap().len(), 1);
        assert_eq!(body["data"][0]["read"], read);
    }
    assert_eq!(
        fixture
            .request(
                Method::POST,
                "/api/v1/notifications/read?env=dev",
                foreign,
                "alice",
                Some(key),
                false
            )
            .await
            .status(),
        StatusCode::NOT_FOUND
    );
    assert_eq!(
        fixture
            .request(
                Method::GET,
                "/api/v1/notifications?env=dev",
                tenant,
                "alice",
                None,
                true
            )
            .await
            .status(),
        StatusCode::FORBIDDEN
    );
    fixture.close().await;
    Ok(())
}
