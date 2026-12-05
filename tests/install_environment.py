"""Offline package index for installer integration tests, using installed PyYAML."""
import contextlib
from importlib.metadata import version
import os
from pathlib import Path
import tempfile
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile

import yaml


@contextlib.contextmanager
def offline_packages():
    with tempfile.TemporaryDirectory(prefix="gm-offline-packages-") as tmp:
        base = Path(tmp)
        current = version("PyYAML")
        info = f"pyyaml-{current}.dist-info"
        wheel = base / f"pyyaml-{current}-py3-none-any.whl"
        # PyYAML ships a pure Python implementation when its C extension is absent.
        with ZipFile(wheel, "w", compression=ZIP_DEFLATED) as archive:
            for file in Path(yaml.__file__).parent.glob("*.py"):
                archive.write(file, f"yaml/{file.name}")
            archive.writestr(f"{info}/METADATA", f"Metadata-Version: 2.1\nName: PyYAML\nVersion: {current}\n")
            archive.writestr(f"{info}/WHEEL", "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n")
            record = f"{info}/RECORD"
            archive.writestr(record, "\n".join(f"{f},," for f in [*archive.namelist(), record]) + "\n")
        env = {"UV_CACHE_DIR": str(base / "cache"), "UV_OFFLINE": "1", "PIP_NO_INDEX": "1",
               "UV_FIND_LINKS": base.as_uri(), "PIP_FIND_LINKS": base.as_uri(),
               "PIP_DISABLE_PIP_VERSION_CHECK": "1"}
        with patch.dict(os.environ, env):
            yield
