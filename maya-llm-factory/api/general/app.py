from __future__ import annotations

import os
from pathlib import Path

from api.common.app_factory import create_app
from api.common.config import load_service_config

ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = Path(os.getenv("MAYA_CONFIG_PATH", ROOT / "configs/general.yaml"))
cfg = load_service_config(CONFIG_PATH, root_dir=ROOT)
app = create_app(cfg)
