"""Bound the case collector and start each workflow with a fresh trace store."""


class JaegerConfiguration:
    @staticmethod
    def reset(context):
        if context.round_number > 1:
            return
        deployer = context.controller()
        if context.deployer == "docker":
            deployer.command(
                deployer.prefix()
                + [
                    "up",
                    "-d",
                    "--no-deps",
                    "--no-build",
                    "--pull",
                    "never",
                    "--force-recreate",
                    "jaeger",
                ]
            )
            return
        names = context.config["deployment"]["kubernetes"]
        workload = names["workloads"]["jaeger"]
        query = names["services"]["jaeger_query"]
        deployment = deployer.resource("deployment", workload)
        assert (
            deployment["metadata"]["annotations"]["meta.helm.sh/release-name"]
            == "sigbot"
        )
        container = deployment["spec"]["template"]["spec"]["containers"][0]
        container["resources"]["limits"]["memory"] = "1Gi"
        environment = {
            "GOMEMLIMIT": "384MiB",
            "SPAN_STORAGE_TYPE": "badger",
            "BADGER_EPHEMERAL": "true",
        }
        container["env"] = [
            item
            for item in container.get("env", [])
            if item["name"] not in {*environment, "MEMORY_MAX_TRACES"}
        ]
        container["env"].extend(
            {"name": name, "value": value} for name, value in environment.items()
        )
        deployment["spec"]["template"].setdefault("metadata", {}).setdefault(
            "annotations", {}
        )["sigbot.io/e2e-run"] = context.run_id
        deployer.apply(deployment)
        deployer.rollout(workload)
        for forward in context.config["deployment"]["kubernetes"]["port_forwards"]:
            if forward["service"] == query:
                deployer.port_forward(
                    query,
                    forward["port"],
                    forward["remote"],
                    context.root / ".runtime/kube-forwards.json",
                    restart=True,
                )
