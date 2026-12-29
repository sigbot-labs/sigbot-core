"""Workload SDK configuration and the frozen runtime graph."""


class RuntimeApiFixture:
    def __init__(self, configuration):
        self.configuration = configuration

    def environment(self, command, workflow_id=None):
        from verifier.infra.authguard_identity import AuthguardIdentity

        context = self.configuration.context
        variables = {
            "SIGBOT__SERVICES__PLATFORM__API__INTERNAL__ENDPOINT": context.endpoint(
                "gateway"
            )
        }
        if command == "datafeed":
            identity = AuthguardIdentity.workload(
                context, workflow_id or self.configuration.workflow_id
            )
            variables.update(
                {
                    key: value
                    for key, value in identity["environment"].items()
                    if key.startswith("AUTHGUARD__SDK__AUTHN__")
                }
            )
        return variables

    def snapshot(self):
        nodes = []
        for _, command, argument in self.configuration.services():
            properties = (
                argument.get("properties") or argument["datafeed_config"]["properties"]
            )
            nodes.append(
                {"id": int(properties["node_id"]), "config": {"module": command}}
            )
        return {
            "dag_config": {"nodes": nodes},
            "execution_mode": self.configuration.mode,
        }
