"""Explicit external identity directory fixture; Authguard owns canonical Principals."""

import hmac
import json
import os
import re
import ssl
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit


class IdentityDirectoryHandler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        url = urlsplit(self.path)
        if url.path == "/healthz":
            self.reply(200, {"status": "ok"})
            return
        expected = "Bearer " + os.environ["MARKETPULSE_MOCK_TOKEN"]
        if not hmac.compare_digest(self.headers.get("Authorization", ""), expected):
            self.reply(401, {"error": "unauthorized"})
            return
        if url.path != "/search":
            self.reply(404, {"error": "not_found"})
            return
        query = parse_qs(url.query)
        identifier = query.get("id", query.get("search", [""]))[0]
        items = []
        if identifier.startswith("sigbot-ingestor-"):
            try:
                scope, _, workflow_id = identifier.removeprefix(
                    "sigbot-ingestor-"
                ).partition("-")
                workflow = uuid.UUID(workflow_id)
                if (
                    re.fullmatch(r"[0-9a-f]{12}", scope)
                    and str(workflow) == workflow_id
                ):
                    items.append(
                        {
                            "id": identifier,
                            "displayName": "Sigbot E2E ingestor",
                            "kind": "WORKLOAD",
                            "enabled": True,
                        }
                    )
            except ValueError:
                pass
        if "id" in query:
            self.reply(
                200 if items else 404, items[0] if items else {"error": "not_found"}
            )
        else:
            self.reply(200, {"items": items})

    def reply(self, status, payload):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class MockIdentityService:
    @staticmethod
    def main():
        server = ThreadingHTTPServer(("0.0.0.0", 8080), IdentityDirectoryHandler)
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain("/etc/identity/tls/tls.crt", "/etc/identity/tls/tls.key")
        server.socket = tls.wrap_socket(server.socket, server_side=True)
        server.serve_forever()


if __name__ == "__main__":
    MockIdentityService.main()
