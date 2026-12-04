"""Exercise dirty-chart promotion using real Helm archives."""

import shutil
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path

import yaml


@unittest.skipUnless(shutil.which("helm"), "Helm is required for chart packaging")
class ChartPackagerTests(unittest.TestCase):
    root = Path(__file__).resolve().parents[2]

    def test_promotion_changes_only_release_metadata_and_product_image_versions(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            chart = root / "source"
            (chart / "templates").mkdir(parents=True)
            metadata = {"apiVersion": "v2", "name": "sigbot-core-charts", "version": "1.0.0"}
            (chart / "Chart.yaml").write_text(yaml.safe_dump(metadata))
            values = {"nameOverride": "sigbot", "sigbot": {
                "image": {"repository": "sigbot-core", "tag": "old", "digest": "sha256:old"},
                "web": {"image": {"repository": "sigbot-core-web", "tag": "old", "digest": ""}},
            }, "authguard": {"image": {"tag": "2.3.2"}}}
            (chart / "values.yaml").write_text(yaml.safe_dump(values))
            template = "kind: ConfigMap\napiVersion: v1\nmetadata:\n  name: sigbot\n"
            (chart / "templates/config.yaml").write_text(template)
            dirty_version, dirty_tag = "1.0.0-dirty.pr42.g12345678", "dirty-pr42-12345678"
            subprocess.run([
                "python3", str(self.root / "build/helm.py"), "--chart", str(chart),
                "--destination", str(root / "dirty"), "--version", dirty_version,
                "--app-version", dirty_tag,
            ], check=True, capture_output=True)
            with tarfile.open(root / "dirty" / f"sigbot-core-charts-{dirty_version}.tgz") as archive:
                archive.extractall(root / "tested", filter="data")
            tested = root / "tested/sigbot-core-charts"
            dirty_values = yaml.safe_load((tested / "values.yaml").read_text())
            self.assertEqual(dirty_values["sigbot"]["image"]["tag"], dirty_tag)
            subprocess.run([
                "python3", str(self.root / "build/helm.py"), "--chart", str(tested),
                "--destination", str(root / "formal"), "--version", "1.2.3",
            ], check=True, capture_output=True)
            with tarfile.open(root / "formal/sigbot-core-charts-1.2.3.tgz") as archive:
                final_chart = yaml.safe_load(archive.extractfile("sigbot-core-charts/Chart.yaml"))
                final_values = yaml.safe_load(archive.extractfile("sigbot-core-charts/values.yaml"))
                self.assertEqual(archive.extractfile("sigbot-core-charts/templates/config.yaml").read().decode(), template)
            self.assertEqual(final_chart["version"], "1.2.3")
            self.assertEqual(final_chart["appVersion"], "1.2.3")
            for image in (values["sigbot"]["image"], values["sigbot"]["web"]["image"]):
                image.update(tag="1.2.3", digest="")
            self.assertEqual(final_values, values)
            self.assertEqual(yaml.safe_load((chart / "values.yaml").read_text())["sigbot"]["image"]["tag"], "old")
