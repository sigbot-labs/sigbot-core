"""Timestamped evidence, secret redaction and bounded report retention."""

import json
import os
import tarfile
import time
from datetime import datetime, timezone


class E2EReportHelper:
    @staticmethod
    def create(root):
        reports = root / "reports"
        reports.mkdir(parents=True, exist_ok=True)
        while True:
            target = reports / datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
            try:
                target.mkdir(mode=0o700)
                (target / ".running").touch()
                return target
            except FileExistsError:
                time.sleep(0.1)

    @staticmethod
    def redact(value, context):
        for name, secret in os.environ.items():
            if secret and any(
                word in name.upper()
                for word in ("TOKEN", "PASSWORD", "SECRET", "KEY", "DATABASE_URL")
            ):
                value = value.replace(secret, "[REDACTED]")
        return value

    @classmethod
    def finalize(cls, context, results, keep=10):
        root = context.report_root
        lines = [
            "# Marketpulse verification",
            "",
            f"Run: `{context.run_id}`",
            "",
            "Only executed scenarios count as evidence.",
            "",
            "| Scenario | Round | Status |",
            "| --- | --- | --- |",
        ]
        for result in results:
            scenario = result["scenario"]
            number = result.get("round", "-")
            lines.append(f"| {scenario} | {number} | {result['status']} |")
            directory = root / scenario
            directory.mkdir(parents=True, exist_ok=True)
            detail = json.dumps(result, indent=2, ensure_ascii=False)
            (directory / f"round-{number}.md").write_text(
                cls.redact(f"# {scenario}\n\n```json\n{detail}\n```\n", context)
            )
        (root / "summary.md").write_text("\n".join(lines) + "\n")
        (root / "results.json").write_text(
            cls.redact(json.dumps(results, indent=2, ensure_ascii=False), context)
        )
        (root / ".running").unlink(missing_ok=True)
        cls.archive(root.parent, keep)

    @staticmethod
    def archive(reports, keep):
        if keep < 1:
            raise ValueError("report retention must be positive")
        completed = sorted(
            p
            for p in reports.iterdir()
            if p.is_dir() and p.name.isdigit() and not (p / ".running").exists()
        )
        for directory in completed[:-keep]:
            import shutil

            from util.process import E2EProcessHelper

            # Acceptance environments outlive their runner. Retain their ownership records.
            active = False
            for manifest in directory.glob("**/runtime/processes.json"):
                for record in json.loads(manifest.read_text()):
                    if record.get("backend"):
                        active = True  # Keep workload ownership until explicit cleanup removes the manifest.
                        continue
                    identity = E2EProcessHelper.identity(record["pid"])
                    if identity and identity[1] == record["start_ticks"]:
                        active = True
            if active:
                continue

            archive = reports / "archive"
            archive.mkdir(mode=0o700, exist_ok=True)
            target = archive / (directory.name + ".tar.gz")
            temporary = target.with_suffix(".tmp")
            with tarfile.open(temporary, "w:gz") as stream:
                stream.add(
                    directory,
                    arcname=directory.name,
                    filter=E2EReportHelper.public_artifact,
                )
            temporary.chmod(0o600)
            temporary.replace(target)
            shutil.rmtree(directory)

    @staticmethod
    def public_artifact(member):
        if member.name.endswith(
            (".env", ".key", ".sqlite", ".sqlite-wal", ".sqlite-shm")
        ):
            return None
        return member
