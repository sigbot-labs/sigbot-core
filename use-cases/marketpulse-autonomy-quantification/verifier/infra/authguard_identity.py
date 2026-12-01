"""Create real, isolated Authguard users and grants for the case's mock browser origin."""

import json
import hashlib
import os
import secrets
import ssl
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx


class GatewayClient:
    def __init__(self, context):
        self.origin = urlsplit(context.endpoint("gateway"))
        from verifier.infra.authguard import AuthguardDeployment

        tls = ssl.create_default_context(
            cafile=AuthguardDeployment.directory(context) / "ca.crt"
        )
        self.client = httpx.Client(
            verify=tls,
            timeout=30,
            trust_env=False,
            headers={"host": self.origin.netloc},
        )

    def request(self, method, path, **kwargs):
        request = self.client.build_request(
            method,
            f"https://127.0.0.1:{self.origin.port}{path}",
            **kwargs,
        )
        request.extensions["sni_hostname"] = self.origin.hostname
        return self.client.send(request)

    def close(self):
        self.client.close()

    def identity(self, access_token, timeout_seconds):
        deadline = time.monotonic() + timeout_seconds
        while True:
            response = self.request(
                "GET",
                "/api/v1/identity",
                headers={"authorization": "Bearer " + access_token},
            )
            remaining = deadline - time.monotonic()
            if response.status_code not in {502, 503, 504} or remaining <= 0:
                return response
            time.sleep(min(1, remaining))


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
        gateway = GatewayClient(context)
        try:
            metadata = gateway.request("GET", "/.well-known/authn.json")
            metadata.raise_for_status()
            assert (
                metadata.json()["application"]["id"] == "sigbot"
            ), "Gateway did not preserve the mock application Host"
            registration = gateway.request(
                "POST",
                "/auth/standalone/register",
                json={
                    "login": login,
                    "password": password,
                    "displayName": "Sigbot E2E operator",
                },
            )
            registration.raise_for_status()
            authentication = registration.json()
        finally:
            gateway.close()
        principal = authentication["principal"]["principalId"]
        os.environ["MARKETPULSE_AUTHGUARD_ACCESS_TOKEN"] = authentication["accessToken"]
        with httpx.Client(
            timeout=30,
            trust_env=False,
            headers={
                "authorization": "Bearer " + os.environ[AuthguardDeployment.api_token]
            },
        ) as client:
            url = context.endpoint("authguard_api") + "/api/v1/policy"
            current = client.get(url)
            current.raise_for_status()
            revision = current.json()["revision"]
            policy = cls.policy(context, principal, revision)
            response = client.put(url, headers={"If-Match": str(revision)}, json=policy)
            response.raise_for_status()
        gateway = GatewayClient(context)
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
            "access_token": authentication["accessToken"],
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
                    "issuer": "actual Authguard standalone registration",
                    "gateway_tls_certificate_verified": True,
                    "mock_application_host": urlsplit(
                        context.endpoint("gateway")
                    ).hostname,
                    "policy_revision": response.json()["revision"],
                    "sigbot_identity_verified_through_gateway": True,
                },
                indent=2,
            ),
        )
        return credentials

    @staticmethod
    def policy(context, principal, revision):
        scope = context.config["scope"]
        base = f"urn:iam:default:sigbot:global:{scope['tenant_id']}:"
        domain = context.config["deployment"]["authguard"]["domain"]
        actions = []
        for action, methods in (
            ("sigbot:read", ["GET", "HEAD"]),
            ("sigbot:write", ["POST", "PUT", "PATCH", "DELETE"]),
        ):
            matchers = []
            for index, path in enumerate(
                (
                    "/api/v1/{collection}",
                    "/api/v1/{collection}/{id}",
                    "/api/v1/{collection}/{id}/{operation}",
                    "/internal/datafeed",
                )
            ):
                matchers.append(
                    {
                        "id": f"{action.rsplit(':', 1)[1]}-{index}",
                        "methods": methods,
                        "hosts": [domain],
                        "path": path,
                        "resource_urn": base + path.lstrip("/"),
                        "parent_urns": [],
                    }
                )
            actions.append(
                {
                    "identifier": action,
                    "description": "Isolated Sigbot E2E access",
                    "route_matchers": matchers,
                }
            )
        resources = ["api/**", "internal/**", "environment/**"]
        return {
            "id": "default",
            "revision": revision,
            "name": "Sigbot isolated E2E policy",
            "description": "Test-user grants created through the real Authguard control API",
            "actions": actions,
            "roles": [
                {
                    "id": "sigbot-e2e-operator",
                    "name": "Sigbot E2E operator",
                    "description": "Case-local workflow operations",
                    "action_ids": ["sigbot:read", "sigbot:write"],
                }
            ],
            "role_bindings": [
                {
                    "id": f"sigbot-e2e-{i}",
                    "principal_id": principal,
                    "role_id": "sigbot-e2e-operator",
                    "effect": "ALLOW",
                    "resource_urn": base + resource,
                    "conditions": {},
                }
                for i, resource in enumerate(resources)
            ],
        }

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
        gateway = GatewayClient(context)
        try:
            response = gateway.request(
                "POST",
                "/auth/standalone/register",
                json={
                    "login": f"svc-{operator['principal_id'][-12:]}-{workflow_id}-{digest[:8]}",
                    "password": secrets.token_urlsafe(32),
                    "displayName": "Sigbot isolated workflow ingestor",
                },
            )
            response.raise_for_status()
            authentication = response.json()
        finally:
            gateway.close()
        os.environ["MARKETPULSE_AUTHGUARD_DELEGATION_TOKEN"] = authentication[
            "accessToken"
        ]
        principal = authentication["principal"]["principalId"]
        with httpx.Client(
            timeout=30,
            trust_env=False,
            headers={
                "authorization": "Bearer " + os.environ[AuthguardDeployment.api_token]
            },
        ) as client:
            url = context.endpoint("authguard_api") + "/api/v1/policy"
            current = client.get(url)
            current.raise_for_status()
            policy = current.json()
            revision = policy["revision"]
            role = "sigbot-e2e-ingestor"
            if not any(item["id"] == role for item in policy["roles"]):
                policy["roles"].append(
                    {
                        "id": role,
                        "name": "Isolated workflow ingestor",
                        "description": "Only the frozen workflow may use its internal ingestion grant",
                        "action_ids": ["sigbot:write"],
                    }
                )
            base = (
                f"urn:iam:default:sigbot:global:{context.config['scope']['tenant_id']}:"
            )
            for index, resource in enumerate(
                ("internal/datafeed", f"environment/{env}/workflow/{workflow_id}")
            ):
                policy["role_bindings"].append(
                    {
                        "id": f"{principal}-{index}",
                        "principal_id": principal,
                        "role_id": role,
                        "effect": "ALLOW",
                        "resource_urn": base + resource,
                        "conditions": {},
                    }
                )
            updated = client.put(url, headers={"If-Match": str(revision)}, json=policy)
            updated.raise_for_status()
        credentials = {
            "access_token": authentication["accessToken"],
            "principal_id": principal,
        }
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w") as stream:
            json.dump(credentials, stream)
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
                context.endpoint("authguard_authn") + "/.well-known/jwks.json"
            )
            response.raise_for_status()
        token = credentials["access_token"]
        key_id = jwt.get_unverified_header(token).get("kid")
        keys = jwt.PyJWKSet.from_dict(response.json()).keys
        candidates = [key for key in keys if key.key_id == key_id] if key_id else keys
        assert len(candidates) == 1, "AuthN signing key selection was ambiguous"
        key = candidates[0]
        jwt.decode(
            token,
            key.key,
            algorithms=["RS256"],
            issuer=context.endpoint("gateway") + "/auth",
            audience="sigbot",
        )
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
        credentials["scope_token"] = header
        path.write_text(json.dumps(credentials))
        os.environ[
            "MARKETPULSE_AUTHGUARD_SCOPE_TOKEN_"
            + hashlib.sha256(header.encode()).hexdigest()[:12]
        ] = header
        return header
