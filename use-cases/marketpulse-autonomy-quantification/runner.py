#!/usr/bin/env python3
"""Single case entrypoint: bounded scenarios, deployment, evidence and optional cleanup."""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import os
import subprocess
import sys
import time
from contextlib import ExitStack
from pathlib import Path


class CaseBootstrap:
    @classmethod
    def prepare(cls, root, deployer, browser_required):
        interpreter = Path(
            os.environ.get(
                "E2E_PYTHON",
                root
                / (
                    ".venv/Scripts/python.exe"
                    if os.name == "nt"
                    else ".venv/bin/python"
                ),
            )
        )
        if not interpreter.is_absolute():
            interpreter = root / interpreter
        interpreter = interpreter.absolute()
        if not interpreter.exists():
            subprocess.run(
                [sys.executable, "-m", "venv", str(interpreter.parent.parent)],
                check=True,
            )
        requirements = root / "requirements.txt"
        digest = hashlib.sha256(requirements.read_bytes()).hexdigest()
        marker = interpreter.parent.parent / ".requirements.sha256"
        if not marker.is_file() or marker.read_text().strip() != digest:
            # VCS pins can change while the distribution keeps the same package version.
            subprocess.run(
                [
                    str(interpreter),
                    "-m",
                    "pip",
                    "install",
                    "--disable-pip-version-check",
                    "--force-reinstall",
                    "-r",
                    str(requirements),
                ],
                check=True,
            )
            marker.write_text(digest + "\n")
        browser = os.environ.get(
            "PLAYWRIGHT_CHROMIUM_EXECUTABLE",
            os.environ.get("MARKETPULSE_CHROMIUM_PATH"),
        )
        if browser and not (Path(browser).is_file() and os.access(browser, os.X_OK)):
            raise ValueError(
                "configured Chromium executable is missing or not executable"
            )
        if browser_required and not browser:
            subprocess.run(
                [str(interpreter), "-m", "playwright", "install", "chromium"],
                check=True,
                env={**os.environ, "PLAYWRIGHT_SKIP_BROWSER_GC": "1"},
            )
        # Do not resolve either path: venv/python is commonly a symlink to the
        # system binary, but its path is what activates the virtual environment.
        if Path(sys.executable).absolute() != interpreter:
            os.execve(
                str(interpreter),
                [str(interpreter), str(Path(__file__).resolve()), *sys.argv[1:]],
                dict(os.environ),
            )


class CaseRunner:
    scenarios = {
        "infrastructure": "verifier.infra.s00_infrastructure",
        "controller-discovery": "verifier.controller.s05_discovery",
        "workflow-configuration": "verifier.workflow_configuration.s10_configuration",
        "workflow-start": "verifier.workflow_configuration.s11_start",
        "market-data": "verifier.market_data.s20_ingestion",
        "decision": "verifier.decision.s30_decision",
        "execution-settlement": "verifier.execution_settlement.s40_settlement",
        "delivery-audit": "verifier.delivery_audit.s50_delivery",
        "recovery-replay": "verifier.recovery_replay.s60_recovery",
        "redis-recovery": "verifier.recovery_replay.s61_redis_cluster",
        "web": "verifier.web.s70_dashboard",
        "otel-metrics": "verifier.otel.s55_metrics",
        "otel-tracing": "verifier.otel.s56_tracing",
        "otel-logs": "verifier.otel.s57_logs",
    }

    @classmethod
    def main(cls):
        root = Path(__file__).resolve().parent
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument(
            "--scenario",
            action="append",
            help="repeat or comma-separate: " + ",".join(cls.scenarios),
        )
        parser.add_argument("--rounds", type=int, default=1)
        parser.add_argument(
            "--deployer", choices=["docker", "kubernetes"], default="docker"
        )
        parser.add_argument("--timeout", type=float, default=600)
        parser.add_argument("--build-timeout", type=float, default=7200)
        parser.add_argument(
            "--config", type=Path, default=root / "deploy/sigbot/config/config.yaml"
        )
        parser.add_argument("--deploy", action="store_true")
        parser.add_argument(
            "--prepare-dependencies",
            action="store_true",
            help="prepare the case-local Python environment without deployment or browser downloads",
        )
        parser.add_argument(
            "--render-only",
            action="store_true",
            help="validate infrastructure structure, schemas and formal deployment rendering without accessing live services",
        )
        parser.add_argument(
            "--prepare-images",
            action="store_true",
            help="prepare official project and boundary images without deploying middleware",
        )
        parser.add_argument("--reuse-environment", action="store_true")
        parser.add_argument(
            "--skip-build", "--reuse-build", dest="skip_build", action="store_true"
        )
        parser.add_argument("--cleanup-after-run", action="store_true")
        parser.add_argument("--cleanup", action="store_true")
        parser.add_argument(
            "--cleanup-workers",
            action="store_true",
            help="remove only the owned Kubernetes worker acceptance namespace",
        )
        parser.add_argument(
            "--stop-runtime",
            action="store_true",
            help="stop only owned component workloads; keep infrastructure and evidence",
        )
        args = parser.parse_args()
        if args.prepare_images and (
            args.deploy
            or args.cleanup
            or args.cleanup_workers
            or args.stop_runtime
            or args.cleanup_after_run
        ):
            parser.error(
                "--prepare-images cannot be combined with deployment or cleanup operations"
            )
        if args.rounds < 1 or args.timeout <= 0 or args.build_timeout <= 0:
            parser.error("rounds and timeout must be positive")
        matrix = json.loads((root / "deploy/sigbot/config/matrix.json").read_text())
        selected = list(
            dict.fromkeys(
                name
                for group in (args.scenario or [",".join(matrix[args.deployer])])
                for name in group.split(",")
            )
        )
        if set(selected) - cls.scenarios.keys():
            parser.error("unknown scenario")
        CaseBootstrap.prepare(
            root,
            args.deployer,
            not (
                args.prepare_images
                or args.prepare_dependencies
                or args.cleanup
                or args.cleanup_workers
                or args.stop_runtime
            )
            and "web" in selected,
        )
        if args.prepare_dependencies:
            print("E2E Python dependencies ready", flush=True)
            return 0
        from util.constant import E2EOtherDefinitions
        from util.report import E2EReportHelper
        from verifier.context import CaseEnvironment, VerificationContext
        from verifier.recovery_replay.broker import BrokerCredentials
        from verifier.workflow_configuration.runtime import ProductServices

        run_id = E2EOtherDefinitions.generate()
        report_root = E2EReportHelper.create(root)
        config = VerificationContext.load_config(args.config)
        context = VerificationContext(
            root,
            report_root,
            run_id,
            "deployment",
            1,
            args.timeout,
            args.deployer,
            config,
            args.skip_build,
            build_timeout_seconds=args.build_timeout,
        )
        if args.render_only and selected != ["infrastructure"]:
            parser.error("--render-only requires --scenario infrastructure")
        config["render_only"] = args.render_only
        read_only = (
            args.render_only
            or args.prepare_images
            or set(selected)
            <= {
                "structure",
                "schemas",
                "deployment",
            }
        )
        if (
            args.deployer == "kubernetes"
            and not read_only
            and not (args.cleanup or args.cleanup_workers or args.stop_runtime)
        ):
            from util.kubernetes import E2EKubernetesDeployer

            E2EKubernetesDeployer.ImageLoader(context.controller())
        should_deploy = not args.prepare_images and (
            args.deploy or (not args.reuse_environment and not read_only)
        )
        CaseEnvironment.initialize(root, deploy=should_deploy, config=config)
        CaseEnvironment.configure_backend(context)
        if (should_deploy or not read_only) and not (
            args.cleanup or args.cleanup_workers or args.stop_runtime
        ):
            BrokerCredentials.initialize(context)
        deployer = context.controller()
        results = []
        try:
            if args.prepare_images:
                from verifier.infra.deployment import ApplicationDeployment

                ApplicationDeployment.prepare_images(context, build_boundaries=True)
                results.append({"scenario": "prepare-images", "status": "PASS"})
            elif args.stop_runtime:
                ProductServices.cleanup(root, backend=args.deployer)
                results.append({"scenario": "stop-runtime", "status": "PASS"})
            elif args.cleanup_workers:
                from verifier.workflow_configuration.workers import KubernetesWorkers

                KubernetesWorkers(context).cleanup()
                results.append({"scenario": "cleanup-workers", "status": "PASS"})
            elif args.cleanup:
                ProductServices.cleanup(root, backend=args.deployer)
                cls.cleanup_deployment(context)
                results.append({"scenario": "cleanup", "status": "PASS"})
            else:
                if should_deploy:
                    from verifier.infra.deployment import ApplicationDeployment

                    ApplicationDeployment.configure(context)
                    ApplicationDeployment.prepare_images(context)
                    from verifier.otel.prometheus import PrometheusConfiguration

                    PrometheusConfiguration.prepare(context)
                    from verifier.infra.minio import MinioCarrier

                    MinioCarrier.prepare(context)
                    ProductServices.cleanup(root, backend=args.deployer)
                    cls.cleanup_deployment(context)
                    ApplicationDeployment.prepare_secrets(context)
                    deployer.deploy()
                    from verifier.delivery_audit.archive import ArchiveStorage
                    from verifier.execution_settlement.database import CaseDatabase

                    CaseDatabase(context).bootstrap()
                    ArchiveStorage(context).bootstrap()
                    ApplicationDeployment.start_platform(context)
                elif not read_only:
                    from verifier.infra.deployment import ApplicationDeployment

                    ApplicationDeployment.load_environment(context)
                    deployer.verify_environment()
                for round_number in range(1, args.rounds + 1):
                    for scenario in selected:
                        started = time.monotonic()
                        context = VerificationContext(
                            root,
                            report_root,
                            run_id,
                            scenario,
                            round_number,
                            args.timeout,
                            args.deployer,
                            config,
                            args.skip_build,
                            build_timeout_seconds=args.build_timeout,
                        )
                        print(f"START {scenario} round={round_number}", flush=True)
                        try:
                            evidence = cls.verify_scenario(
                                cls.scenarios[scenario], context
                            )
                            result = {
                                "scenario": scenario,
                                "round": round_number,
                                "status": "PASS",
                                "evidence": evidence,
                            }
                        except Exception as error:
                            import traceback

                            context.evidence(
                                "failure-traceback.log", traceback.format_exc()
                            )
                            result = {
                                "scenario": scenario,
                                "round": round_number,
                                "status": "FAIL",
                                "error": cls.redact(str(error), context),
                            }
                        result["duration_seconds"] = round(
                            time.monotonic() - started, 3
                        )
                        results.append(result)
                        context.evidence(
                            f"round-{round_number}.json",
                            json.dumps(result, indent=2, ensure_ascii=False),
                        )
                        print(f"{result['status']} {scenario}", flush=True)
        except KeyboardInterrupt:
            results.append(
                {
                    "scenario": context.scenario,
                    "round": context.round_number,
                    "status": "FAIL",
                    "error": "verification interrupted before completion",
                }
            )
        except Exception as error:
            import traceback

            context.evidence("deployment-failure-traceback.log", traceback.format_exc())
            results.append(
                {
                    "scenario": "deployment",
                    "status": "FAIL",
                    "error": cls.redact(str(error), context),
                }
            )
        finally:
            if args.cleanup_after_run:
                try:
                    ProductServices.cleanup(
                        root, backend=args.deployer, reports=report_root
                    )
                    cls.cleanup_deployment(context)
                except Exception as error:
                    results.append(
                        {
                            "scenario": "cleanup",
                            "status": "FAIL",
                            "error": cls.redact(str(error), context),
                        }
                    )
            E2EReportHelper.finalize(context, results)
            print(f"Report: {report_root}", flush=True)
        return 0 if results and all(r["status"] == "PASS" for r in results) else 1

    @staticmethod
    def cleanup_deployment(context):
        from verifier.infra.authguard import AuthguardDeployment

        AuthguardDeployment.cleanup_gateway(context)
        context.controller().cleanup()

    @staticmethod
    def verify_scenario(module_name, context):
        module = importlib.import_module(module_name)
        description = module_name.rsplit(".", 1)[-1]
        name = (
            "E2ES"
            + description[1:3]
            + "".join(part.capitalize() for part in description[4:].split("_"))
            + "Verifier"
        )
        verifier = getattr(module, name)
        with ExitStack() as cleanup:
            context.state["cleanup"] = cleanup
            context.state["deployment"] = verifier.deploy(context)
            context.state["initialization"] = verifier.init(context)
            evidence = verifier.verify(context)
        return evidence

    @staticmethod
    def redact(value, context):
        from util.report import E2EReportHelper

        return E2EReportHelper.redact(value, context)


if __name__ == "__main__":
    raise SystemExit(CaseRunner.main())
