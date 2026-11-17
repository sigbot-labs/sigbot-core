"""E2E adapter for the application's explicit migration command."""

from pathlib import Path
import hashlib
import json
import os
import subprocess


class MigrationFixture:
    binary_hashes = {}

    def __init__(self, directory, provider, sqlite_url=None, context=None):
        self.directory = Path(directory)
        self.provider = provider
        self.sqlite_url = sqlite_url
        self.context = context
        self.repository = Path(__file__).resolve().parents[4]

    def command(self, render=False, extensions=False):
        binary = Path(
            os.environ.get(
                "MARKETPULSE_SIGBOT_BINARY",
                self.repository
                / "target/debug"
                / ("sigbot.exe" if os.name == "nt" else "sigbot"),
            )
        )
        from util.process import E2EProcessHelper

        inputs = E2EProcessHelper.compiler_inputs(self.repository, binary)
        stale = (
            not binary.is_file()
            or inputs is None
            or any(
                not path.is_file() or path.stat().st_mtime > binary.stat().st_mtime
                for path in inputs
            )
        )
        if stale:
            if self.context is not None and self.context.skip_build:
                raise RuntimeError(
                    "native migration command is missing or stale; build sigbot-cmd first"
                )
            target = self.repository / "target"
            size = (
                sum(path.stat().st_size for path in target.rglob("*") if path.is_file())
                if target.exists()
                else 0
            )
            if size > 20 * 1024**3:
                subprocess.run(["cargo", "clean"], cwd=self.repository, check=True)
            subprocess.run(
                ["cargo", "build", "--offline", "-p", "sigbot-cmd", "--bin", "sigbot"],
                cwd=self.repository,
                env={
                    **os.environ,
                    "CARGO_BUILD_JOBS": "1",
                    "CARGO_PROFILE_DEV_DEBUG": "0",
                    "CARGO_INCREMENTAL": "0",
                },
                check=True,
                timeout=(
                    self.context.build_timeout_seconds
                    if self.context is not None
                    else 7200
                ),
            )
        return [
            str(binary),
            "migrate",
            "--config",
            str(self.repository / "etc/sigbot.yaml"),
            "--directory",
            str(self.directory),
            "--provider",
            self.provider,
            *(["--render"] if render else []),
            *(["--extensions"] if extensions else []),
        ]

    def execute(self, render=False, database_url=None, extensions=False, use_ssl=False):
        environment = dict(os.environ)
        if self.provider == "sqlite":
            path = Path(self.sqlite_url)
            if path.name != "sqlite.db":
                raise ValueError(
                    "SQLite fixture must use the configured sqlite.db filename"
                )
            environment["SIGBOT__STORAGE__SQLITE__DIR"] = str(path.parent)
        if database_url:
            environment["SIGBOT__STORAGE__POSTGRES__URL"] = database_url
            environment["SIGBOT__STORAGE__POSTGRES__USE_SSL"] = str(use_ssl).lower()
        command = self.command(render, extensions)
        if self.context is not None:
            binary = Path(command[0])
            identity = (binary, binary.stat().st_mtime_ns, binary.stat().st_size)
            if identity not in self.binary_hashes:
                with binary.open("rb") as stream:
                    self.binary_hashes[identity] = hashlib.file_digest(
                        stream, "sha256"
                    ).hexdigest()
            self.context.evidence(
                f"migration-{self.provider}-{'render' if render else 'apply'}.json",
                json.dumps(
                    {"command": command, "binary_sha256": self.binary_hashes[identity]},
                    indent=2,
                ),
            )
        result = subprocess.run(
            command,
            env=environment,
            capture_output=True,
            text=True,
            timeout=120,
        )
        if result.returncode:
            raise ValueError(result.stderr.strip())
        return result.stdout

    def postgres_script(self):
        return self.execute(render=True)

    def run(self, render):
        return self.execute(render=render)
