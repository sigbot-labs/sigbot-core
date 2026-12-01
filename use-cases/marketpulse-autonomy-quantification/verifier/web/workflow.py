"""Workflow UI persistence and mode-safe control in the unified browser journey."""

import json
import re
from playwright.sync_api import expect
from verifier.workflow_configuration.runtime_configuration import RuntimeConfiguration


class WorkflowBrowser:
    def __init__(self, context, journey, business):
        self.context = context
        self.journey = journey
        self.business = business

    def verify(self):
        context = self.context
        journey = self.journey
        business = self.business
        page = journey.page
        page.get_by_role("button", name="新建 Workflow", exact=True).click()
        name = f"Marketpulse {context.run_id}-{context.round_number}"
        page.get_by_label("Workflow 名称", exact=True).fill(name)
        expect(page.get_by_label("交易模式", exact=True)).to_have_value("paper")
        for label in ("Datafeed", "Evaluator", "Strategy", "Order", "Wallet"):
            page.get_by_role("button", name="添加 " + label, exact=True).click()
        page.wait_for_function("""() => {
            const canvas=document.querySelector('.react-flow').getBoundingClientRect();
            return [...document.querySelectorAll('.react-flow__node')].every(node => {
                const box=node.getBoundingClientRect();
                return box.left>=canvas.left && box.right<=canvas.right &&
                       box.top>=canvas.top && box.bottom<=canvas.bottom;
            });
        }""")
        runtime = RuntimeConfiguration(context)
        arguments = [
            runtime.datafeed("twitter", 1),
            runtime.evaluator(),
            runtime.strategy(),
            runtime.order(),
            runtime.wallet(),
        ]
        for index, (module, argument) in enumerate(
            zip(("datafeed", "evaluator", "strategy", "order", "wallet"), arguments),
            1,
        ):
            page.locator(f'.react-flow__node[data-id="{index}"] .stage-node').click()
            page.get_by_label("节点 JSON 配置", exact=True).fill(
                json.dumps({"module": module, "argument_json": argument})
            )
            business.screenshot(f"sigbot-node-{index}-configuration")
            page.get_by_role("button", name="应用节点配置", exact=True).click()
        for source, target in ((1, 2), (1, 3), (2, 3), (3, 4), (4, 5)):
            page.get_by_label("起点节点", exact=True).select_option(str(source))
            page.get_by_label("终点节点", exact=True).select_option(str(target))
            page.get_by_role("button", name="添加连线", exact=True).click()
        saved = business.response(
            "/api/v1/workflows",
            lambda: page.get_by_role(
                "button", name="保存 Workflow", exact=True
            ).click(),
            method="POST",
        )
        workflow_id = saved["id"]
        business.screenshot("sigbot-saved-workflow")
        listing = business.response(
            "/api/v1/workflows",
            lambda: page.get_by_role(
                "button", name="所有 Workflow", exact=True
            ).click(),
        )
        persisted = next(row for row in listing["data"] if row["id"] == workflow_id)
        assert (
            persisted["env"] == context.config["scope"]["env"]
            and persisted["properties"]["mode"] == "paper"
        )
        assert (
            len(persisted["dag_config"]["nodes"]) == 5
            and len(persisted["dag_config"]["connections"]) == 5
        )
        path = "/api/v1/workflows/" + workflow_id
        business.response(
            path + "/events",
            lambda: page.get_by_role("button")
            .filter(has=page.get_by_role("heading", name=name, exact=True))
            .click(),
        )
        denied = journey.request(
            "POST",
            path + "/start?env=" + context.config["scope"]["env"],
            mode="live",
        )
        assert (
            denied["status"] == 409
        ), "server accepted a Paper workflow from the Live workspace"
        after_denied = journey.request(
            "GET", "/api/v1/overview?env=" + context.config["scope"]["env"]
        )
        assert after_denied["status"] == 200
        assert not any(
            row["workflow_id"] == workflow_id
            for row in after_denied["body"]["recent_runs"]
        ), "mode mismatch created a queued run"
        started = business.response(
            path + "/start",
            lambda: page.get_by_role(
                "button", name="运行 Workflow", exact=True
            ).click(),
            method="POST",
        )
        run_id = started["run_id"]
        expect(page.get_by_test_id("workflow-run-id")).to_have_text(run_id)
        # An active Workflow cannot be reconfigured into a different mode.
        changed = journey.request(
            "PUT",
            path + "?env=" + context.config["scope"]["env"],
            body={"properties": {"mode": "live"}},
        )
        assert changed["status"] in {400, 409}
        live_retry = journey.request(
            "POST",
            path + "/start?env=" + context.config["scope"]["env"],
            mode="live",
        )
        assert (
            live_retry["status"] == 409
        ), "an active Paper Run was accepted from the Live workspace"
        paper_retry = journey.request(
            "POST", path + "/start?env=" + context.config["scope"]["env"]
        )
        assert paper_retry["status"] == 202 and paper_retry["body"]["run_id"] == run_id
        for field, length in (
            ("trace-id", 32),
            ("span-id", 16),
            ("parent-span-id", 16),
        ):
            value = page.get_by_test_id("workflow-" + field).inner_text()
            if value != "—":
                assert re.fullmatch("[0-9a-f]{" + str(length) + "}", value)
        business.screenshot("sigbot-accepted-workflow-run")
        business.response(
            path + "/stop",
            lambda: page.get_by_role(
                "button", name="停止 Workflow", exact=True
            ).click(),
            method="POST",
        )
        business.screenshot("sigbot-stop-requested")
        return {
            "workflow_id": workflow_id,
            "run_id": run_id,
            "workflow_persisted_and_start_requested": True,
            "workflow_stop_requested": True,
            "wrong_mode_rejected_before_enqueue": True,
            "active_run_mode_immutable": True,
            "execution_scope": "UI configuration and control; execution is verified by the primary pipeline and persisted events",
        }
