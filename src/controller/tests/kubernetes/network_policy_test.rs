use crate::plan_test::Fixture;
use serde_json::{json, Value};
use sigbot_controller::kubernetes::kubernetes::KubernetesController;
use sigbot_core::config::config::{InternalApiProperties, StrategyProperties};
use sigbot_types::controller::{MiddlewareDeployment, MiddlewareResources, WorkerConfiguration};

struct PolicyFixture;
impl PolicyFixture {
    fn render(network: Value) -> Value {
        let mut plan = Fixture::plans().remove(0);
        let strategy: StrategyProperties = serde_json::from_value(json!({"policy":{"network":network}})).unwrap();
        plan.bind_strategy(Some(&strategy)).unwrap();
        serde_json::to_value(KubernetesController::network_policy(&plan, &Fixture::target()).unwrap()).unwrap()
    }
}

#[test]
fn strategy_none_ignores_generic_worker_egress_but_keeps_scoped_runtime_connections() {
    let mut plans = Fixture::plans();
    let strategy = plans.iter_mut().find(|plan| plan.module == "strategy").unwrap();
    strategy.bind_strategy(None).unwrap();
    let mut api = InternalApiProperties::default();
    api.endpoint = "http://sigbot-internal:9092".into();
    api.namespace = "e2e-sigbot-system".into();
    strategy.bind_api(&api).unwrap();
    let mut target = Fixture::target();
    if let WorkerConfiguration::Kubernetes { egress_cidrs, .. } = &mut target.configuration {
        *egress_cidrs = vec!["0.0.0.0/0".into()];
    }
    target.middleware.emqx = Some(MiddlewareDeployment {
        image: "emqx:6.3.2".into(),
        resources: MiddlewareResources {
            cpu_millis: 100,
            memory_mb: 128,
            storage_gb: 1,
        },
    });
    let policy = serde_json::to_value(KubernetesController::network_policy(strategy, &target).unwrap()).unwrap();
    assert_eq!(
        policy["spec"]["podSelector"]["matchLabels"]["sigbot.io/worker"],
        strategy.name
    );
    assert_eq!(policy["spec"]["policyTypes"], json!(["Ingress", "Egress"]));
    assert_eq!(policy["spec"]["ingress"], json!([]));
    let egress = policy["spec"]["egress"].as_array().unwrap();
    assert_eq!(egress.len(), 3);
    assert_eq!(
        egress[0]["ports"],
        json!([{"protocol":"UDP","port":53},{"protocol":"TCP","port":53}])
    );
    assert_eq!(
        egress[2]["to"][0],
        json!({"namespaceSelector":{"matchLabels":{"kubernetes.io/metadata.name":"e2e-sigbot-system"}},
            "podSelector":{"matchLabels":{"sigbot.io/component":"api"}}})
    );
    assert_eq!(egress[2]["ports"], json!([{"protocol":"TCP","port":9092}]));
    assert_eq!(
        egress[1]["to"][0]["podSelector"]["matchLabels"]["sigbot.io/worker-target"],
        target.id.to_string()
    );
    assert_eq!(egress[1]["ports"], json!([{"protocol":"TCP","port":1883}]));
    assert!(egress.iter().all(|rule| rule["to"]
        .as_array()
        .unwrap()
        .iter()
        .all(|peer| peer.get("ipBlock").is_none())));
    let feed = plans.iter().find(|plan| plan.module == "datafeed").unwrap();
    let policy = serde_json::to_value(KubernetesController::network_policy(feed, &target).unwrap()).unwrap();
    assert_eq!(policy["spec"]["egress"][1]["to"][0]["ipBlock"]["cidr"], "0.0.0.0/0");
}

#[test]
fn strategy_allowlist_and_denylist_render_dual_stack_network_policy() {
    let policy = PolicyFixture::render(json!({"mode":"allowlist","allowed":["10.0.0.0/8","2001:db8::/32"]}));
    assert_eq!(
        policy["spec"]["egress"][1]["to"],
        json!([
            {"ipBlock":{"cidr":"10.0.0.0/8"}}, {"ipBlock":{"cidr":"2001:db8::/32"}}
        ])
    );
    let policy = PolicyFixture::render(json!({"mode":"denylist","denied":["169.254.169.254/32","fd00::/8"]}));
    assert_eq!(
        policy["spec"]["egress"][1]["to"][0],
        json!({"ipBlock":{"cidr":"0.0.0.0/0","except":["169.254.169.254/32"]}})
    );
    assert_eq!(
        policy["spec"]["egress"][2]["to"][0],
        json!({"ipBlock":{"cidr":"::/0","except":["fd00::/8"]}})
    );
    let policy = PolicyFixture::render(json!({"mode":"denylist","denied":["0.0.0.0/0","::/0"]}));
    assert_eq!(policy["spec"]["egress"].as_array().unwrap().len(), 1);
}

#[test]
fn operator_policy_changes_worker_hash_and_invalid_policy_cannot_render() {
    let mut plan = Fixture::plans().remove(0);
    plan.bind_strategy(None).unwrap();
    let before = plan.specification_hash("sigbot:test", &()).unwrap();
    let strategy =
        serde_json::from_value(json!({"policy":{"network":{"mode":"allowlist","allowed":["10.0.0.0/8"]}}})).unwrap();
    plan.bind_strategy(Some(&strategy)).unwrap();
    assert_ne!(before, plan.specification_hash("sigbot:test", &()).unwrap());
    plan.configuration["services"]["component"]["strategy"]["policy"]["network"]["allowed"] = json!(["example.com"]);
    assert!(KubernetesController::network_policy(&plan, &Fixture::target()).is_err());
}

#[test]
fn tenant_workloads_cannot_use_the_platform_or_another_tenants_namespace() {
    let plan = Fixture::plans().remove(0);
    let mut target = Fixture::target();
    let mut settings = sigbot_core::config::config::ControllerProperties::default();
    if let WorkerConfiguration::Kubernetes { namespace, .. } = &mut target.configuration {
        *namespace = "sigbot-system".into();
    }
    assert!(KubernetesController::manifest(&plan, &settings, &target).is_err());
    if let WorkerConfiguration::Kubernetes { namespace, .. } = &mut target.configuration {
        *namespace = format!("e2e-sigbot-t{}", target.tenant_id);
    }
    assert!(KubernetesController::manifest(&plan, &settings, &target).is_err());
    settings.workers.namespace_prefix = "e2e-sigbot-t".into();
    KubernetesController::manifest(&plan, &settings, &target).unwrap();
}
