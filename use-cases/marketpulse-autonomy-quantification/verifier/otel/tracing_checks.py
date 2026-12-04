"""Look up this workflow's W3C trace IDs in Jaeger and check producer spans."""

import json
import time
from pathlib import Path

import httpx
from verifier.context import BaseVerifier, VerificationContext


class E2ES71TracingVerifier(BaseVerifier):
    @staticmethod
    def deploy(context: VerificationContext):
        """The runner deploys Jaeger's OTLP collector before the scenarios."""

    @staticmethod
    def init(context: VerificationContext):
        context.state["pipeline"] = BaseVerifier.require(context, "pipeline")
        manifest = context.report_root / "runtime/processes.json"
        records = json.loads(manifest.read_text())
        assert records and all(
            record.get("otel_sampler") == "always_on" for record in records
        ), "all E2E workloads must use 100% sampling"

    @staticmethod
    def verify(context: VerificationContext):
        pipeline = context.state["pipeline"]
        messages = [
            json.loads(line)
            for line in (context.report_root / Path(pipeline["mqtt_evidence"]))
            .read_text()
            .splitlines()
            if line.strip()
        ]
        producers = {}
        for message in messages:
            payload = message["payload"]
            if payload.get("run_id") != context.run_id:
                continue
            parts = payload["traceparent"].split("-")
            assert parts[3] == "01", "E2E trace must be sampled"
            producers.setdefault(parts[1], set()).add(parts[2])
        assert producers, "no current-run producer trace context in pipeline evidence"
        pending = dict(producers)
        found = {}
        deadline = time.monotonic() + context.timeout_seconds
        with httpx.Client(timeout=context.timeout_seconds, trust_env=False) as client:
            while pending:
                for trace_id, span_ids in list(pending.items()):
                    response = client.get(
                        context.config["observability"]["jaeger_url"]
                        + "/api/traces/"
                        + trace_id,
                        params={"raw": "true"},
                    )
                    if response.status_code == 404:
                        continue
                    response.raise_for_status()
                    traces = response.json().get("data", [])
                    if not traces:
                        continue
                    spans = [span for trace in traces for span in trace["spans"]]
                    actual = {span["spanID"] for span in spans}
                    if not span_ids <= actual:
                        continue
                    assert all(
                        span["traceID"] == trace_id and span["duration"] >= 0
                        for span in spans
                    )
                    # Remote external parents need not be exported by this project.
                    # Every producer claimed by the actual pipeline must be present above.
                    assert all(
                        reference.get("traceID", trace_id) == trace_id
                        for span in spans
                        for reference in span.get("references", [])
                        if reference["refType"] == "CHILD_OF"
                    ), "child span crossed its parent trace"
                    found[trace_id] = traces
                    del pending[trace_id]
                if pending:
                    if time.monotonic() >= deadline:
                        raise AssertionError(
                            f"current-run producer spans were not exported to Jaeger: {pending}"
                        )
                    time.sleep(1)
        context.evidence("traces.json", json.dumps(found, indent=2))
        return {
            "run_id": context.run_id,
            "trace_ids": sorted(found),
            "sampling": "always_on",
        }
