import json
import os
import shlex
import subprocess
import time

from util.process import E2EProcessHelper


class E2EDockerDeployer(E2EProcessHelper):
    class Engine:
        _inspect_capabilities = {}

        def __init__(self, override=None):
            command = os.environ.get(override, "") if override else ""
            arguments = shlex.split(
                command or os.environ.get("CONTAINER_CLI", "docker")
            )
            if arguments[:2] == ["sudo", "-n"]:
                self.sudo, arguments = True, arguments[2:]
                if arguments[:1] == ["--preserve-env"]:
                    arguments = arguments[1:]
            else:
                self.sudo = False
            if arguments not in [["docker"], ["podman"]]:
                raise ValueError("E2E requires a local Docker or Podman engine")
            self.name = arguments[0]

        def detect(self):
            if self.name != "docker":
                return self.name
            result = subprocess.run(
                self.arguments() + ["context", "show"],
                capture_output=True,
                text=True,
                check=True,
                timeout=15,
            )
            context = result.stdout.strip()
            return (
                "orbstack"
                if context == "orbstack"
                else "colima"
                if context.startswith("colima")
                else "docker"
            )

        def arguments(self, preserve_environment=False):
            prefix = []
            if self.sudo:
                prefix = [
                    "sudo",
                    "-n",
                    (
                        "--preserve-env"
                        if preserve_environment
                        else "--preserve-env=HTTPS_PROXY,HTTP_PROXY,NO_PROXY,PODMAN_COMPOSE_PROVIDER,DOCKER_CONTEXT,DOCKER_HOST,DOCKER_CONFIG,DOCKER_DEFAULT_PLATFORM,DOCKER_TLS_VERIFY,DOCKER_CERT_PATH"
                    ),
                ]
            return (
                prefix
                + [self.name]
                + (["--remote=false"] if self.name == "podman" else [])
            )

        def inspect_image(
            self, process, reference, platform=None, preserve_environment=False
        ):
            """Select a platform only when supported; callers still verify the returned architecture."""
            command = self.arguments(preserve_environment)
            key = (
                *command,
                os.environ.get("DOCKER_CONTEXT"),
                os.environ.get("DOCKER_HOST"),
            )
            if key not in self._inspect_capabilities:
                self._inspect_capabilities[key] = "--platform" in process.command(
                    command + ["image", "inspect", "--help"]
                )
            selection = (
                ["--platform", platform]
                if platform and self._inspect_capabilities[key]
                else []
            )
            return json.loads(
                process.command(command + ["image", "inspect", *selection, reference])
            )[0]

    def __init__(self, context):
        super().__init__(context)
        self.engine = self.Engine()

    @staticmethod
    def document(path):
        import yaml

        class ComposeLoader(yaml.SafeLoader):
            pass

        for tag in ("!reset", "!override"):
            ComposeLoader.add_constructor(
                tag,
                lambda loader, node: (
                    loader.construct_mapping(node)
                    if isinstance(node, yaml.MappingNode)
                    else (
                        loader.construct_sequence(node)
                        if isinstance(node, yaml.SequenceNode)
                        else loader.construct_scalar(node)
                    )
                ),
            )
        return yaml.load(path.read_text(), Loader=ComposeLoader)

    def prefix(self, project=None, files=None):
        command = os.environ.get("MARKETPULSE_COMPOSE_COMMAND")
        prefix = (
            shlex.split(command)
            if command
            else self.engine.arguments(preserve_environment=True) + ["compose"]
        )
        plan = self.context.config["deployment"]
        return prefix + [
            "--project-name",
            project or plan["project"],
            *[
                item
                for path in (
                    files
                    or [
                        f"deploy/{component}/docker-compose.yaml"
                        for component in plan["compose"]
                    ]
                )
                for item in ("-f", str(path))
            ],
        ]

    @property
    def services(self):
        return tuple(
            name
            for component in self.context.config["deployment"]["compose"]
            for name, service in self.document(
                self.context.root / f"deploy/{component}/docker-compose.yaml"
            )["services"].items()
            if not service.get("profiles")
        )

    def build_image(self, image, dockerfile, context, arguments, base_images=None):
        from util.images import E2EImagesDefinitions

        E2EImagesDefinitions.ensure_local(
            self, base_images if base_images is not None else list(arguments.values())
        )
        command = self.engine.arguments(preserve_environment=True) + [
            "build",
            "--network=host",
            "--platform",
            E2EImagesDefinitions.platform,
            "--tag",
            image,
            "--file",
            str(dockerfile),
        ]
        for key, value in arguments.items():
            command += ["--build-arg", f"{key}={value}"]
        for key in ("HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "BUILD_PYPI_INDEX_URL"):
            if os.environ.get(key):
                command += ["--build-arg", f"{key}={os.environ[key]}"]
        self.command(command + [str(context)])

    def deploy(self):
        from util.images import E2EImagesDefinitions

        self.context.evidence(
            "container-runtime.json", json.dumps({"runtime": self.engine.detect()})
        )
        E2EImagesDefinitions.ensure_local(
            self,
            [
                os.environ[key]
                for key in self.context.config["deployment"]["image_keys"]
            ],
        )
        command = self.prefix() + ["up", "-d", "--no-build", "--pull", "never"]
        self.command(command)
        self.wait_until_ready()

    def wait_until_ready(self, services=None):
        deadline = time.monotonic() + self.context.timeout_seconds
        pending = set(self.services if services is None else services)
        containers = {}
        while pending and time.monotonic() < deadline:
            for service in tuple(pending):
                try:
                    container_id = self.command(
                        self.prefix() + ["ps", "--all", "-q", service]
                    ).strip()
                    if not container_id:
                        continue
                    containers[service] = container_id
                    document = json.loads(
                        self.command(
                            self.engine.arguments() + ["inspect", container_id]
                        )
                    )[0]
                    state = document["State"]
                    status = str(state.get("Status", "")).lower()
                    health = str((state.get("Health") or {}).get("Status", "")).lower()
                    if status in {"exited", "dead"}:
                        evidence = self.startup_log(service, container_id)
                        raise AssertionError(
                            f"{service} stopped before becoming ready; inspect {evidence.name}"
                        )
                    if status == "running" and health in {"", "healthy"}:
                        pending.remove(service)
                except (json.JSONDecodeError, KeyError, RuntimeError):
                    if time.monotonic() >= deadline:
                        raise
            if pending:
                time.sleep(1)
        if pending:
            for service in sorted(pending & containers.keys()):
                self.startup_log(service, containers[service])
            raise TimeoutError(
                "containers did not become ready: " + ", ".join(sorted(pending))
            )

    def startup_log(self, service, container_id):
        output = self.command(
            self.engine.arguments() + ["logs", "--tail", "120", container_id],
            allow_exit_codes=(0, 1),
            include_stderr=True,
        )
        return self.context.evidence(service + "-startup.log", output)

    def verify_environment(self):
        from urllib.parse import urlsplit

        database = self.context.config["deployment"]["database"]
        identifier = self.command(
            self.prefix() + ["ps", "-q", database["service"]]
        ).strip()
        if not identifier:
            raise RuntimeError("reuse requires the owned database container")
        document = json.loads(
            self.command(self.engine.arguments() + ["inspect", identifier])
        )[0]
        labels = document["Config"].get("Labels", {})
        if (
            labels.get("com.docker.compose.project")
            != self.context.config["deployment"]["project"]
        ):
            raise RuntimeError("database container is outside this case")
        target = urlsplit(self.context.secret("database_url_env"))
        bindings = document["NetworkSettings"]["Ports"].get("5432/tcp", [])
        if not any(int(binding["HostPort"]) == target.port for binding in bindings):
            raise RuntimeError(
                "database URL does not target this case's published container"
            )

    def migrate(self, script):
        database = self.context.config["deployment"]["database"]
        self.command(
            self.prefix()
            + [
                "exec",
                "-T",
                database["service"],
                "psql",
                "-U",
                database["username"],
                "-d",
                database["database"],
                "-v",
                "ON_ERROR_STOP=1",
                "--no-psqlrc",
                "--quiet",
            ],
            input_text=script,
        )

    def restart(self, service):
        if service not in self.services:
            raise ValueError("refusing to restart a service outside the owned case")
        self.command(self.prefix() + ["restart", service])
        self.wait_until_ready((service,))

    def cleanup(self):
        E2EDockerCleaner(self.context).cleanup()


class E2EDockerCleaner(E2EDockerDeployer):
    def cleanup(self):
        project = self.context.config["deployment"]["project"]
        prefix = self.engine.arguments()
        identifiers = self.command(
            prefix
            + ["ps", "-aq", "--filter", "label=com.docker.compose.project=" + project]
        ).splitlines()
        for identifier in identifiers:
            document = json.loads(self.command(prefix + ["inspect", identifier]))[0]
            if (
                document["Config"].get("Labels", {}).get("com.docker.compose.project")
                != project
            ):
                raise RuntimeError("refusing to remove a container outside the case")
        if identifiers:
            self.command(prefix + ["rm", "--force", "--volumes", *identifiers])
        for kind in ("volume", "network"):
            resources = self.command(
                prefix
                + [
                    kind,
                    "ls",
                    "-q",
                    "--filter",
                    "label=com.docker.compose.project=" + project,
                ]
            ).splitlines()
            for identifier in resources:
                document = json.loads(
                    self.command(prefix + [kind, "inspect", identifier])
                )[0]
                if (
                    document.get("Labels", {}).get("com.docker.compose.project")
                    != project
                ):
                    raise RuntimeError("refusing to remove a resource outside the case")
                self.command(prefix + [kind, "rm", identifier])
