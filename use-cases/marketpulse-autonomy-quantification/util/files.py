"""Atomic publication of generated case files, including read-only mounts."""

import os
from pathlib import Path
import tempfile


class E2EFileHelper:
    @staticmethod
    def write(path, content, mode=0o600):
        descriptor, temporary = tempfile.mkstemp(
            dir=path.parent, prefix="." + path.name
        )
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(content)
                os.fchmod(stream.fileno(), mode)
            os.replace(temporary, path)
        finally:
            Path(temporary).unlink(missing_ok=True)
