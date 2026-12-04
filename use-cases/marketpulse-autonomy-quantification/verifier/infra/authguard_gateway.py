"""Verified HTTPS transport through the case-owned business Gateway."""

import ssl
import time
from urllib.parse import urlsplit

import httpx


class GatewayClient:
    def __init__(self, context, ca_file):
        self.origin = urlsplit(context.endpoint("gateway"))
        tls = ssl.create_default_context(cafile=ca_file)
        self.client = httpx.Client(
            verify=tls,
            timeout=30,
            trust_env=False,
            headers={
                "host": self.origin.netloc,
                "origin": self.origin.scheme + "://" + self.origin.netloc,
            },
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
