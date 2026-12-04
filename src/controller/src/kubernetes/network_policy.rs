//! Pod network boundaries are rendered before the worker Deployment is applied.
use super::kubernetes::KubernetesController;
use crate::worker::plan::WorkerPlan;
use anyhow::{ensure, Result};
use k8s_openapi::api::networking::v1::NetworkPolicy;
use serde_json::{json, Value};
use sigbot_core::config::config::{StrategyNetworkMode, StrategyPolicyProperties};
use sigbot_types::controller::WorkerInfo;

pub(super) struct WorkerNetworkPolicy;

impl WorkerNetworkPolicy {
    pub(super) fn manifest(plan: &WorkerPlan, target: &WorkerInfo) -> Result<NetworkPolicy> {
        let runtime = KubernetesController::runtime(target)?;
        let mut egress = vec![
            json!({"to":[{"namespaceSelector":{"matchLabels":{"kubernetes.io/metadata.name":"kube-system"}},"podSelector":{"matchLabels":{"k8s-app":"kube-dns"}}}],"ports":[{"protocol":"UDP","port":53},{"protocol":"TCP","port":53}]}),
        ];
        if plan.module == "strategy" {
            Self::strategy_egress(plan, &mut egress)?;
        } else if !runtime.egress_cidrs.is_empty() {
            ensure!(
                !runtime.egress_ports.is_empty(),
                "explicit worker egress ports required"
            );
            egress.push(json!({"to":runtime.egress_cidrs.iter().map(|cidr|json!({"ipBlock":{"cidr":cidr}})).collect::<Vec<_>>(),"ports":runtime.egress_ports.iter().map(|port|json!({"protocol":"TCP","port":port})).collect::<Vec<_>>() }));
        }
        // Pod selectors without namespace selectors are restricted to this
        // namespace; service routing never opens an arbitrary tenant subnet.
        for target in &plan.service_targets {
            egress.push(
                json!({"to":[{"podSelector":{"matchLabels":{"sigbot.io/worker":target.worker_name}}}],
                "ports":[{"protocol":"TCP","port":target.port}]}),
            );
        }
        for kind in crate::worker::middleware::MiddlewareKind::ALL {
            if crate::worker::middleware::MiddlewareTopology::new(target)
                .deployment(kind)
                .is_some()
            {
                egress.push(json!({
                    "to":[{"podSelector":{"matchLabels":{
                        "sigbot.io/worker-target":target.id.to_string(),
                        "sigbot.io/middleware":kind.as_str()
                    }}}],
                    "ports":[{"protocol":"TCP","port":kind.port()}]
                }));
            }
        }
        Self::api_egress(plan, &mut egress)?;
        let ingress = plan
            .service
            .iter()
            .filter(|service| !service.client_workers.is_empty() || !service.client_modules.is_empty())
            .map(|service| {
                let mut sources = service
                    .client_workers
                    .iter()
                    .map(|worker| json!({"podSelector":{"matchLabels":{"sigbot.io/worker":worker}}}))
                    .collect::<Vec<_>>();
                sources.extend(
                    service
                        .client_modules
                        .iter()
                        .map(|module| json!({"podSelector":{"matchLabels":{"sigbot.io/module":module}}})),
                );
                json!({"from":sources,"ports":[{"protocol":"TCP","port":service.port}]})
            })
            .collect::<Vec<_>>();
        Ok(serde_json::from_value(
            json!({"apiVersion":"networking.k8s.io/v1","kind":"NetworkPolicy","metadata":{"name":plan.name,"namespace":runtime.namespace,"labels":{"app.kubernetes.io/managed-by":"sigbot-controller","sigbot.io/worker":plan.name}},"spec":{"podSelector":{"matchLabels":{"sigbot.io/worker":plan.name}},"policyTypes":["Ingress","Egress"],"ingress":ingress,"egress":egress}}),
        )?)
    }

    fn strategy_egress(plan: &WorkerPlan, egress: &mut Vec<Value>) -> Result<()> {
        let policy: StrategyPolicyProperties = plan
            .configuration
            .pointer("/services/component/strategy/policy")
            .cloned()
            .map(serde_json::from_value)
            .transpose()?
            .unwrap_or_default();
        let network = policy.network;
        network.validate()?;
        match network.mode {
            StrategyNetworkMode::None => {}
            StrategyNetworkMode::Allowlist => {
                egress.push(json!({"to": network.allowed.iter()
                    .map(|cidr| json!({"ipBlock":{"cidr":cidr}})).collect::<Vec<_>>() }));
            }
            StrategyNetworkMode::Denylist => {
                for root in ["0.0.0.0/0", "::/0"] {
                    // A family-wide deny emits no rule for that address family.
                    if network.denied.iter().any(|cidr| cidr == root) {
                        continue;
                    }
                    let except = network
                        .denied
                        .iter()
                        .filter(|cidr| cidr.contains(':') == root.contains(':'))
                        .collect::<Vec<_>>();
                    egress.push(json!({"to":[{"ipBlock":{"cidr":root,"except":except}}]}));
                }
            }
        }
        Ok(())
    }

    fn api_egress(plan: &WorkerPlan, egress: &mut Vec<Value>) -> Result<()> {
        if let Some(endpoint) = plan
            .environment
            .get("SIGBOT__SERVICES__PLATFORM__API__INTERNAL__ENDPOINT")
        {
            let endpoint = url::Url::parse(endpoint)?;
            let port = endpoint
                .port_or_known_default()
                .ok_or_else(|| anyhow::anyhow!("internal API port required"))?;
            let namespace = plan
                .environment
                .get("SIGBOT__SERVICES__PLATFORM__API__INTERNAL__NAMESPACE")
                .ok_or_else(|| anyhow::anyhow!("internal API namespace required"))?;
            egress.push(json!({
                "to":[{"namespaceSelector":{"matchLabels":{"kubernetes.io/metadata.name":namespace}},
                    "podSelector":{"matchLabels":{"sigbot.io/component":"api"}}}],
                "ports":[{"protocol":"TCP","port":port}]
            }));
        }
        Ok(())
    }
}
