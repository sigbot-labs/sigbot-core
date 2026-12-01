"""Owned TLS material for the portable external market/policy API fixtures."""

import base64
from verifier.infra.tls import CaseTls


class MarketDeployment:
    @staticmethod
    def configure(context):
        directory = context.root / ".runtime/market-tls"
        namespace = context.config["deployment"]["namespace"]
        names = f"DNS:market.e2e.test,DNS:mock-market-api,DNS:mock-market-api.{namespace}.svc.cluster.local,IP:127.0.0.1"
        CaseTls.generate(directory, "market.e2e.test", names, "tls", key_mode=0o444)

    @staticmethod
    def prepare_secrets(context):
        directory = context.root / ".runtime/market-tls"
        context.controller().apply(
            {
                "apiVersion": "v1",
                "kind": "Secret",
                "type": "kubernetes.io/tls",
                "metadata": {
                    "name": "marketpulse-market-tls",
                    "namespace": context.config["deployment"]["namespace"],
                },
                "data": {
                    "tls.key": base64.b64encode(
                        (directory / "tls.key").read_bytes()
                    ).decode(),
                    "tls.crt": base64.b64encode(
                        (directory / "tls.crt").read_bytes()
                    ).decode(),
                },
            }
        )
