"""One fresh browser session; every UI and API request traverses the HTTPS Gateway."""

import json
from contextlib import ExitStack
from urllib.parse import urlsplit
from playwright.sync_api import expect, sync_playwright
from verifier.web.authguard import AuthguardBrowser


class GatewayJourney:
    def __init__(self, context, directory):
        self.context = context
        self.directory = directory
        self.directory.mkdir(parents=True, exist_ok=True)
        self.origin = urlsplit(context.endpoint("gateway"))
        self.responses = []
        self.external_requests = []
        self.blocked_background_requests = []
        self.page_errors = []

    def __enter__(self):
        self.cleanup = ExitStack()
        self.playwright = self.cleanup.enter_context(sync_playwright())
        self.browser = self.playwright.chromium.launch(
            **AuthguardBrowser.launch_options(self.context)
        )
        self.cleanup.callback(self.browser.close)
        self.session = self.browser.new_context(
            viewport={"width": 1440, "height": 1050},
            ignore_https_errors=True,
            color_scheme="light",
        )
        self.cleanup.callback(self.session.close)
        self.session.on("response", self.record)
        self.session.on("request", self.guard_request)
        self.session.on("requestfailed", self.failed_request)
        self.session.on("page", self.observe_page)
        self.page = self.session.new_page()
        self.page.set_default_timeout(min(60, self.context.timeout_seconds) * 1000)
        try:
            AuthguardBrowser.login(self.context, self.page, self.directory)
        except BaseException as error:
            self.__exit__(type(error), error, error.__traceback__)
            raise
        return self

    def observe_page(self, page):
        page.on("pageerror", lambda error: self.page_errors.append(str(error)))

    def guard_request(self, request):
        url = urlsplit(request.url)
        if url.scheme not in {"http", "https"}:
            return
        if (url.scheme, url.netloc) != (self.origin.scheme, self.origin.netloc) and (
            request.is_navigation_request()
            or url.path.startswith(("/api/", "/auth/", "/.well-known/"))
        ):
            self.external_requests.append(request.url)

    def failed_request(self, request):
        url = urlsplit(request.url)
        if url.scheme in {"http", "https"} and url.netloc != self.origin.netloc:
            self.blocked_background_requests.append(
                {"url": request.url, "failure": request.failure}
            )

    def record(self, response):
        url = urlsplit(response.url)
        if url.scheme not in {"http", "https"}:
            return
        if (url.scheme, url.netloc) != (self.origin.scheme, self.origin.netloc):
            self.external_requests.append(response.url)
        if url.path.startswith(("/api/", "/auth/", "/.well-known/")):
            self.responses.append(
                {
                    "method": response.request.method,
                    "url": response.url,
                    "status": response.status,
                    "workspace_mode": response.request.headers.get(
                        "x-sigbot-execution-mode"
                    ),
                }
            )

    def __exit__(self, kind, error, traceback):
        try:
            if error:
                self.page.screenshot(
                    path=str(self.directory / "failure.png"), full_page=True
                )
            self.context.evidence(
                "gateway-requests.json", json.dumps(self.responses, indent=2)
            )
            self.context.evidence(
                "blocked-background-requests.json",
                json.dumps(self.blocked_background_requests, indent=2),
            )
        finally:
            self.cleanup.close()
        if not error:
            assert not self.external_requests, self.external_requests
            assert not self.page_errors, self.page_errors
        return False

    def logout(self):
        self.page.get_by_role("button", name="个人菜单", exact=True).click()
        sign_out = self.page.get_by_test_id("sign-out")
        expect(sign_out).to_be_visible()
        self.session.set_offline(True)
        try:
            sign_out.click()
            expect(self.page.locator(".profile-menu").get_by_role("alert")).to_be_visible()
            expect(sign_out).to_be_enabled()
            assert any(c["name"] == "authguard_token" for c in self.session.cookies())
            self.page.screenshot(path=str(self.directory / "profile-sign-out-retry.png"), full_page=True)
        finally:
            self.session.set_offline(False)
        latency = self.session.new_cdp_session(self.page)
        latency.send("Network.enable")
        latency.send("Network.emulateNetworkConditions", {"offline": False, "latency": 750, "downloadThroughput": -1, "uploadThroughput": -1})
        try:
            with self.page.expect_response(
                lambda r: r.request.method == "POST" and urlsplit(r.url).path == "/auth/logout"
            ) as logged_out:
                sign_out.click()
                expect(sign_out).to_be_disabled()
                self.page.screenshot(path=str(self.directory / "profile-sign-out-pending.png"), full_page=True)
        finally:
            latency.send("Network.emulateNetworkConditions", {"offline": False, "latency": 0, "downloadThroughput": -1, "uploadThroughput": -1})
            latency.detach()
        assert logged_out.value.ok
        expect(self.page.get_by_test_id("login-password-submit")).to_be_visible()
        assert not [c for c in self.session.cookies() if c["name"] == "authguard_token"]
        denied = self.request(
            "GET", "/api/v1/overview?env=" + self.context.config["scope"]["env"]
        )
        assert denied["status"] in {
            401,
            403,
        }, "Sigbot business API remained accessible after logout"
        self.page.screenshot(
            path=str(self.directory / "signed-out.png"), full_page=True
        )

    def request(self, method, path, body=None, mode="paper"):
        assert path.startswith(
            "/api/"
        ), "security checks must stay on the business Gateway route"
        return self.page.evaluate(
            """async ({method,path,body,mode}) => {
            const response = await fetch(path, {method, credentials:'same-origin',
              headers:{'Content-Type':'application/json','X-Sigbot-Execution-Mode':mode},
              ...(body === null ? {} : {body:JSON.stringify(body)})});
            const text = await response.text();
            let decoded=null;
            if (text) { try { decoded=JSON.parse(text); } catch { decoded=text; } }
            return {status:response.status,body:decoded};
        }""",
            {"method": method, "path": path, "body": body, "mode": mode},
        )

    def evidence(self):
        business = [
            r
            for r in self.responses
            if urlsplit(r["url"]).path.startswith("/api/") and 200 <= r["status"] < 300
        ]
        assert business, "no successful Sigbot API requests through Gateway"
        return {
            "gateway_origin": self.context.endpoint("gateway"),
            "business_api_paths": sorted({urlsplit(r["url"]).path for r in business}),
            "same_origin_only": not self.external_requests,
            "page_errors": self.page_errors,
            "api_interception": False,
            "fresh_browser_session": True,
            "browser_tabs": len(self.session.pages),
            "iam_embedded_in_sigbot": True,
            "browser_dns": "case-domain-only",
            "blocked_optional_background_requests": self.blocked_background_requests,
        }
