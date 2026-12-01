"""Case-owned CA and server certificates; no system trust-store or TLS bypass changes."""

import subprocess
import tempfile
from pathlib import Path


class CaseTls:
    @staticmethod
    def generate(directory, hostname, subject_alt_names, prefix, key_mode=0o600):
        directory.mkdir(mode=0o755, parents=True, exist_ok=True)
        directory.chmod(0o755)
        with tempfile.TemporaryDirectory(dir=directory) as temporary:
            stage = Path(temporary)
            commands = [
                [
                    "openssl",
                    "req",
                    "-x509",
                    "-newkey",
                    "rsa:2048",
                    "-nodes",
                    "-days",
                    "2",
                    "-subj",
                    f"/CN={hostname} E2E CA",
                    "-addext",
                    "basicConstraints=critical,CA:TRUE",
                    "-addext",
                    "keyUsage=critical,keyCertSign,cRLSign",
                    "-keyout",
                    str(stage / "ca.key"),
                    "-out",
                    str(stage / "ca.crt"),
                ],
                [
                    "openssl",
                    "req",
                    "-new",
                    "-newkey",
                    "rsa:2048",
                    "-nodes",
                    "-subj",
                    f"/CN={hostname}",
                    "-keyout",
                    str(stage / "server.key"),
                    "-out",
                    str(stage / "server.csr"),
                ],
            ]
            for command in commands:
                subprocess.run(command, capture_output=True, check=True, timeout=30)
            extensions = stage / "extensions.conf"
            extensions.write_text(
                "basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\nsubjectAltName="
                + subject_alt_names
                + "\n"
            )
            subprocess.run(
                [
                    "openssl",
                    "x509",
                    "-req",
                    "-in",
                    str(stage / "server.csr"),
                    "-CA",
                    str(stage / "ca.crt"),
                    "-CAkey",
                    str(stage / "ca.key"),
                    "-CAcreateserial",
                    "-days",
                    "2",
                    "-extfile",
                    str(extensions),
                    "-out",
                    str(stage / "server.crt"),
                ],
                capture_output=True,
                check=True,
                timeout=30,
            )
            (stage / "server.crt").write_bytes(
                (stage / "server.crt").read_bytes() + (stage / "ca.crt").read_bytes()
            )
            for source, target, mode in (
                ("server.key", prefix + ".key", key_mode),
                ("server.crt", prefix + ".crt", 0o444),
                ("ca.crt", "ca.crt", 0o444),
            ):
                path = stage / source
                path.chmod(mode)
                path.replace(directory / target)
