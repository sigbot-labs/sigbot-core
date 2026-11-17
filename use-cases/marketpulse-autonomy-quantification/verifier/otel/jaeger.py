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
        assert deployment["metadata"]["annotations"][
            "meta.helm.sh/release-name"
        ] == next(
            item["release"]
            for item in context.config["deployment"]["components"]
            if item["directory"] == "sigbot"
        )
        container = deployment["spec"]["template"]["spec"]["containers"][0]
        container["env"] = [
            item for item in container.get("env", []) if item["name"] != "GOMEMLIMIT"
        ]
        container["env"].append({"name": "GOMEMLIMIT", "value": "384MiB"})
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
