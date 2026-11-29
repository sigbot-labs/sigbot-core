"""Bounded process execution and reusable Rust integration checks."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import signal
import site
import subprocess
from pathlib import Path


class E2EProcessHelper:
    @staticmethod
    def identity(pid):
        import psutil

        try:
            process = psutil.Process(pid)
            if process.status() == psutil.STATUS_ZOMBIE:
                return None
            return (str(Path(process.exe()).resolve()), str(process.create_time()))
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            return None

    @staticmethod
    def terminate(pid, force=False):
        if os.name == "posix":
            os.killpg(pid, signal.SIGKILL if force else signal.SIGTERM)
        else:
            import psutil

            process = psutil.Process(pid)
            for child in reversed(process.children(recursive=True)):
                child.kill() if force else child.terminate()
            process.kill() if force else process.terminate()

    def __init__(self, context):
        self.context = context

    def command(
        self, argv, *, input_text=None, allow_exit_codes=(0,), include_stderr=False
    ):
        image_fetch = any(
            Path(str(argument)).name == "mirror-pull.sh" for argument in argv
        )
        timeout = (
            max(
                self.context.timeout_seconds,
                getattr(self.context, "build_timeout_seconds", 7200),
            )
            if "build" in argv or image_fetch
            else self.context.timeout_seconds
        )
        result = subprocess.run(
            argv,
            cwd=self.context.root,
            input=input_text,
            text=True,
            capture_output=True,
            timeout=timeout,
            check=False,
            env=dict(os.environ),
        )
        if result.returncode not in allow_exit_codes:
            image_fetch = any(
                Path(str(argument)).name == "mirror-pull.sh" for argument in argv
            )
            if ("build" in argv or image_fetch) and input_text is None:
                evidence = self.context.evidence(
                    "image-fetch.log" if image_fetch else "image-build.log",
                    result.stdout + result.stderr,
                )
                raise RuntimeError(
                    f"image {'fetch' if image_fetch else 'build'} failed; inspect {evidence}"
                )
            if "compose" in argv and "up" in argv:
                evidence = self.context.evidence("deployment-stderr.log", result.stderr)
                raise RuntimeError(f"Compose deployment failed; inspect {evidence}")
            # Commands never contain credentials. Do not log rendered Secret documents.
            if input_text is None:
                self.context.evidence(
                    "deployment-command-failure.log", result.stdout + result.stderr
                )
            raise RuntimeError(
                f"deployment command failed ({result.returncode}): {shlex.join(argv)}"
            )
        return result.stdout + (result.stderr if include_stderr else "")

    @staticmethod
    def compiler_inputs(repository, binary):
        dependency_file = binary.with_name(binary.name + ".d")
        if not dependency_file.is_file():
            return None
        declaration = dependency_file.read_text().replace("\\\n", "").split("\n", 1)[0]
        _, separator, dependencies = declaration.partition(": ")
        if not separator:
            return None
        return [repository / path for path in shlex.split(dependencies)]

    @staticmethod
    def sources(repository, package, include_tests=True):
        metadata = subprocess.run(
            ["cargo", "metadata", "--offline", "--no-deps", "--format-version", "1"],
            cwd=repository,
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        )
        packages = {
            item["name"]: item for item in json.loads(metadata.stdout)["packages"]
        }
        sources = [
            repository / "Cargo.toml",
            repository / "Cargo.lock",
            repository / "build/metadata.rs",
            repository / "build/build_setpy.rs",
        ]
        pending, visited = [package], set()
        while pending:
            name = pending.pop()
            if name in visited:
                continue
            visited.add(name)
            item = packages[name]
            root = Path(item["manifest_path"]).parent
            sources.extend([root / "Cargo.toml", root / "build.rs"])
            sources.extend(
                path
                for path in (root / "src").rglob("*")
                if path.suffix in {".rs", ".py", ".proto"}
            )
            sources.extend((root / "proto").glob("*.proto"))
            if name == "sigbot-controller":
                # Controller embeds this official chart with include_bytes!.
                # A chart-only change must invalidate its dependent test binaries.
                sources.append(
                    repository / "deploy/helm/sigbot/charts/redis-cluster-8.8.2.tgz"
                )
            if name == package and include_tests:
                sources.extend((root / "tests").rglob("*.rs"))
            pending.extend(
                dependency["name"]
                for dependency in item["dependencies"]
                if dependency["name"] in packages and dependency["kind"] != "dev"
            )
        return [path for path in sources if path.is_file()]

    @staticmethod
    def execute(
        context,
        package,
        target,
        tests,
        extra_environment,
        command_prefix=None,
        *,
        ignored=True,
    ):
        repository = context.root.parents[1]
        environment = {
            **os.environ,
            "PYTHONPATH": os.pathsep.join(
                [*site.getsitepackages(), os.environ.get("PYTHONPATH", "")]
            ),
            "CARGO_BUILD_JOBS": "1",
            "CARGO_PROFILE_DEV_DEBUG": "0",
            "CARGO_PROFILE_TEST_DEBUG": "0",
            "CARGO_INCREMENTAL": "0",
            **extra_environment,
        }
        database_url = environment.get("MARKETPULSE_DATABASE_URL")
        if database_url:
            # Product crates consume only the typed central configuration.
            # MARKETPULSE_DATABASE_URL remains an E2E harness input and is
            # translated once at the process boundary.
            environment["SIGBOT__STORAGE__POSTGRES__URL"] = database_url
        token = environment.get(context.config["token_env"])
        if token:
            environment["SIGBOT__SECRETS__VALUES__MARKETPULSE_API_TOKEN"] = token
        archive = context.config["log_archive"]
        if archive.get("endpoint"):
            environment["MARKETPULSE_LOG_ARCHIVE_ENDPOINT"] = archive["endpoint"]
        access_key = environment.get(archive["access_key_env"])
        secret_key = environment.get(archive["secret_key_env"])
        if access_key:
            environment["SIGBOT__SECRETS__VALUES__MINIO_ACCESS_KEY"] = access_key
        if secret_key:
            environment["SIGBOT__SECRETS__VALUES__MINIO_SECRET_KEY"] = secret_key
        mqtt_password = environment.get(context.config["mqtt"]["password_env"])
        if mqtt_password:
            environment["SIGBOT__SECRETS__VALUES__MQTT_PASSWORD"] = mqtt_password
        binary = None
        if context.skip_build:
            # Shared DTO/SDK changes invalidate every dependent binary too. An
            # own-crate-only mtime check could silently reuse a stale contract.
            # Each candidate's .d inputs below track its exact test modules;
            # unrelated test files must not invalidate an unchanged target.
            latest_source = max(
                path.stat().st_mtime
                for path in E2EProcessHelper.sources(
                    repository, package, include_tests=False
                )
            )
            candidates = sorted(
                (repository / "target/debug/deps").glob(target + "-*"),
                key=lambda path: path.stat().st_mtime,
                reverse=True,
            )
            for candidate in candidates:
                if not candidate.is_file() or not os.access(candidate, os.X_OK):
                    continue
                if latest_source > candidate.stat().st_mtime:
                    continue
                inputs = E2EProcessHelper.compiler_inputs(repository, candidate)
                if inputs is None or any(
                    not path.is_file()
                    or path.stat().st_mtime > candidate.stat().st_mtime
                    for path in inputs
                ):
                    continue
                listing = subprocess.run(
                    [str(candidate), "--list", *(["--ignored"] if ignored else [])],
                    cwd=repository,
                    capture_output=True,
                    text=True,
                    timeout=15,
                    check=False,
                )
                if listing.returncode == 0 and all(
                    name + ": test" in listing.stdout for name in tests
                ):
                    binary = candidate
                    break
            if binary is None:
                raise RuntimeError(
                    f"compiled {package}/{target} with the required tests is missing; build it first"
                )
            command = [str(binary)]
        else:
            target_path = repository / "target"
            size = (
                sum(
                    path.stat().st_size
                    for path in target_path.rglob("*")
                    if path.is_file()
                )
                if target_path.exists()
                else 0
            )
            if size > 20 * 1024**3:
                subprocess.run(
                    ["cargo", "clean"],
                    cwd=repository,
                    check=True,
                    timeout=context.timeout_seconds,
                )
            command = [
                "cargo",
                "test",
                "--locked",
                "-p",
                package,
                "--test",
                target,
                "--no-run",
            ]
            build = subprocess.run(
                [*(command_prefix or []), *command],
                cwd=repository,
                env=environment,
                capture_output=True,
                text=True,
                timeout=context.build_timeout_seconds,
                check=False,
            )
            evidence = context.evidence(
                target + "-build.log", build.stdout + build.stderr
            )
            if build.returncode:
                raise RuntimeError(
                    f"Rust contract build failed; inspect {evidence.name}"
                )
            from dataclasses import replace

            result = E2EProcessHelper.execute(
                replace(context, skip_build=True),
                package,
                target,
                tests,
                extra_environment,
                command_prefix,
                ignored=ignored,
            )
            result["build_command"] = command
            result["build_evidence"] = str(evidence)
            return result
        commands, outputs = [], []
        for name in tests:
            flags = [
                *(["--ignored"] if ignored else []),
                "--nocapture",
                "--test-threads=1",
            ]
            invocation = [*command, name, *([] if binary else ["--"]), *flags]
            invocation = [*(command_prefix or []), *invocation]
            commands.append(invocation)
            result = subprocess.run(
                invocation,
                cwd=repository,
                env=environment,
                capture_output=True,
                text=True,
                timeout=context.timeout_seconds,
                check=False,
            )
            output = result.stdout + result.stderr
            for key in (
                context.config["token_env"],
                context.config["database_url_env"],
                context.config["mqtt"]["password_env"],
                context.config["mqtt"]["signing_key_env"],
            ):
                if environment.get(key):
                    output = output.replace(environment[key], "[REDACTED]")
            for key, value in extra_environment.items():
                if value and key.endswith(
                    ("_URL", "_PASSWORD", "_TOKEN", "_SECRET", "_KEY")
                ):
                    output = output.replace(value, "[REDACTED]")
            outputs.append("$ " + shlex.join(invocation) + "\n" + output)
            passed = re.search(
                r"test result: ok\. 1 passed; 0 failed; 0 ignored;", result.stdout
            )
            observed = re.search(
                r"(?m)^test \S*" + re.escape(name) + r" \.\.\. ", result.stdout
            )
            if result.returncode or not passed or not observed:
                evidence = context.evidence(target + ".log", "\n".join(outputs))
                raise AssertionError(
                    f"required real {package} test {name} failed; inspect {evidence}"
                )
        evidence = context.evidence(target + ".log", "\n".join(outputs))
        return {
            "commands": commands,
            "evidence": str(evidence),
            "tests": tests,
            "executed_test_count": len(tests),
            "binary_sha256": (
                hashlib.sha256(binary.read_bytes()).hexdigest() if binary else None
            ),
        }
