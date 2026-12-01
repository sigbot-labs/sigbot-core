"""Validate expected flow logs from the current workload, with owned evidence."""

import json

from verifier.context import BaseVerifier, VerificationContext
from verifier.workflow_configuration.runtime import ProductServices


class WorkloadLogEvidence:
    @staticmethod
    def field(document, key):
        if isinstance(document, dict):
            if key in document:
                return document[key]
            for value in document.values():
                found = WorkloadLogEvidence.field(value, key)
                if found is not None:
                    return found
        return None

    @classmethod
    def matches(cls, line, expected, run_id):
        try:
            document = json.loads(line)
        except ValueError:
            return False
        if cls.field(document, "message") != expected["message"]:
            return False
        return all(
            cls.field(document, key) == (run_id if value == "$run_id" else value)
            for key, value in expected["fields"].items()
        )


class E2ES72LogsVerifier(BaseVerifier):
    @staticmethod
    def deploy(context: VerificationContext):
        """Business scenarios own workload deployment."""

    @staticmethod
    def init(context: VerificationContext):
        BaseVerifier.require(context, "pipeline")

    @staticmethod
    def verify(context: VerificationContext):
        expected = context.config["observability"]["logs"]
        manifest = context.report_root / "runtime/processes.json"
        records = {
            record["name"]: record for record in json.loads(manifest.read_text())
        }
        sources = {}
        for name in expected:
            record = records[name]
            assert record["run_id"] == context.run_id and ProductServices.is_running(
                record
            ), f"log source is outside current live run: {name}"
            sources[name] = ProductServices.logs(record)
        for name, specification in expected.items():
            assert any(
                WorkloadLogEvidence.matches(line, specification, context.run_id)
                for line in sources[name].splitlines()
            ), f"missing business flow log for {name}: {specification['message']}"
            context.evidence(name + ".log", sources[name])
        return {
            "run_id": context.run_id,
            "checked": sorted(expected),
            "source": context.deployer,
        }
