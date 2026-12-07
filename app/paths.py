from __future__ import annotations

import os
import sys
from pathlib import Path


def bundle_root() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent.parent


ROOT = bundle_root()
FIXTURES = ROOT / "fixtures"
STATIC = ROOT / "app" / "static"


def data_dir() -> Path:
    configured = os.environ.get("KETE_DATA_DIR")
    if configured:
        path = Path(configured)
    else:
        database = os.environ.get("DATABASE_URL", "")
        if database.startswith("sqlite:///"):
            db_path = database.replace("sqlite:///", "", 1)
            if db_path.startswith("/"):
                path = Path(db_path).parent
            else:
                path = ROOT / "data"
        else:
            path = ROOT / "data"
    path.mkdir(parents=True, exist_ok=True)
    return path
