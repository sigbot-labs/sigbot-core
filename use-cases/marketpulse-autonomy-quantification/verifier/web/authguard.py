"""Real Hosted Login and IAM Console journeys over the case-owned HTTPS Gateway."""

import os
import json
import time
import pyotp
from urllib.parse import urlencode, urlsplit

from playwright.sync_api import expect

from util.files import E2EFileHelper
from verifier.infra.authguard_identity import AuthguardIdentity


class AuthguardBrowser:
    @staticmethod
    def launch_options(context):
        domain = context.config["deployment"]["authguard"]["domain"]
        return {
            "headless": True,
            "executable_path": os.environ.get(
                "PLAYWRIGHT_CHROMIUM_EXECUTABLE",
                os.environ.get("MARKETPULSE_CHROMIUM_PATH"),
            ),
            "args": [
                f"--host-resolver-rules=MAP {domain} 127.0.0.1, MAP * ~NOTFOUND",
                "--no-proxy-server",
            ],
        }

    @staticmethod
    def login(context, page, directory):
        credentials = AuthguardIdentity.prepare(context)
        origin = context.endpoint("gateway")
        page.goto(
            origin + "/?" + urlencode({"env": context.config["scope"]["env"]}),
            wait_until="domcontentloaded",
        )
        expect(page.get_by_role("link", name="Sigbot 首页", exact=True)).to_be_visible()
        page.screenshot(path=str(directory / "sigbot-before-login.png"), full_page=True)
        page.get_by_role("button", name="个人菜单", exact=True).click()
        page.get_by_role("menuitem", name="登录工作台", exact=True).click()
        assert urlsplit(page.url).path == "/auth/login"
        expect(page.get_by_test_id("login-password-submit")).to_be_enabled(
            timeout=min(context.timeout_seconds, 60) * 1_000
        )
        page.wait_for_function(
            "document.querySelector('.authguard-root[data-application-theme=\\\"sigbot\\\"]') !== null"
        )
        page.wait_for_function(
            "['#2563eb','#50cde7'].includes(getComputedStyle(document.querySelector('.authguard-root')).getPropertyValue('--authguard-accent').trim().toLowerCase())"
        )
        page.screenshot(path=str(directory / "authguard-login.png"), full_page=True)
        AuthguardBrowser.submit_password(context, page, credentials)
        page.wait_for_function("location.pathname === '/'")
        expect(page.get_by_label("当前部署环境", exact=True)).to_have_value(
            context.config["scope"]["env"]
        )
        page.screenshot(path=str(directory / "sigbot-after-login.png"), full_page=True)
        cookies = [
            cookie
            for cookie in page.context.cookies()
            if cookie["name"] == "authguard_token"
        ]
        assert len(cookies) == 1 and cookies[0]["secure"] and cookies[0]["httpOnly"]
        return credentials

    @staticmethod
    def submit_password(context, page, credentials):
        page.get_by_test_id("login-id").fill(credentials["login"])
        page.get_by_test_id("login-password").fill(credentials["password"])
        counter = max(int(time.time()) // 30, credentials["last_totp_counter"] + 1)
        while counter > int(time.time()) // 30:
            time.sleep(0.2)
        page.get_by_test_id("login-totp").fill(
            pyotp.TOTP(credentials["totp_secret"]).at(counter * 30)
        )
        with page.expect_response(
            lambda r: r.request.method == "POST"
            and r.url.split("?", 1)[0].endswith("/auth/password/verify"),
            timeout=min(context.timeout_seconds, 60) * 1_000,
        ) as signed_in:
            page.get_by_test_id("login-password-submit").click()
        if not signed_in.value.ok:
            context.evidence("authguard-login-error.json", signed_in.value.text())
        assert (
            signed_in.value.ok
        ), f"real AuthN login failed: HTTP {signed_in.value.status}"
        credentials["last_totp_counter"] = counter
        E2EFileHelper.write(
            AuthguardIdentity.path(context), json.dumps(credentials).encode()
        )

    @staticmethod
    def access_management(context, page, directory):
        import json
        import time
        from verifier.infra.authguard import AuthguardDeployment

        previous = page.url
        header = page.locator(".topbar").element_handle()
        host_style = page.locator(".topbar").evaluate(
            "e => [getComputedStyle(e).backgroundColor, getComputedStyle(e).fontFamily]"
        )
        started = time.perf_counter()
        page.locator(".sidebar").get_by_role("link", name="访问管理", exact=True).click()
        expect(page.get_by_test_id("authguard-management")).to_be_visible()
        cold_ms = round((time.perf_counter() - started) * 1000, 1)
        expect(page.locator("iframe")).to_have_count(0)
        expect(page.locator("aside:visible")).to_have_count(1)
        expect(page.locator(".topbar")).to_have_count(1)
        assert header.evaluate("e => e.isConnected")
        assert page.get_by_test_id("authguard-management").evaluate(
            "e => e.getRootNode() instanceof ShadowRoot"
        ), "remote CSS is not isolated in Shadow DOM"
        assert (
            page.locator(".topbar").evaluate(
                "e => [getComputedStyle(e).backgroundColor, getComputedStyle(e).fontFamily]"
            )
            == host_style
        )
        page.get_by_test_id("authguard-return").click()
        expect(page).to_have_url(previous)
        page.get_by_role("button", name="个人菜单", exact=True).click()
        page.get_by_test_id("authguard-menu-access-management").click()
        expect(page.get_by_test_id("authguard-management")).to_be_visible()
        page.get_by_test_id("authguard-nav-principals").click()
        page.get_by_role("button", name="个人菜单", exact=True).click()
        menu = page.get_by_role("menu", name="账户菜单", exact=True)
        assert menu.bounding_box()["width"] <= 242
        expect(page.get_by_test_id("locale-zh_CN")).to_have_accessible_name("简体中文")
        expect(page.get_by_test_id("locale-en_US")).to_have_text("EN")
        page.get_by_test_id("management-credentials-menu").click()
        page.get_by_test_id("api-token").fill(os.environ[AuthguardDeployment.api_token])
        with page.expect_response(
            lambda r: urlsplit(r.url).path == "/auth/management/api/v1/principals"
            and r.status == 200
        ):
            page.get_by_test_id("api-token-submit").click()
        expect(page.get_by_test_id("principal-list")).to_be_visible()
        page.screenshot(path=str(directory / "iam-principals.png"), full_page=True)
        with page.expect_response(
            lambda r: urlsplit(r.url).path == "/auth/management/api/v1/actions"
            and r.status == 200
        ) as actions:
            page.get_by_test_id("authguard-nav-policy").click()
        action_count = len(actions.value.json()["items"])
        expect(page.locator(".authguard-resource-list > article")).to_have_count(
            action_count
        )
        page.screenshot(path=str(directory / "iam-policy.png"), full_page=True)
        with page.expect_response(
            lambda r: urlsplit(r.url).path == "/auth/management/api/v1/roles"
            and r.status == 200
        ) as roles:
            page.get_by_test_id("policy-tab-roles").click()
        collection = roles.value.json()
        expect(page.locator(".authguard-resource-list > article")).to_have_count(
            len(collection["items"])
        )
        for role in collection["items"]:
            expect(
                page.locator(".authguard-resource-list strong", has_text=role["id"])
            ).to_be_visible()
        expect(
            page.locator(".authguard-resource-list strong", has_text="undefined")
        ).to_have_count(0)
        page.screenshot(path=str(directory / "iam-roles.png"), full_page=True)
        page.get_by_role("button", name="个人菜单", exact=True).click()
        page.get_by_test_id("locale-en_US").click()
        page.get_by_test_id("theme-dark").click()
        expect(page.locator(".access-workspace .authguard-root")).to_have_attribute(
            "data-authguard-theme", "dark"
        )
        expect(page.get_by_role("heading", name="Policy", exact=True)).to_be_visible()
        expect(page.locator(".profile-summary")).to_contain_text("Signed in")
        expect(page.get_by_test_id("locale-zh_CN")).to_have_accessible_name("简体中文")
        expect(page.get_by_test_id("locale-en_US")).to_have_text("EN")
        expect(page.get_by_test_id("theme-dark")).to_have_css("font-size", "0px")
        page.screenshot(
            path=str(directory / "iam-unified-personal-menu-dark-en.png"),
            full_page=True,
        )
        page.get_by_test_id("locale-zh_CN").click()
        page.get_by_test_id("theme-light").click()
        page.keyboard.press("Escape")
        assert page.evaluate(
            "secret => !JSON.stringify([localStorage,sessionStorage]).includes(secret) && !document.body.innerText.includes(secret)",
            os.environ[AuthguardDeployment.api_token],
        ), "management credential must remain memory-only"
        warm = []
        panels = {
            "overview": "authentication-amr",
            "principals": "principal-list",
            "policy": "policy-tab-actions",
            "accountSecurity": "security-totp",
        }
        for module, marker in panels.items():
            page.get_by_test_id("authguard-nav-" + module).click()
            expect(page.get_by_test_id(marker)).to_be_visible()
            if module == "policy":
                expect(page.locator(".authguard-resource-list > article")).to_have_count(
                    action_count
                )
            page.screenshot(
                path=str(directory / ("federation-" + module + ".png")), full_page=True
            )
            page.get_by_test_id("authguard-return").click()
            expect(page).to_have_url(previous)
            started = time.perf_counter()
            page.locator(".sidebar").get_by_role(
                "link", name="访问管理", exact=True
            ).click()
            expect(page.get_by_test_id("authguard-management")).to_be_visible()
            warm.append(round((time.perf_counter() - started) * 1000, 1))
        page.go_back()
        expect(page).to_have_url(previous)
        page.go_forward()
        expect(page.get_by_test_id("authguard-management")).to_be_visible()
        page.set_viewport_size({"width": 800, "height": 1000})
        page.get_by_role("button", name="个人菜单", exact=True).click()
        expect(page.get_by_test_id("locale-en_US")).to_be_visible()
        assert page.get_by_role("menu").bounding_box()["width"] <= 242
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.screenshot(
            path=str(directory / "federation-narrow-profile.png"), full_page=True
        )
        page.keyboard.press("Escape")
        page.set_viewport_size({"width": 1440, "height": 1050})
        page.reload(wait_until="domcontentloaded")
        expect(page.get_by_test_id("authguard-management")).to_be_visible()
        page.get_by_test_id("authguard-return").click()
        expect(page.get_by_role("heading", name="Overview", exact=True)).to_be_visible()
        profile_return = page.url
        page.get_by_role("button", name="个人菜单", exact=True).click()
        with page.expect_response(
            lambda response: urlsplit(response.url).path
            == "/auth/management/api/v1/policy/me"
            and response.status == 200
        ):
            page.get_by_test_id("authguard-menu-profile").click()
        profile = page.get_by_test_id("profile-page")
        expect(profile).to_be_visible()
        expect(profile).to_have_attribute("data-embedded", "true")
        expect(profile.get_by_test_id("policy-reason")).to_be_visible()
        page.screenshot(
            path=str(directory / "iam-employee-profile.png"), full_page=True
        )
        page.get_by_test_id("authguard-return").click()
        expect(page).to_have_url(profile_return)

        # Expired canonical cookies must reach real AuthN and recover through Hosted Login.
        page.context.clear_cookies()
        page.goto(
            context.endpoint("gateway")
            + "/?env="
            + context.config["scope"]["env"]
            + "#access-management",
            wait_until="domcontentloaded",
        )
        expect(page.get_by_role("heading", name="登录会话需要更新", exact=True)).to_be_visible()
        page.get_by_role("link", name="登录工作台", exact=True).click()
        AuthguardBrowser.submit_password(
            context, page, AuthguardIdentity.prepare(context)
        )
        page.wait_for_function(
            "location.pathname === '/' && location.hash === '#access-management'"
        )
        expect(page.get_by_test_id("authguard-management")).to_be_visible()
        page.get_by_test_id("authguard-return").click()
        # Inject a real service outage; no browser/API response stubs.
        from verifier.web.deployment import WebDeployment

        cache_control = page.context.new_cdp_session(page)
        cache_control.send("Network.enable")
        cache_control.send("Network.setCacheDisabled", {"cacheDisabled": True})
        with WebDeployment.authguard_web_outage(context):
            page.goto(
                context.endpoint("gateway")
                + "/?env="
                + context.config["scope"]["env"]
                + "#overview",
                wait_until="domcontentloaded",
            )
            # A hash-only goto reuses the document's already evaluated remote.
            page.reload(wait_until="domcontentloaded")
            page.locator(".sidebar").get_by_role(
                "link", name="访问管理", exact=True
            ).click()
            expect(
                page.get_by_role("alert").get_by_role(
                    "heading", name="访问管理暂时无法加载", exact=True
                )
            ).to_be_visible()
            page.screenshot(
                path=str(directory / "federation-service-outage.png"), full_page=True
            )
            page.get_by_role("button", name="返回工作台", exact=True).click()
            expect(
                page.get_by_role("heading", name="Overview", exact=True)
            ).to_be_visible()
        page.reload(wait_until="domcontentloaded")
        page.locator(".sidebar").get_by_role("link", name="访问管理", exact=True).click()
        expect(page.get_by_test_id("authguard-management")).to_be_visible()
        page.get_by_test_id("authguard-return").click()
        cache_control.detach()
        context.evidence(
            "federation.json",
            json.dumps(
                {
                    "entry": "/auth/assets/authguard-remoteEntry.js",
                    "management_api_prefix": "/auth/management/api/",
                    "shadow_dom": True,
                    "iframe": False,
                    "header_preserved": True,
                    "sidebar_count": 1,
                    "cold_switch_ms": cold_ms,
                    "warm_switch_ms": warm,
                    "compact_profile_width_px": 240,
                    "profile_modules": [
                        "ProfileMenuItem",
                        "LanguageMenuItem",
                        "ThemeMenuItem",
                        "AccessManagementMenuItem",
                        "ApiTokenMenuItem",
                        "SignOutMenuItem",
                    ],
                    "pages": ["overview", "principals", "policy", "accountSecurity"],
                    "employee_profile_with_user_session": True,
                    "browser_history": True,
                    "deep_link_reload": True,
                    "session_expiry_recovered": True,
                    "real_web_outage_recovered_after_reload": True,
                },
                indent=2,
            ),
        )
