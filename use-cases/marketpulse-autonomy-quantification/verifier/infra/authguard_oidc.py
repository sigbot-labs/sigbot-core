"""Real OIDC user ceremonies and an independent, SDK-authenticated WORKLOAD fixture."""

import base64
import hashlib
import json
import os
import secrets
import socket
import time
import uuid
from contextlib import closing
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import jwt
import yaml

from verifier.infra.authguard_policy import AuthguardPolicy
from verifier.infra.authguard_gateway import GatewayClient
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa


class AuthguardOidc:
    clients = {}

    @staticmethod
    def configure(context, runtime, directory_token_env):
        runtime["authz"]["principal_discovery"]["custom"] = [
            {
                "enabled": True,
                "discovery_id": "sigbot-e2e-directory",
                "url": "http://mock-identity-api:8080",
                "issuer": "urn:sigbot:e2e:directory",
                "jwt_token": "${" + directory_token_env + "}",
                "allow_insecure_http": True,
                "request": {"path": "search"},
                "response": {
                    "array_path": "/items",
                    "id_attr": "id",
                    "display_name_attr": "displayName",
                    "kind_attr": "kind",
                    "enabled_attr": "enabled",
                },
            }
        ]

    @staticmethod
    def register_user(context, gateway, login, password):
        metadata = gateway.request("GET", "/.well-known/authn.json")
        metadata.raise_for_status()
        assert metadata.json()["bizApp"]["id"] == "sigbot"
        registration = gateway.request(
            "POST",
            "/auth/password/register",
            json={
                "login": login,
                "password": password,
                "displayName": "Sigbot E2E operator",
            },
        )
        registration.raise_for_status()
        principal = registration.json()["principal"]
        assert "accessToken" not in registration.json()
        verifier, state, nonce = (secrets.token_urlsafe(48) for _ in range(3))
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .decode()
            .rstrip("=")
        )
        redirect = context.endpoint("gateway") + "/auth/oidc/callback"
        authorization = gateway.request(
            "GET",
            "/auth/oidc/authorize?"
            + urlencode(
                {
                    "client_id": "sigbot",
                    "redirect_uri": redirect,
                    "response_type": "code",
                    "scope": "openid profile api",
                    "code_challenge": challenge,
                    "code_challenge_method": "S256",
                    "state": state,
                    "nonce": nonce,
                }
            ),
        )
        assert authorization.status_code == 303
        query = parse_qs(urlsplit(authorization.headers["location"]).query)
        assert query["state"] == [state]
        form = {
            "grant_type": "authorization_code",
            "client_id": "sigbot",
            "redirect_uri": redirect,
            "code": query["code"][0],
            "code_verifier": verifier,
        }
        token = gateway.request("POST", "/auth/oidc/token", data=form)
        token.raise_for_status()
        discovery = gateway.request("GET", "/.well-known/openid-configuration")
        discovery.raise_for_status()
        keys = gateway.request("GET", urlsplit(discovery.json()["jwks_uri"]).path)
        keys.raise_for_status()
        header = jwt.get_unverified_header(token.json()["id_token"])
        key = next(
            key
            for key in jwt.PyJWKSet.from_dict(keys.json()).keys
            if key.key_id == header["kid"]
        )
        claims = jwt.decode(
            token.json()["id_token"],
            key.key,
            algorithms=["RS256"],
            issuer=context.endpoint("gateway"),
            audience="sigbot",
        )
        assert claims["nonce"] == nonce and claims["sub"] == principal["principalId"]
        assert gateway.request("POST", "/auth/oidc/token", data=form).status_code == 400
        return {"principal": principal, "accessToken": token.json()["access_token"]}

    @classmethod
    def workload(cls, context, workflow_id, *, api_token, apply_runtime, ca_file):
        directory = context.root / ".runtime"
        scope = context.config["scope"]
        scope_key = hashlib.sha256(
            (scope["tenant_id"] + "\0" + scope["env"]).encode()
        ).hexdigest()[:12]
        client_id = f"sigbot-ingestor-{scope_key}-{workflow_id}"
        identity = f"{context.deployer}-{context.run_id}-{scope_key}-{workflow_id}"
        state_file = directory / f"authguard-workload-{identity}.json"
        if not state_file.exists():
            with AuthguardPolicy.client(context, api_token) as client:
                response = client.post(
                    "principal-discovery/materialize",
                    json={
                        "reference": {
                            "provider_id": "sigbot-e2e-directory",
                            "issuer": "urn:sigbot:e2e:directory",
                            "external_id": client_id,
                        }
                    },
                )
                response.raise_for_status()
                principal = response.json()
            assert principal["kind"] == "WORKLOAD" and principal["status"] == "ACTIVE"
            assert uuid.UUID(principal["id"]).version == 7
            key_file = directory / f"authguard-workload-{identity}.pem"
            if key_file.exists():
                key = serialization.load_pem_private_key(
                    key_file.read_bytes(), password=None
                )
            else:
                key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
                descriptor = os.open(
                    key_file, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600
                )
                with os.fdopen(descriptor, "wb") as stream:
                    stream.write(
                        key.private_bytes(
                            serialization.Encoding.PEM,
                            serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption(),
                        )
                    )
            public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
            public.update(kid="sigbot-e2e-primary", alg="RS256", use="sig")
            values = yaml.safe_load((directory / "authguard-values.yaml").read_text())
            runtime = yaml.safe_load(
                values["authguard-middleware"]["authguard"]["authguard-config"]
            )
            runtime["authn"]["oidc"]["clients"][client_id] = {
                "grantTypes": ["client_credentials"],
                "tokenEndpointAuthMethod": "private_key_jwt",
                "jwks": {"keys": [public]},
                "principalId": principal["id"],
                "audience": "sigbot",
                "tokenTtl": "5m",
                "scopes": ["api"],
                "claims": {
                    "tenant_id": context.config["scope"]["tenant_id"],
                    "env": context.config["scope"]["env"],
                    "component": "datafeed",
                },
            }
            apply_runtime(runtime)
            state = {"principal_id": principal["id"], "key_file": str(key_file)}
            descriptor = os.open(
                state_file, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600
            )
            with os.fdopen(descriptor, "w") as stream:
                json.dump(state, stream)
        state = json.loads(state_file.read_text())
        cls.wait_authn(context, ca_file)
        from sdk.authn import AuthguardAuthnClient

        host = urlsplit(context.endpoint("gateway")).hostname
        resolver = socket.getaddrinfo
        configuration = {
            "NO_PROXY": host,
            "no_proxy": host,
            "AUTHGUARD__SDK__AUTHN__TOKEN_ENDPOINT": context.endpoint("gateway")
            + "/auth/oidc/token",
            "AUTHGUARD__SDK__AUTHN__CLIENT_ID": client_id,
            "AUTHGUARD__SDK__AUTHN__KEY_ID": "sigbot-e2e-primary",
            "AUTHGUARD__SDK__AUTHN__PRIVATE_KEY_FILE": state["key_file"],
            "AUTHGUARD__SDK__AUTHN__SCOPE": "api",
            "AUTHGUARD__SDK__AUTHN__TLS_CA_FILE": str(ca_file),
        }
        # Resolve only this fixture's domain inside this SDK call; retain normal TLS/SNI validation.
        with patch.dict(os.environ, configuration), patch(
            "socket.getaddrinfo",
            side_effect=lambda name, *args, **kwargs: resolver(
                "127.0.0.1" if name == host else name, *args, **kwargs
            ),
        ):
            key = (
                context.endpoint("gateway"),
                state["principal_id"],
                state["key_file"],
            )
            if key not in cls.clients:
                cls.clients[key] = AuthguardAuthnClient.for_workload_identity()
            token = cls.clients[key].get_access_token()
            assert cls.clients[key].get_access_token() == token
        return {"principal_id": state["principal_id"], "access_token": token}

    @staticmethod
    def wait_authn(context, ca_file):
        deadline = time.monotonic() + context.timeout_seconds
        with closing(GatewayClient(context, ca_file)) as gateway:
            while True:
                try:
                    response = gateway.request(
                        "GET", "/.well-known/openid-configuration"
                    )
                    if response.status_code == 200:
                        assert response.json()["issuer"] == context.endpoint("gateway")
                        return
                except httpx.TransportError:
                    pass
                if time.monotonic() >= deadline:
                    raise TimeoutError(
                        "Updated AuthN did not become ready through the Gateway"
                    )
                time.sleep(1)
