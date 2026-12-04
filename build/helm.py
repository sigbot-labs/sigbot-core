"""Package a release chart with the coordinated platform image version."""

import argparse
import shutil
import subprocess
import tempfile
from pathlib import Path

import yaml


class ChartPackager:
    @staticmethod
    def coordinate(chart, version):
        path = chart / "values.yaml"
        values = yaml.safe_load(path.read_text())
        for image in (values["sigbot"]["image"], values["sigbot"]["web"]["image"]):
            image["tag"] = version
            image["digest"] = ""
        path.write_text(yaml.safe_dump(values, sort_keys=False))

    @classmethod
    def main(cls):
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("--chart", type=Path, required=True)
        parser.add_argument("--destination", type=Path, required=True)
        parser.add_argument("--version", required=True)
        parser.add_argument("--app-version")
        args = parser.parse_args()
        args.destination.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="sigbot-chart-") as temporary:
            chart = Path(temporary) / args.chart.name
            shutil.copytree(args.chart, chart)
            app_version = args.app_version or args.version
            cls.coordinate(chart, app_version)
            subprocess.run(
                [
                    "helm",
                    "package",
                    str(chart),
                    "--destination",
                    str(args.destination),
                    "--version",
                    args.version,
                    "--app-version",
                    app_version,
                ],
                check=True,
            )


if __name__ == "__main__":
    ChartPackager.main()
