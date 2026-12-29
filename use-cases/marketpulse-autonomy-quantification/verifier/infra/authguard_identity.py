"""Create real, isolated Authguard users and grants for the case's mock browser origin."""

import json
import os
import secrets
from pathlib import Path
from urllib.parse import urlsplit

from verifier.infra.authguard_policy import AuthguardPolicy
from verifier.infra.authguard_gateway import GatewayClient


class AuthguardIdentity:
    @staticmethod
    def path(context):
        directory = context.root / ".runtime"
        configured = os.environ.get("MARKETPULSE_AUTHGUARD_CREDENTIALS_FILE")
        path = (
            Path(configured)
            if configured
            else directory / f"authguard-user-{context.run_id}.json"
        )
        if not path.resolve().is_relative_to(directory.resolve()):
            raise ValueError("Authguard fixture credentials must belong to this case")
        return path

    @classmethod
    def prepare(cls, context):
        from verifier.infra.authguard import AuthguardDeployment

        path = cls.path(context)
        if path.exists():
            if path.stat().st_mode & 0o077:
                raise ValueError("Authguard E2E user credentials must be owner-only")
            return json.loads(path.read_text())
        login = "sigbot-" + context.run_id.lower() + "@sigbot.e2e.test"
        password = secrets.token_urlsafe(24) + "aA1!"
        os.environ["MARKETPULSE_E2E_PASSWORD"] = password
        ca_file = AuthguardDeployment.directory(context) / "ca.crt"
        gateway = GatewayClient(context, ca_file)
        try:
            from verifier.infra.authguard_oidc import AuthguardOidc

            authentication = AuthguardOidc.register_user(
                context, gateway, login, password
            )
        finally:
            gateway.close()
        principal = authentication["principal"]["principalId"]
        AuthguardPolicy.grant(
            context,
            principal,
            "Sigbot E2E operator",
            token=os.environ[AuthguardDeployment.api_token],
        )
        gateway = GatewayClient(context, ca_file)
        try:
            who = gateway.identity(
                authentication["accessToken"], context.timeout_seconds
            )
            assert (
                who.status_code == 200
            ), f"real Gateway authorization failed: HTTP {who.status_code}: {who.text[:400]}"
            assert who.json()["principal_id"] == principal
            assert who.json()["tenant_id"] == context.config["scope"]["tenant_id"]
        finally:
            gateway.close()
        credentials = {
            "login": login,
            "password": password,
            "totp_secret": authentication["totp_secret"],
            "last_totp_counter": authentication["last_totp_counter"],
            "principal_id": principal,
            "origin": context.endpoint("gateway"),
        }
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w") as stream:
            json.dump(credentials, stream)
        os.environ["MARKETPULSE_AUTHGUARD_CREDENTIALS_FILE"] = str(path)
        context.evidence(
            "authguard-identity.json",
            json.dumps(
                {
                    "principal_id": principal,
                    "issuer": "actual Authguard password ceremony and OIDC code exchange",
                    "gateway_tls_certificate_verified": True,
                    "mock_application_host": urlsplit(
                        context.endpoint("gateway")
                    ).hostname,
                    "authentication_flow": "authorization_code + S256 PKCE",
                    "sigbot_identity_verified_through_gateway": True,
                },
                indent=2,
            ),
        )
        return credentials

    @classmethod
    def workload(cls, context, workflow_id):
        from verifier.infra.authguard import AuthguardDeployment

        from verifier.infra.authguard_oidc import AuthguardOidc

        workload = AuthguardOidc.workload(
            context,
            workflow_id,
            api_token=os.environ[AuthguardDeployment.api_token],
            apply_runtime=lambda runtime: AuthguardDeployment.update_oidc_clients(
                context, runtime
            ),
            ca_file=AuthguardDeployment.directory(context) / "ca.crt",
        )
        principal = workload["principal_id"]
        AuthguardPolicy.grant(
            context,
            principal,
            "Sigbot E2E ingestor",
            workflow_id=workflow_id,
            token=os.environ[AuthguardDeployment.api_token],
        )
        credentials = {
            "access_token": workload["access_token"],
            "principal_id": principal,
            "environment": workload["environment"],
        }
        return credentials
