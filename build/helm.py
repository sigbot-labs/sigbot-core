"""Package a release chart with the coordinated platform image version."""

import argparse
import shutil
import subprocess
import tempfile
from pathlib import Path

import yaml


class ChartPackager:
    @classmethod
    def main(cls):
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("--chart", type=Path, required=True)
        parser.add_argument("--destination", type=Path, required=True)
        parser.add_argument("--version", required=True)
        args = parser.parse_args()
        args.destination.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="sigbot-chart-") as temporary:
            chart = Path(temporary) / args.chart.name
            shutil.copytree(args.chart, chart)
            path = chart / "values.yaml"
            values = yaml.safe_load(path.read_text())
            values["sigbot"]["image"]["tag"] = args.version
            values["sigbot"]["web"]["image"]["tag"] = args.version
            path.write_text(yaml.safe_dump(values, sort_keys=False))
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
                    args.version,
                ],
                check=True,
            )


if __name__ == "__main__":
    ChartPackager.main()
