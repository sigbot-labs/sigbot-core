"""Sigbot business operations against real backend responses on the shared Gateway."""

import json
import re
from urllib.parse import parse_qs, quote, urlsplit
from playwright.sync_api import Error, expect


class SigbotBrowser:
    def __init__(self, context, journey):
        self.context = context
        self.journey = journey
        self.page = journey.page
        self.directory = journey.directory
        self.env = context.config["scope"]["env"]

    def response(self, path, action, *, method="GET", query=None):
        def matches(request):
            url = urlsplit(request.url)
            return (
                request.method == method
                and url.path == path
                and all(
                    parse_qs(url.query).get(key) == [value]
                    for key, value in (query or {}).items()
                )
            )

        with self.page.expect_request(matches) as pending:
            action()
        response = pending.value.response()
        assert response is not None, f"Sigbot {method} {path} did not return a response"
        if not response.ok:
            evidence = {"path": path, "status": response.status}
            try:
                evidence["body"] = response.text()
            except Error as error:
                evidence["body_error"] = str(error)
            self.context.evidence(
                "business-error.json",
                json.dumps(evidence),
            )
        assert response.ok, f"Sigbot {method} {path} failed: HTTP {response.status}"
        assert (
            urlsplit(response.url).netloc
            == urlsplit(self.context.endpoint("gateway")).netloc
        )
        return response.json()

    def screenshot(self, name):
        self.page.screenshot(path=str(self.directory / (name + ".png")), full_page=True)

    def navigate(self, label, path):
        result = self.response(
            path,
            lambda: self.page.get_by_role("link", name=label, exact=True).click(),
            query={"env": self.env},
        )
        expect(self.page.get_by_role("heading", name=label, exact=True)).to_be_visible()
        return result

    def overview(self):
        result = self.response(
            "/api/v1/overview",
            lambda: self.page.reload(wait_until="domcontentloaded"),
            query={"env": self.env},
        )
        assert result["workflows_total"] >= 1
        pipeline = self.context.report_root / "pipeline/round-1.json"
        if pipeline.exists():
            expected = json.loads(pipeline.read_text())["evidence"]["committed"][
                "filled_orders"
            ]
            assert (
                result["executions_count"] >= expected
            ), "Sigbot UI did not expose the real pipeline executions"
            assert any(
                row["run_id"] == self.context.run_id for row in result["recent_runs"]
            )
        expect(
            self.page.get_by_test_id("overview-executions").locator("strong")
        ).to_contain_text(str(result["executions_count"]))
        self.screenshot("sigbot-overview")
        return {
            "workflows": result["workflows_total"],
            "executions": result["executions_count"],
            "recent_runs": len(result["recent_runs"]),
        }

    def preferences(self):
        page = self.page
        assert not page.evaluate("() => performance.getEntriesByType('resource').some(e => e.name.includes('/auth/assets/authguard-remoteEntry.js'))"), "remote loaded before first menu/page activation"
        initial_style = page.locator(".topbar").evaluate("e => [getComputedStyle(e).backgroundColor,getComputedStyle(e).fontFamily]")
        first_menu_response = len(self.journey.responses)
        page.locator(".profile-button").click()
        for item in ("authguard-menu-language", "authguard-menu-theme", "authguard-menu-access-management", "sign-out"):
            expect(page.get_by_test_id(item)).to_be_visible()
            assert page.get_by_test_id(item).evaluate("e => e.getRootNode() instanceof ShadowRoot")
        assert any(
            urlsplit(response["url"]).path == "/auth/assets/authguard-remoteEntry.js"
            and response["status"] in {200, 304}
            for response in self.journey.responses[first_menu_response:]
        ), "profile activation did not load the real remote"
        assert page.locator(".topbar").evaluate("e => [getComputedStyle(e).backgroundColor,getComputedStyle(e).fontFamily]") == initial_style
        page.get_by_test_id("theme-light").click()
        expect(page.locator("html")).to_have_attribute("data-theme", "light")
        before = page.locator(".topbar").evaluate(
            "e => getComputedStyle(e).backgroundColor"
        )
        menu = page.get_by_role("menu")
        expect(menu.get_by_role("group").first).to_have_attribute(
            "data-testid", "profile-trading-mode"
        )
        self.screenshot("sigbot-personal-settings-paper")
        page.get_by_test_id("set-live-mode").click()
        expect(page.get_by_role("alertdialog")).to_be_visible()
        expect(page.get_by_test_id("workspace-trading-mode")).to_contain_text("Paper")
        page.get_by_role("alertdialog").get_by_role(
            "button", name="取消", exact=True
        ).click()
        expect(page.get_by_test_id("workspace-trading-mode")).to_contain_text("Paper")
        page.get_by_test_id("set-live-mode").click()
        self.screenshot("sigbot-live-confirmation")
        with page.expect_response(
            lambda r: urlsplit(r.url).path == "/api/v1/overview"
            and r.request.headers.get("x-sigbot-execution-mode") == "live"
        ) as live:
            page.get_by_test_id("confirm-live-mode").click()
        assert live.value.ok and live.value.json()["executions_count"] == 0
        after = page.locator(".topbar").evaluate(
            "e => getComputedStyle(e).backgroundColor"
        )
        assert before != after, "Live header must remain visibly distinct"
        self.screenshot("sigbot-live-light-zh")
        page.get_by_test_id("locale-en_US").click()
        expect(page.get_by_role("link", name="Markets", exact=True)).to_be_visible()
        page.get_by_test_id("theme-dark").click()
        expect(page.locator("html")).to_have_attribute("data-theme", "dark")
        self.screenshot("sigbot-live-dark-en")
        page.reload(wait_until="domcontentloaded")
        expect(page.get_by_test_id("workspace-trading-mode")).to_contain_text("Live")
        expect(page.locator("html")).to_have_attribute("data-theme", "dark")
        expect(
            page.get_by_label("Current deployment environment", exact=True)
        ).to_have_value(self.env)
        page.locator(".profile-button").click()
        with page.expect_response(
            lambda r: urlsplit(r.url).path == "/api/v1/overview"
            and r.request.headers.get("x-sigbot-execution-mode") == "paper"
        ) as paper:
            page.get_by_test_id("set-paper-mode").click()
        assert paper.value.ok
        page.get_by_test_id("theme-light").click()
        page.get_by_test_id("locale-zh_CN").click()
        page.keyboard.press("Escape")
        expect(page.get_by_test_id("workspace-trading-mode")).to_contain_text("Paper")
        expect(page.locator("html")).to_have_attribute("data-theme", "light")
        self.screenshot("sigbot-paper-light-zh")
        return {
            "first_menu": "Paper/Live",
            "profile_modules_from_real_remote": True,
            "lazy_until_profile_activation": True,
            "confirmation_required": True,
            "header_colors": {"paper": before, "live": after},
            "languages": ["zh", "en"],
            "themes": ["light", "dark"],
            "persisted_across_reload": True,
            "live_execution_count": 0,
        }

    def market(self):
        self.navigate("市场行情", "/api/v1/market")
        trades = self.response(
            "/api/v1/market",
            lambda: self.page.get_by_role("button", name="Binance", exact=True).click(),
            query={"source": "binance", "category": "market"},
        )
        assert trades["data"], "the Sigbot page has no persisted Binance facts"
        assert all(
            row["source"] == "binance" and row["category"] == "market"
            for row in trades["data"]
        )
        assert any(row["value"] and float(row["value"]) > 0 for row in trades["data"])
        expect(self.page.locator(".market-record").first).to_contain_text("BTCUSDT")
        self.screenshot("sigbot-market-prices")
        self.response(
            "/api/v1/market",
            lambda: self.page.get_by_role(
                "button", name="新闻与政策", exact=True
            ).click(),
            query={"category": "news"},
        )
        news = self.response(
            "/api/v1/market",
            lambda: self.page.get_by_role("button", name="X", exact=True).click(),
            query={"source": "twitter", "category": "news"},
        )
        assert news["data"], "the Sigbot page has no persisted news from the pipeline"
        expect(self.page.locator(".market-record").first).to_be_visible()
        self.screenshot("sigbot-market-news")
        return {"price_records": len(trades["data"]), "news_records": len(news["data"])}

    def connection(self, kind):
        label, collection, provider, mode = (
            ("数据源", "datasources", "X", "MCP")
            if kind == "datafeed"
            else ("交易所", "exchanges", "Binance", "paper")
        )
        self.navigate(label, "/api/v1/" + collection)
        name = f"UI {collection} {self.context.run_id}-{self.context.scenario}"
        self.page.get_by_role("button", name="连接" + label, exact=True).click()
        dialog = self.page.get_by_role("dialog")
        dialog.get_by_label("连接名称", exact=True).fill(name)
        dialog.get_by_label("平台", exact=True).select_option(provider)
        if kind == "datafeed":
            dialog.get_by_label("接入模式", exact=True).select_option(mode)
        else:
            expect(dialog.get_by_label("接入模式", exact=True)).to_have_value("paper")
        expect(dialog.get_by_label("部署环境", exact=True)).to_have_value(
            self.env.upper()
        )
        endpoint = self.context.config["deployment"]["internal"]["endpoints"][
            "twitter" if kind == "datafeed" else "market"
        ]
        dialog.get_by_label("服务地址", exact=True).fill(endpoint)
        dialog.get_by_label("凭据 Secret 引用", exact=True).fill(
            "secret://" + self.context.config["deployment"]["secret"]["name"] + "/token"
        )
        saved = self.response(
            "/api/v1/" + collection,
            lambda: dialog.get_by_role("button", name="保存连接", exact=True).click(),
            method="POST",
        )
        assert saved["id"]
        expect(self.page.get_by_role("row").filter(has_text=name)).to_be_visible()
        loaded = self.response(
            "/api/v1/" + collection,
            lambda: self.page.reload(wait_until="domcontentloaded"),
        )
        row = next(row for row in loaded["data"] if row["id"] == saved["id"])
        assert (
            row["env"] == self.env
            and row["transport"] == mode
            and row["configuration"]["endpoint"] == endpoint
        )
        self.screenshot("sigbot-" + collection)
        return {
            "id": saved["id"],
            "transport": row["transport"],
            "persisted_after_reload": True,
        }

    def workflow_events(self):
        listing = self.navigate("Workflow", "/api/v1/workflows")
        workflow = next(
            row
            for row in listing["data"]
            if row["id"] == self.context.config["workflow_id"]
        )
        path = "/api/v1/workflows/" + workflow["id"] + "/events"
        events = self.response(
            path,
            lambda: self.page.get_by_role("button")
            .filter(
                has=self.page.get_by_role("heading", name=workflow["name"], exact=True)
            )
            .click(),
        )
        assert events[
            "data"
        ], "existing Sigbot Workflow has no persisted business events"
        if (self.context.report_root / "pipeline/round-1.json").exists():
            assert any(row["run_id"] == self.context.run_id for row in events["data"])
        row = next(
            row for row in events["data"] if row.get("trace_id") and row.get("span_id")
        )
        for key, length in (("trace_id", 32), ("span_id", 16)):
            assert re.fullmatch("[0-9a-f]{" + str(length) + "}", row[key])
        self.page.locator(".table-wrap tbody tr").nth(events["data"].index(row)).click()
        expect(self.page.get_by_test_id("workflow-trace-id")).to_have_text(
            row["trace_id"]
        )
        self.screenshot("sigbot-workflow-events")
        self.page.get_by_role("button", name="所有 Workflow", exact=True).click()
        return {
            "workflow_id": workflow["id"],
            "events": len(events["data"]),
            "persisted_trace": True,
        }

    def notifications(self):
        notifications = self.response(
            "/api/v1/notifications",
            lambda: self.page.get_by_role("button", name="通知", exact=True).click(),
        )
        assert notifications[
            "data"
        ], "the Sigbot notification center has no real in-app deliveries"
        target = next(row for row in notifications["data"] if not row["read"])
        key = "notification-" + "-".join(
            str(target[field]) for field in ("run_id", "producer_node_id", "seq")
        )
        article = self.page.get_by_test_id(
            key + "-" + quote(target["recipient"], safe="~!*'().-")
        )
        self.response(
            "/api/v1/notifications/read",
            lambda: article.get_by_role("button", name="标为已读", exact=True).click(),
            method="POST",
        )
        self.page.keyboard.press("Escape")
        updated = self.response(
            "/api/v1/notifications",
            lambda: self.page.get_by_role("button", name="通知", exact=True).click(),
        )
        assert any(
            row["run_id"] == target["run_id"]
            and row["seq"] == target["seq"]
            and row["producer_node_id"] == target["producer_node_id"]
            and row["read"]
            for row in updated["data"]
        )
        self.screenshot("sigbot-notifications-read")
        self.page.keyboard.press("Escape")
        return {
            "deliveries": len(notifications["data"]),
            "read_receipt_persisted": True,
        }

    def workers(self):
        self.page.locator(".profile-button").click()
        result = self.response(
            "/api/v1/clusters",
            lambda: self.page.get_by_role(
                "menuitem", name="租户运行资源", exact=True
            ).click(),
        )
        expect(
            self.page.get_by_role("heading", name="租户运行资源", exact=True)
        ).to_be_visible()
        self.screenshot("sigbot-workers")
        return {"registered": len(result["data"]), "authenticated_query": True}
