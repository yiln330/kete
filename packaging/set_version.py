"""Stamp KETE_VERSION into app/__init__.py during CI builds."""
from __future__ import annotations

import os
from pathlib import Path

version = (os.environ.get("KETE_VERSION") or "1.2.0").strip().lstrip("v")
Path("app/__init__.py").write_text(
    f'"""Kete: self-hosted New Zealand rental search."""\n\n__version__ = "{version}"\n',
    encoding="utf-8",
)
print(f"Stamped app/__init__.py with __version__ = {version!r}")
