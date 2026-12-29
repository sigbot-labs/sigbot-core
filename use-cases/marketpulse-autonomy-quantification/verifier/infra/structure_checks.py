import ast
import importlib.util
import json
import re

from verifier.context import BaseVerifier, VerificationContext


class CaseStructure:
    @staticmethod
    def validate_imports(root):
        checked = 0
        for source in root.rglob("*.py"):
            if {"reports", ".venv", "__pycache__"}.intersection(source.parts):
                continue
            for node in ast.walk(ast.parse(source.read_text())):
                if (
                    not isinstance(node, ast.ImportFrom)
                    or not node.module
                    or node.level
                ):
                    continue
                if node.module.split(".", 1)[0] not in {"util", "deploy", "verifier"}:
                    continue
                path = root.joinpath(*node.module.split(".")).with_suffix(".py")
                if not path.is_file():
                    raise AssertionError(
                        f"missing case import {node.module} in {source.relative_to(root)}"
                    )
                exported = set()
                for item in ast.parse(path.read_text()).body:
                    if isinstance(
                        item, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
                    ):
                        exported.add(item.name)
                    elif isinstance(item, (ast.Import, ast.ImportFrom)):
                        exported.update(
                            alias.asname or alias.name for alias in item.names
                        )
                for alias in node.names:
                    if alias.name not in exported:
                        raise AssertionError(
                            f"missing case symbol {node.module}.{alias.name}"
                        )
                checked += 1
        return checked


class E2ES00StructureVerifier(BaseVerifier):
    @staticmethod
    def deploy(context: VerificationContext):
        """No additional scenario deployment is required."""

    @staticmethod
    def init(context: VerificationContext):
        """No additional scenario initialization is required."""

    @staticmethod
    def verify(context: VerificationContext):
        root = context.root
        required = [
            "runner.py",
            "requirements.txt",
            "README.md",
            "README_CN.md",
            "verifier/context.py",
            "util/docker.py",
            "util/kubernetes.py",
            "util/images.py",
            "util/process.py",
            "util/report.py",
            "verifier/infra/s00_infrastructure.py",
            "verifier/web/s70_dashboard.py",
        ]
        for filename in required:
            assert (root / filename).is_file(), f"missing required file: {filename}"
        for obsolete in (
            "tests",
            "deploy/component",
            "deploy/helm",
            "deploy/docker-compose.yaml",
            "deploy/mock_social",
            "deploy/mock_openai",
        ):
            assert not (root / obsolete).exists(), f"obsolete case layout: {obsolete}"
        allowed_utilities = {
            "process": {"E2EProcessHelper"},
            "files": {"E2EFileHelper"},
            "images": {"E2EImagesDefinitions"},
            "postgres": {"E2EPostgresImporter", "E2EPostgresChecker"},
            "pgvector": {"E2EPgvectorImporter"},
            "sqlite": {"E2ESQLiteImporter", "E2ESQLiteChecker"},
            "kubernetes": {"E2EKubernetesDeployer", "E2EKubernetesCleaner"},
            "docker": {"E2EDockerDeployer", "E2EDockerCleaner"},
            "report": {"E2EReportHelper"},
            "constant": {"E2EOtherDefinitions"},
        }
        for path in (root / "util").rglob("*"):
            if not path.is_file() or "__pycache__" in path.parts:
                continue
            assert (
                path.parent == root / "util"
                and path.suffix == ".py"
                and path.stem in allowed_utilities
            ), f"non-generic utility: {path}"
            tree = ast.parse(path.read_text())
            classes = {
                node.name for node in tree.body if isinstance(node, ast.ClassDef)
            }
            assert (
                classes == allowed_utilities[path.stem]
            ), f"utility classes differ: {path} {classes}"
        checked_imports = CaseStructure.validate_imports(root)
        source_count = 0
        for path in root.rglob("*.py"):
            if {"reports", ".venv", "__pycache__"}.intersection(path.parts):
                continue
            tree = ast.parse(path.read_text(), filename=str(path))
            source_count += 1
            assert not any(
                isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                for node in tree.body
            ), f"module-level function: {path}"
            source_lines = sum(
                bool(line.strip()) and not line.lstrip().startswith("#")
                for line in path.read_text().splitlines()
            )
            assert source_lines <= 800, f"source exceeds 800 lines: {path}"
        config_extensions = {
            ".json",
            ".yaml",
            ".yml",
            ".sql",
            ".conf",
            ".toml",
            ".env",
            ".gz",
        }
        for path in (root / "deploy").rglob("*"):
            if path.is_file() and "config" in path.relative_to(root).parts:
                assert (
                    path.suffix in config_extensions
                ), f"non-declarative config: {path}"
        for path in (root / "verifier").rglob("*.py"):
            if path.name == "context.py" or not re.fullmatch(
                r"s\d{2}_.*\.py", path.name
            ):
                continue
            assert re.fullmatch(
                r"s\d{2}_[a-z][a-z0-9_]*\.py", path.name
            ), f"invalid verifier name: {path}"
            name = (
                "E2ES"
                + path.stem[1:3]
                + "".join(part.capitalize() for part in path.stem[4:].split("_"))
                + "Verifier"
            )
            tree = ast.parse(path.read_text())
            scenario = next(
                (
                    node
                    for node in tree.body
                    if isinstance(node, ast.ClassDef) and node.name == name
                ),
                None,
            )
            assert scenario is not None, f"missing scenario class: {name}"
            assert any(
                isinstance(base, ast.Name) and base.id == "BaseVerifier"
                for base in scenario.bases
            ), f"scenario must inherit BaseVerifier: {path}"
            methods = {
                node.name for node in scenario.body if isinstance(node, ast.FunctionDef)
            }
            assert {
                "deploy",
                "init",
                "verify",
            } <= methods, f"incomplete lifecycle: {path}"
        spec = importlib.util.spec_from_file_location(
            "marketpulse_runner", root / "runner.py"
        )
        runner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runner)
        registered = set(runner.CaseRunner.scenarios.values())
        discovered = {
            ".".join(path.relative_to(root).with_suffix("").parts)
            for path in (root / "verifier").rglob("s[0-9][0-9]_*.py")
        }
        assert (
            registered == discovered
        ), f"orphaned or missing verifiers: {registered ^ discovered}"
        matrix = json.loads((root / "deploy/sigbot/config/matrix.json").read_text())
        for deployer, scenarios in matrix.items():
            numbers = [
                int(runner.CaseRunner.scenarios[name].rsplit(".", 1)[-1][1:3])
                for name in scenarios
            ]
            assert numbers == sorted(numbers), f"unordered {deployer} scenario timeline"
        import yaml

        plan = yaml.safe_load((root / "deploy/sigbot/config/config.yaml").read_text())[
            "deployment"
        ]
        platforms = {
            "emqx": "${EMQX_PLATFORM:-linux/amd64}",
            "etcd": "${ETCD_PLATFORM:-linux/amd64}",
            "kafka": "${KAFKA_PLATFORM:-linux/amd64}",
        }
        for component in plan["compose"]:
            compose = root / "deploy" / component / "docker-compose.yaml"
            from util.docker import E2EDockerDeployer

            document = E2EDockerDeployer.document(compose)
            for name, service in document["services"].items():
                assert service.get("platform") == platforms.get(
                    name, "linux/amd64"
                ), f"nonstandard platform in {compose}"
                assert "${" in service["image"], f"image bypasses catalog in {compose}"
        project = root / "deploy/sigbot"
        assert {p.name for p in project.iterdir() if p.name != "__pycache__"} == {
            "Dockerfile",
            "Dockerfile.dockerignore",
            "config",
            "docker-compose.yaml",
        }
        assert not (root / "config").exists()
        for name in ("mock-common", "mock_api.py", "images.py"):
            assert not (root / "deploy" / name).exists()
        for name in ("Dockerfile", "Dockerfile.dockerignore"):
            assert (project / name).is_symlink()
            assert (project / name).resolve() == (
                root.parents[1] / "deploy/docker" / name
            ).resolve()
        for component in plan["components"]:
            if not component.get("build"):
                continue
            directory = root / "deploy" / component["directory"]
            for filename in (
                "source/pyproject.toml",
                "Dockerfile",
                "docker-compose.yaml",
                "helm/Chart.yaml",
                "helm/values.yaml",
            ):
                assert (
                    directory / filename
                ).is_file(), f"missing component artifact: {directory / filename}"
        repository = context.root.parents[1]
        domains = {
            "component/backtest": "Backtest",
            "component/datafeed": "Datafeed",
            "component/evaluator": "Evaluator",
            "component/logger": "Logger",
            "component/strategy/runner": "Strategy",
            "component/exporter": "Exporter",
            "component/notifier": "Notifier",
            "controller": "Controller",
            "exchange": "Exchange",
            "messager": "Messager",
            "discovery": "Discovery",
            "component/order": "Order",
            "component/wallet": "Wallet",
        }
        forbidden_storage_tokens = (
            "sqlx::",
            "PgPool",
            "QueryBuilder",
            "SELECT ",
            "INSERT INTO ",
            "UPDATE ",
            "DELETE FROM ",
            "CREATE TABLE",
        )
        largest = 0
        for domain, name in domains.items():
            source = repository / "src" / domain / "src"
            contract = source / f"{name.lower()}.rs"
            if (
                not contract.is_file()
                or f"pub trait I{name}: IProvider" not in contract.read_text()
            ):
                raise AssertionError(
                    f"missing shared Provider domain contract: {domain}"
                )
            for path in source.rglob("*.rs"):
                text = path.read_text()
                lines = sum(
                    1
                    for line in text.splitlines()
                    if line.strip() and not line.lstrip().startswith("//")
                )
                largest = max(largest, lines)
                if path.name.endswith("_factory.rs") or lines > 800:
                    raise AssertionError(
                        f"nonconforming domain source: {path.relative_to(repository)}"
                    )
                if any(token in text for token in forbidden_storage_tokens):
                    raise AssertionError(
                        f"domain source owns database SQL: {path.relative_to(repository)}"
                    )
        if (repository / "src/core/src/sys").exists() or (
            repository / "src/core/src/store"
        ).exists():
            raise AssertionError("obsolete core sys/store package remains")
        return {
            "case_imports": checked_imports,
            "python_sources": source_count,
            "domain_contracts": len(domains),
            "largest_domain_source_lines": largest,
            "structure": "valid",
        }
