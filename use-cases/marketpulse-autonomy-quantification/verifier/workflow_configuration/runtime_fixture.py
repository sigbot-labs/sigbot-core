"""Authguard-issued workload grants for the actual internal API process."""

import os


class RuntimeApiFixture:
    signing_variable = "AUTHGUARD__AUTHZ__SCOPE_DELIVERY__DIRECT_CONTEXT_HMAC_KEY"

    def __init__(self, configuration):
        self.configuration = configuration
        directory = configuration.context.report_root / "runtime"
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.signing_key = os.environ[self.signing_variable]

    def token(self, workflow_id=None):
        from verifier.infra.authguard_identity import AuthguardIdentity

        return AuthguardIdentity.issue_context(
            self.configuration.context, workflow_id or self.configuration.workflow_id
        )

    def environment(self, command):
        variables = {
            "SIGBOT__SERVICES__PLATFORM__API__GRPC__ENDPOINT": "http://127.0.0.1:19481",
            "SIGBOT__SECRETS__VALUES__RUNTIME_API_TOKEN": self.token(),
        }
        if command == "api":
            variables.update(
                {
                    self.signing_variable: self.signing_key,
                    "SIGBOT__SERVER__HOST": "0.0.0.0",
                    "SIGBOT__SERVER__PORT": "19480",
                    "SIGBOT__SERVICES__PLATFORM__API__GRPC__BIND_ADDRESS": "0.0.0.0:19481",
                }
            )
        return variables

    def snapshot(self):
        nodes = []
        for _, command, argument in self.configuration.services():
            if command == "api":
                continue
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
