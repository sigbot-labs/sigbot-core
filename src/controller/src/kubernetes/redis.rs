//! Tenant Redis resources are rendered from the vendored, unmodified Bitnami chart.
use super::kubernetes::KubernetesController;
use crate::worker::{
    middleware::{MiddlewareKind, MiddlewareTopology},
    reconciler::WorkerHealth,
};
use anyhow::{ensure, Context, Result};
use kube::{
    api::{Api, DeleteParams, DynamicObject, ListParams, Patch, PatchParams},
    core::{ApiResource, GroupVersionKind},
    Client,
};
use serde_json::{json, Value};
use sigbot_types::controller::{MiddlewareDeployment, WorkerInfo};
use std::time::Duration;

pub(super) struct RedisChart<'a> {
    client: Client,
    target: &'a WorkerInfo,
    labels: Value,
}
impl<'a> RedisChart<'a> {
    const ARCHIVE: &'static [u8] = include_bytes!("../../../../deploy/helm/sigbot/charts/redis-cluster-8.8.2.tgz");
    pub fn new(client: Client, target: &'a WorkerInfo, labels: Value) -> Self {
        Self { client, target, labels }
    }
    async fn resources(&self, deployment: &MiddlewareDeployment) -> Result<Vec<Value>> {
        let runtime = KubernetesController::runtime(self.target)?;
        let name = MiddlewareTopology::new(self.target).name(MiddlewareKind::Redis);
        let (repository, tag) = deployment
            .image
            .rsplit_once(':')
            .context("Redis image must have a pinned tag")?;
        let (registry, repository) = repository.split_once('/').context("Redis image registry required")?;
        let temporary = tempfile::tempdir()?;
        let archive = temporary.path().join("redis-cluster.tgz");
        let values = temporary.path().join("values.json");
        std::fs::write(&archive, Self::ARCHIVE)?;
        let settings = json!({
            "fullnameOverride": name,
            "commonLabels": self.labels,
            "image": {"registry": registry, "repository": repository, "tag": tag},
            "existingSecret": runtime.runtime_secret,
            "existingSecretPasswordKey": "SIGBOT__CACHE__REDIS__PASSWORD",
            "cluster": {"nodes": 6, "replicas": 1},
            "serviceAccount": {"create": false, "name": runtime.service_account},
            "rbac": {"create": false},
            "metrics": {"enabled": false},
            "podSecurityContext": {"enabled": true, "fsGroup": 1001},
            "containerSecurityContext": {"enabled": true, "runAsUser": 1001},
            "persistence": {"enabled": true, "size": format!("{}Gi", deployment.resources.storage_gb)},
            "volumePermissions": {"enabled": false},
            "redis": {
                "podLabels": self.labels,
                "customStartupProbe": {
                    "exec": {"command": ["sh", "-c", "/scripts/ping_readiness_local.sh 10"]},
                    "initialDelaySeconds": 5, "periodSeconds": 5, "timeoutSeconds": 10,
                    "successThreshold": 1, "failureThreshold": 30
                },
                "livenessProbe": {"timeoutSeconds": 10},
                "readinessProbe": {"timeoutSeconds": 10},
                "resources": {
                    "requests": {
                        "cpu": format!("{}m", deployment.resources.cpu_millis.min(250)),
                        "memory": format!("{}Mi", deployment.resources.memory_mb.min(512))
                    },
                    "limits": {
                        "cpu": format!("{}m", deployment.resources.cpu_millis),
                        "memory": format!("{}Mi", deployment.resources.memory_mb)
                    }
                }
            },
            "updateJob": {"activeDeadlineSeconds": 120}
        });
        // JSON is accepted by Helm and preserves arbitrary-precision JSON
        // numbers without serde_json's private number representation in YAML.
        std::fs::write(&values, serde_json::to_vec(&settings)?)?;
        let output = tokio::time::timeout(
            Duration::from_secs(15),
            tokio::process::Command::new("helm")
                .args(["template", &name])
                .arg(&archive)
                .args(["--namespace", runtime.namespace, "--values"])
                .arg(&values)
                .kill_on_drop(true)
                .output(),
        )
        .await??;
        ensure!(
            output.status.success(),
            "standard Redis chart render failed: {}",
            String::from_utf8_lossy(&output.stderr)
        );
        let text = String::from_utf8(output.stdout)?;
        use serde::Deserialize;
        let mut resources = serde_yaml::Deserializer::from_str(&text)
            .map(|document| Ok(serde_json::to_value(serde_yaml::Value::deserialize(document)?)?))
            .collect::<Result<Vec<Value>>>()?;
        for resource in &mut resources {
            // Kubernetes accepts YAML 1.1 octal file modes. serde_yaml's 1.2
            // resolver treats the upstream chart's 0755 as a string instead.
            if let Some(volumes) = resource
                .pointer_mut("/spec/template/spec/volumes")
                .and_then(Value::as_array_mut)
            {
                for volume in volumes {
                    if let Some(mode) = volume
                        .pointer("/configMap/defaultMode")
                        .and_then(Value::as_str)
                        .map(str::to_owned)
                    {
                        ensure!(
                            mode.starts_with('0') && mode.len() == 4,
                            "invalid Redis ConfigMap file mode"
                        );
                        let mode = u32::from_str_radix(&mode, 8)?;
                        ensure!(mode <= 0o777, "Redis ConfigMap file mode exceeds permissions range");
                        volume["configMap"]["defaultMode"] = json!(mode);
                    }
                }
            }
        }
        Ok(resources.into_iter().filter(|r| !r.is_null()).collect())
    }
    fn api(&self, kind: &str) -> Result<Api<DynamicObject>> {
        let runtime = KubernetesController::runtime(self.target)?;
        let (group, version) = match kind {
            "StatefulSet" => ("apps", "v1"),
            "Service" | "ConfigMap" => ("", "v1"),
            _ => anyhow::bail!("unexpected resource in standard Redis chart: {kind}"),
        };
        Ok(Api::namespaced_with(
            self.client.clone(),
            runtime.namespace,
            &ApiResource::from_gvk(&GroupVersionKind::gvk(group, version, kind)),
        ))
    }
    fn ownership(&self, current: &DynamicObject) -> Result<()> {
        let labels = current.metadata.labels.as_ref().context("unowned Redis resource")?;
        for key in [
            "app.kubernetes.io/managed-by",
            "sigbot.io/worker-target",
            "sigbot.io/middleware",
        ] {
            ensure!(
                labels.get(key).map(String::as_str) == self.labels[key].as_str(),
                "Redis resource belongs to another target"
            );
        }
        Ok(())
    }
    pub async fn reconcile(&self, deployment: &MiddlewareDeployment) -> Result<WorkerHealth> {
        let mut health = WorkerHealth {
            ready: true,
            restarted: false,
        };
        for object in self.resources(deployment).await? {
            let kind = object["kind"].as_str().context("Redis chart resource kind required")?;
            let name = object["metadata"]["name"]
                .as_str()
                .context("Redis chart resource name required")?;
            let api = self.api(kind)?;
            let old = api.get_opt(name).await?;
            if let Some(old) = &old {
                self.ownership(old)?;
                if kind == "StatefulSet" {
                    ensure!(old.data["spec"]["selector"]==object["spec"]["selector"],"existing non-Bitnami Redis requires an explicit data migration; refusing to replace its topology");
                }
            }
            let updated = api
                .patch(
                    name,
                    &PatchParams::apply("sigbot-controller-redis"),
                    &Patch::Apply(&object),
                )
                .await?;
            if kind == "StatefulSet" {
                health.ready &= updated.data["status"]["readyReplicas"].as_u64() == Some(6)
                    && updated.data["status"]["observedGeneration"].as_i64() == updated.metadata.generation;
                health.restarted |= old
                    .as_ref()
                    .is_some_and(|o| o.metadata.generation != updated.metadata.generation);
            }
        }
        Ok(health)
    }
    pub async fn remove(&self) -> Result<WorkerHealth> {
        let selector = format!("sigbot.io/worker-target={},sigbot.io/middleware=redis", self.target.id);
        let mut removing = false;
        for kind in ["StatefulSet", "Service", "ConfigMap"] {
            let api = self.api(kind)?;
            for object in api.list(&ListParams::default().labels(&selector)).await?.items {
                self.ownership(&object)?;
                api.delete(
                    object.metadata.name.as_deref().context("Redis name required")?,
                    &DeleteParams::foreground(),
                )
                .await?;
                removing = true;
            }
        }
        Ok(WorkerHealth {
            ready: !removing,
            restarted: removing,
        })
    }
}
