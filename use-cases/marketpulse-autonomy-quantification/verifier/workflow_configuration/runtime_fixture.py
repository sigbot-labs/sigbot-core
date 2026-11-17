"""An explicit Authguard issuer fixture for the case's internal API process."""

import base64
import hashlib
import hmac
import json
import secrets
import time


class RuntimeApiFixture:
    signing_variable = "AUTHGUARD__AUTHZ__SCOPE_DELIVERY__DIRECT_CONTEXT_HMAC_KEY"

    def __init__(self, configuration):
        self.configuration = configuration
        directory = configuration.context.report_root / "runtime"
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = directory / "authguard-fixture.key"
        if not path.exists():
            with path.open("x") as stream:
                path.chmod(0o600)
                stream.write(secrets.token_urlsafe(48))
        if path.stat().st_mode & 0o077:
            raise ValueError("the fixture signing key must be owner-only")
        self.signing_key = path.read_text()

    @staticmethod
    def encode(value):
        return base64.urlsafe_b64encode(value).rstrip(b"=").decode()

    def token(self, workflow_id=None):
        tenant = self.configuration.scope["tenant_id"]
        env = self.configuration.scope["env"]
        workflow = workflow_id or self.configuration.workflow_id
        resource = f"urn:iam:default:sigbot:global:{tenant}:internal/datafeed"
        now = int(time.time())
        payload = {
            "version": 3,
            "principal_id": "marketpulse-datafeed-fixture",
            "action": "sigbot:write",
            "resource_urn": resource,
            "allow_resource_urns": [
                resource,
                f"urn:iam:default:sigbot:global:{tenant}:environment/{env}/workflow/{workflow}",
            ],
            "deny_resource_urns": [],
            "policy_revision": 1,
            "issued_at_epoch_seconds": now,
            "expires_at_epoch_seconds": now + 3600,
        }
        encoded = "agctx1." + self.encode(
            json.dumps(payload, separators=(",", ":")).encode()
        )
        signature = hmac.new(
            self.signing_key.encode(), encoded.encode(), hashlib.sha256
        ).digest()
        return encoded + "." + self.encode(signature)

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
        return {"dag_config": {"nodes": nodes}}
