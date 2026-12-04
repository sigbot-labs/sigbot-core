"""Create real, isolated Authguard users and grants for the case's mock browser origin."""

import json
import hashlib
import os
import secrets
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from verifier.infra.authguard_policy import AuthguardPolicy
from verifier.infra.authguard_gateway import GatewayClient


class AuthguardIdentity:
    @staticmethod
    def path(context):
        return context.root / ".runtime" / f"authguard-user-{context.run_id}.json"

    @classmethod
    def prepare(cls, context):
        from verifier.infra.authguard import AuthguardDeployment

        path = cls.path(context)
        if os.environ.get("MARKETPULSE_AUTHGUARD_CREDENTIALS_FILE"):
            path = Path(os.environ["MARKETPULSE_AUTHGUARD_CREDENTIALS_FILE"])
            if not path.resolve().is_relative_to((context.root / ".runtime").resolve()):
                raise ValueError(
                    "Authguard fixture credentials must belong to this case"
                )
        if path.exists():
            if path.stat().st_mode & 0o077:
                raise ValueError("Authguard E2E user credentials must be owner-only")
            return json.loads(path.read_text())
        login = "sigbot-" + context.run_id.lower()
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
            ["sigbot:read", "sigbot:write"],
            ["api/**", "internal/**", "environment/**"],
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
    def delegation(cls, context, workflow_id):
        from verifier.infra.authguard import AuthguardDeployment

        operator = cls.prepare(context)
        env = context.config["scope"]["env"]
        digest = hashlib.sha256(env.encode()).hexdigest()[:12]
        path = (
            context.root
            / ".runtime"
            / f"authguard-delegation-{operator['principal_id']}-{workflow_id}-{digest}.json"
        )
        if path.exists():
            if path.stat().st_mode & 0o077:
                raise ValueError("Authguard delegation credentials must be owner-only")
            return json.loads(path.read_text())
        from verifier.infra.authguard_oidc import AuthguardOidc

        workload = AuthguardOidc.workload(
            context,
            workflow_id,
            api_token=os.environ[AuthguardDeployment.api_token],
            apply_runtime=lambda runtime: AuthguardDeployment.update_runtime(
                context, runtime
            ),
            ca_file=AuthguardDeployment.directory(context) / "ca.crt",
        )
        principal = workload["principal_id"]
        AuthguardPolicy.grant(
            context,
            principal,
            ["sigbot:write"],
            ["internal/datafeed", f"environment/{env}/workflow/{workflow_id}"],
            "Sigbot E2E ingestor",
            token=os.environ[AuthguardDeployment.api_token],
        )
        credentials = {
            "access_token": workload["access_token"],
            "principal_id": principal,
        }
        return credentials

    @classmethod
    def issue_context(cls, context, workflow_id):
        import grpc
        import jwt
        from envoy.service.auth.v3 import (
            attribute_context_pb2,
            external_auth_pb2,
            external_auth_pb2_grpc,
        )

        credentials = cls.delegation(context, workflow_id)
        if credentials.get("scope_token"):
            header = credentials["scope_token"]
            os.environ[
                "MARKETPULSE_AUTHGUARD_SCOPE_TOKEN_"
                + hashlib.sha256(header.encode()).hexdigest()[:12]
            ] = header
            return header
        with httpx.Client(timeout=15, trust_env=False) as client:
            response = client.get(
                context.endpoint("authguard_authn") + "/auth/oidc/jwks"
            )
            response.raise_for_status()
        token = credentials["access_token"]
        key_id = jwt.get_unverified_header(token).get("kid")
        keys = jwt.PyJWKSet.from_dict(response.json()).keys
        candidates = [key for key in keys if key.key_id == key_id] if key_id else keys
        assert len(candidates) == 1, "AuthN signing key selection was ambiguous"
        key = candidates[0]
        claims = jwt.decode(
            token,
            key.key,
            algorithms=["RS256"],
            issuer=context.endpoint("gateway"),
            audience="sigbot",
        )
        assert claims["principal_kind"] == "WORKLOAD"
        assert claims["sub"] == credentials["principal_id"]
        http = attribute_context_pb2.AttributeContext.HttpRequest(
            method="POST",
            path="/internal/datafeed",
            scheme="https",
            host=urlsplit(context.endpoint("gateway")).hostname,
            headers={"authorization": "Bearer " + token},
        )
        request = external_auth_pb2.CheckRequest(
            attributes=attribute_context_pb2.AttributeContext(
                request=attribute_context_pb2.AttributeContext.Request(http=http)
            )
        )
        with grpc.insecure_channel(context.endpoint("authguard_grpc")) as channel:
            result = external_auth_pb2_grpc.AuthorizationStub(channel).Check(
                request, timeout=15
            )
        assert (
            result.status.code == 0
        ), "real AuthZ rejected the internal Datafeed grant"
        header = next(
            (
                entry.header.value
                for entry in result.ok_response.headers
                if entry.header.key.lower() == "x-authguard-context"
            ),
            None,
        )
        assert header and header.startswith(
            "agctx1."
        ), "AuthZ did not issue a signed direct context"
        operator = cls.prepare(context)
        digest = hashlib.sha256(context.config["scope"]["env"].encode()).hexdigest()[
            :12
        ]
        path = (
            context.root
            / ".runtime"
            / f"authguard-delegation-{operator['principal_id']}-{workflow_id}-{digest}.json"
        )
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w") as stream:
            json.dump(
                {"principal_id": credentials["principal_id"], "scope_token": header},
                stream,
            )
        os.environ[
            "MARKETPULSE_AUTHGUARD_SCOPE_TOKEN_"
            + hashlib.sha256(header.encode()).hexdigest()[:12]
        ] = header
        return header
