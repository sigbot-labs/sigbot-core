"""Check business metric values after the real workflow has committed facts."""

import json
import math
import time

import httpx
from verifier.context import BaseVerifier, VerificationContext


class E2ES70MetricsVerifier(BaseVerifier):
    @staticmethod
    def deploy(context: VerificationContext):
        """The runner deploys the Prometheus component before the scenarios."""

    @staticmethod
    def init(context: VerificationContext):
        context.state["pipeline"] = BaseVerifier.require(context, "pipeline")

    @staticmethod
    def verify(context: VerificationContext):
        settings = context.config["observability"]
        pipeline = context.state["pipeline"]
        committed = pipeline.get("metric_expectations", pipeline["committed"])
        checked = []
        deadline = time.monotonic() + context.timeout_seconds
        with httpx.Client(timeout=10, trust_env=False) as client:
            for rule in settings["metrics"]:
                while True:
                    response = client.get(
                        settings["prometheus_url"] + "/api/v1/query",
                        params={
                            "query": rule["query"].replace("$run_id", context.run_id),
                            **(
                                {"time": pipeline["snapshot_time"]}
                                if "snapshot_time" in pipeline
                                else {}
                            ),
                        },
                    )
                    response.raise_for_status()
                    document = response.json()
                    assert document["status"] == "success", document
                    series = document["data"]["result"]
                    value = (
                        float(series[0]["value"][1])
                        if len(series) == 1
                        else float("nan")
                    )
                    expected = (
                        committed[rule["expected_from"]]
                        if "expected_from" in rule
                        else rule["expected"]
                    )
                    valid = math.isfinite(value) and math.isclose(
                        value,
                        float(expected),
                        rel_tol=rule.get("relative_tolerance", 0),
                        abs_tol=rule.get("absolute_tolerance", 0),
                    )
                    if valid:
                        checked.append(
                            {
                                "query": rule["query"],
                                "value": value,
                                "expected": expected,
                            }
                        )
                        break
                    if time.monotonic() >= deadline:
                        raise AssertionError(
                            f"business metric missing or incorrect: {rule['query']}, value={value}, expected={expected}"
                        )
                    time.sleep(settings["scrape_interval_seconds"])
        context.evidence("metrics.json", json.dumps(checked, indent=2))
        return {"run_id": context.run_id, "metrics": checked}
