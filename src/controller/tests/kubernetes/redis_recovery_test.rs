//! Real production Redis middleware: retained IDs/data after every pod changes IP.
use anyhow::{ensure, Result};
use chrono::Utc;
use k8s_openapi::api::apps::v1::StatefulSet;
use k8s_openapi::api::core::v1::{PersistentVolumeClaim, Pod, Secret, ServiceAccount};
use kube::api::{DeleteParams, ListParams, Patch, PatchParams, PostParams};
use kube::{Api, Client};
use serde_json::json;
use sigbot_controller::kubernetes::kubernetes::KubernetesController;
use sigbot_controller::worker::middleware::{MiddlewareKind, MiddlewareTopology};
use sigbot_controller::worker::reconciler::WorkerProvider;
use sigbot_core::config::config::{AppConfig, AppConfigProperties};
use sigbot_core::context::state::SigbotState;
use sigbot_types::controller::{
    MiddlewareDeployment, MiddlewareResources, TenantMiddlewareConfiguration, WorkerAuthConfig, WorkerConfiguration,
    WorkerInfo, WorkerProvider as WorkerKind, WorkerStatus,
};
use sigbot_types::Uuid;
use std::{
    collections::BTreeMap,
    sync::Arc,
    time::{Duration, Instant},
};

struct RedisRecovery {
    client: Client,
    provider: KubernetesController,
    target: WorkerInfo,
    namespace: String,
    name: String,
    secret: String,
}
impl RedisRecovery {
    async fn new() -> Result<Self> {
        let _ = rustls::crypto::ring::default_provider().install_default();
        let config: AppConfigProperties =
            serde_json::from_slice(&std::fs::read(std::env::var("MARKETPULSE_WORKER_CONFIG_PATH")?)?)?;
        let scope = config.authguard.message_scope()?;
        let namespace = std::env::var("MARKETPULSE_WORKER_NAMESPACE")?;
        ensure!(
            namespace == format!("e2e-sigbot-t{}", scope.tenant_id),
            "owned tenant namespace required"
        );
        let client = Client::try_default().await?;
        let id = Uuid::now_v7();
        let secret = format!("redis-recovery-{}", &id.simple().to_string()[..12]);
        let target = WorkerInfo {
            id,
            env: scope.env,
            tenant_id: scope.tenant_id,
            workflow_id: None,
            name: "Redis recovery acceptance".into(),
            provider: WorkerKind::Kubernetes,
            conn_url: "https://registered-worker".into(),
            auth_config: WorkerAuthConfig::KubernetesJwt {
                token_secret: "worker-token".into(),
                certificate_authority_secret: None,
            },
            configuration: WorkerConfiguration::Kubernetes {
                namespace: namespace.clone(),
                runtime_secret: secret.clone(),
                workload_identity_secret: String::new(),
                runtime_config_map: secret.clone(),
                service_account: secret.clone(),
                secret_revision: "1".into(),
                log_pvc_prefix: String::new(),
                egress_cidrs: vec![],
                egress_ports: vec![],
                host_aliases: BTreeMap::new(),
            },
            middleware: TenantMiddlewareConfiguration {
                redis: Some(MiddlewareDeployment {
                    image: std::env::var("MARKETPULSE_REDIS_IMAGE")?,
                    resources: MiddlewareResources {
                        cpu_millis: 100,
                        memory_mb: 64,
                        storage_gb: 1,
                    },
                }),
                ..Default::default()
            },
            labels: BTreeMap::new(),
            status: WorkerStatus::Online,
            priority: 100,
            max_concurrent_workflows: 1,
            heartbeat_at: None,
            created_at: Utc::now(),
            created_by: "redis-recovery".into(),
            updated_by: "redis-recovery".into(),
            updated_at: Utc::now(),
        };
        let state = Arc::new(SigbotState::new(&AppConfig::new(&config)).await);
        let provider = KubernetesController::for_client(state, client.clone());
        let name = MiddlewareTopology::new(&target).name(MiddlewareKind::Redis);
        let secrets: Api<Secret> = Api::namespaced(client.clone(), &namespace);
        secrets
            .create(
                &PostParams::default(),
                &serde_json::from_value(json!({
                    "metadata":{"name":secret,"labels":{"sigbot.io/worker-target":id.to_string()}},
                    "stringData":{"SIGBOT__CACHE__REDIS__PASSWORD":std::env::var("MARKETPULSE_REDIS_PASSWORD")?}
                }))?,
            )
            .await?;
        let accounts: Api<ServiceAccount> = Api::namespaced(client.clone(), &namespace);
        accounts
            .create(
                &PostParams::default(),
                &serde_json::from_value(json!({
                    "metadata":{"name":secret,"labels":{"sigbot.io/worker-target":id.to_string()}},
                    "automountServiceAccountToken":false
                }))?,
            )
            .await?;
        Ok(Self {
            client,
            provider,
            target,
            namespace,
            name,
            secret,
        })
    }
    async fn ready(&self) -> Result<()> {
        let deadline = Instant::now() + Duration::from_secs(180);
        while Instant::now() < deadline {
            if self.provider.prepare(&self.target).await?.ready {
                return Ok(());
            }
            tokio::time::sleep(Duration::from_secs(1)).await;
        }
        let states: Vec<_> = self
            .pods()
            .await?
            .into_iter()
            .map(|pod| {
                json!({
                    "name": pod.metadata.name,
                    "status": pod.status,
                })
            })
            .collect();
        anyhow::bail!("official Redis cluster failed to initialize/recover; pod states: {states:?}")
    }
    async fn pods(&self) -> Result<Vec<Pod>> {
        let pods: Api<Pod> = Api::namespaced(self.client.clone(), &self.namespace);
        Ok(pods
            .list(&ListParams::default().labels(&format!(
                "sigbot.io/worker-target={},sigbot.io/middleware=redis",
                self.target.id
            )))
            .await?
            .items)
    }
    async fn cli(&self, pod: &str, arguments: &[&str]) -> Result<String> {
        let output = tokio::process::Command::new("kubectl")
            .args(["-n", &self.namespace, "exec", pod, "--", "redis-cli", "--raw", "-c"])
            .args(arguments)
            .output()
            .await?;
        ensure!(
            output.status.success(),
            "owned Redis CLI request failed: {}",
            String::from_utf8_lossy(&output.stderr)
        );
        Ok(String::from_utf8(output.stdout)?.trim().to_owned())
    }
    async fn verify(&self) -> Result<()> {
        self.ready().await?;
        let pods = self.pods().await?;
        ensure!(pods.len() == 6, "six owned Redis nodes required");
        let first = format!("{}-0", self.name);
        let key = format!("sigbot:e2e:redis:{}", self.target.id);
        ensure!(
            self.cli(&first, &["SET", &key, "retained"]).await? == "OK",
            "write failed"
        );
        let mut before = BTreeMap::new();
        for pod in &pods {
            let name = pod.metadata.name.as_deref().unwrap();
            ensure!(self.cli(name, &["SAVE"]).await? == "OK", "snapshot failed");
            before.insert(
                name.to_owned(),
                (
                    pod.status.as_ref().and_then(|s| s.pod_ip.clone()).unwrap_or_default(),
                    self.cli(name, &["CLUSTER", "MYID"]).await?,
                ),
            );
        }
        let sets: Api<StatefulSet> = Api::namespaced(self.client.clone(), &self.namespace);
        sets.patch_scale(
            &self.name,
            &PatchParams::default(),
            &Patch::Merge(json!({"spec":{"replicas":0}})),
        )
        .await?;
        let deadline = Instant::now() + Duration::from_secs(90);
        while !self.pods().await?.is_empty() {
            ensure!(Instant::now() < deadline, "cluster did not fully stop");
            tokio::time::sleep(Duration::from_secs(1)).await;
        }
        self.ready().await?; // Production reconciliation recreates the six instances.
        let mut changed = false;
        for pod in self.pods().await? {
            let name = pod.metadata.name.as_deref().unwrap();
            let old = &before[name];
            ensure!(
                self.cli(name, &["CLUSTER", "MYID"]).await? == old.1,
                "persisted Redis node ID changed"
            );
            changed |= pod
                .status
                .as_ref()
                .and_then(|s| s.pod_ip.as_ref())
                .is_some_and(|ip| ip != &old.0);
        }
        ensure!(changed, "cold restart must exercise changed pod addresses");
        ensure!(
            self.cli(&first, &["GET", &key]).await? == "retained",
            "cluster lost persisted data"
        );
        println!("Redis production middleware retained IDs and data after complete stop and address changes");
        Ok(())
    }
    async fn cleanup(mut self) -> Result<()> {
        self.target.middleware.redis = None;
        self.provider.prepare(&self.target).await?;
        let claims: Api<PersistentVolumeClaim> = Api::namespaced(self.client.clone(), &self.namespace);
        for claim in claims
            .list(&ListParams::default().labels(&format!(
                "sigbot.io/worker-target={},sigbot.io/middleware=redis",
                self.target.id
            )))
            .await?
        {
            claims
                .delete(claim.metadata.name.as_deref().unwrap(), &DeleteParams::default())
                .await?;
        }
        let secrets: Api<Secret> = Api::namespaced(self.client.clone(), &self.namespace);
        secrets.delete(&self.secret, &DeleteParams::default()).await?;
        let accounts: Api<ServiceAccount> = Api::namespaced(self.client.clone(), &self.namespace);
        accounts.delete(&self.secret, &DeleteParams::default()).await?;
        Ok(())
    }
}
#[tokio::test]
#[ignore = "requires owned Kubernetes worker namespace and official Redis image"]
async fn official_redis_middleware_survives_cluster_wide_address_changes() -> Result<()> {
    let fixture = RedisRecovery::new().await?;
    let result = fixture.verify().await;
    fixture.cleanup().await?;
    result
}
