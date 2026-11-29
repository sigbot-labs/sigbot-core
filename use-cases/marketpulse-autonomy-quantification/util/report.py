"""Timestamped evidence, secret redaction and bounded report retention."""

import json
import os
import tarfile
import time
from datetime import datetime, timedelta, timezone
from html import escape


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
        started = datetime.strptime(root.name, "%Y%m%d%H%M%S").replace(
            tzinfo=timezone.utc
        )
        timestamp = (
            f"Report directory is the run start: {started.isoformat()} "
            f"(UTC+08:00: {started.astimezone(timezone(timedelta(hours=8))).isoformat()})."
        )
        lines = [
            "# Marketpulse verification",
            "",
            f"Run: `{context.run_id}`",
            "",
            timestamp,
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
        if cls.screenshot_gallery(root, timestamp):
            lines.extend(["", "[Unified UI screenshots](ui-screenshots.html)"])
        (root / "summary.md").write_text("\n".join(lines) + "\n")
        (root / "results.json").write_text(
            cls.redact(json.dumps(results, indent=2, ensure_ascii=False), context)
        )
        (root / ".running").unlink(missing_ok=True)
        cls.archive(root.parent, keep)

    @staticmethod
    def screenshot_gallery(root, timestamp):
        screenshots = sorted((root / "web").glob("*.png"))
        if not screenshots:
            return False
        cards = []
        for path in screenshots:
            href = escape(path.relative_to(root).as_posix(), quote=True)
            label = escape(path.stem)
            cards.append(
                f'<a href="{href}"><img loading="lazy" src="{href}" alt="{label}">'
                f"<span>{label}</span></a>"
            )
        (root / "ui-screenshots.html").write_text(
            '<!doctype html><html lang="en"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            "<title>Sigbot + Authguard · UI captures</title><style>"
            "body{margin:0;padding:32px;background:#080f1e;color:#e5eefc;"
            "font:14px system-ui}h1{font-size:26px}p{color:#90a5c3}"
            "main{display:grid;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));gap:20px}"
            "a{color:#8cdef0;background:#101c31;border:1px solid #263b59;"
            "border-radius:10px;overflow:hidden;text-decoration:none}"
            "img{width:100%;height:260px;object-fit:cover;object-position:top;display:block}"
            "span{display:block;padding:14px;overflow-wrap:anywhere}</style>"
            f"<h1>Sigbot + Authguard · {len(screenshots)} real browser captures</h1>"
            f"<p>{escape(timestamp)}</p><p>One browser journey through the shared Envoy Gateway. "
            "Open an image to view its full resolution. Check summary.md for execution results.</p>"
            "<main>" + "".join(cards) + "</main></html>"
        )
        return True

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
