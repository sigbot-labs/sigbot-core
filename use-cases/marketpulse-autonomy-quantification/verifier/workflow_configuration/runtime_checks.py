import json
import os

from verifier.context import BaseVerifier, VerificationContext
from verifier.workflow_configuration.runtime import ProductServices


class E2ES40RuntimeVerifier(BaseVerifier):
    @staticmethod
    def deploy(context: VerificationContext):
        manifest = context.report_root / "runtime" / "processes.json"
        if not manifest.exists():
            # Fixed case ports are reused across reports. Retire only processes whose
            # executable and kernel start time still match an earlier owned manifest.
            for index, previous in enumerate(
                (context.root / "reports").glob("**/runtime/processes.json")
            ):
                if previous == manifest:
                    continue
                records = json.loads(previous.read_text())
                if records and records[0].get("backend", "docker") != context.deployer:
                    continue
                if any(ProductServices.is_running(record) for record in records):
                    context.evidence(
                        f"retired-runtime-{index}.json", previous.read_text()
                    )
                    ProductServices.stop(previous)
        if manifest.exists():
            records = json.loads(manifest.read_text())
            if any(record["run_id"] != context.run_id for record in records):
                context.evidence(
                    f"previous-runtime-round-{context.round_number}.json",
                    manifest.read_text(),
                )
                ProductServices.stop(manifest)
        os.environ[context.config["workflow"]["run_id_env"]] = context.run_id
        from verifier.otel.jaeger import JaegerConfiguration
        from verifier.otel.prometheus import PrometheusConfiguration

        JaegerConfiguration.reset(context)
        PrometheusConfiguration.reload(context)
        context.state["services"] = ProductServices(context)

    @staticmethod
    def init(context: VerificationContext):
        context.state["services"].seed()

    @staticmethod
    def verify(context: VerificationContext):
        result = context.state["services"].start(initialize=False)
        records = result["processes"]
        assert records and all(
            ProductServices.is_running(record) for record in records
        ), "runtime processes stopped after deployment"
        return result
