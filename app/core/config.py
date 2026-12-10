from pathlib import Path
import os
ROOT_DIR = Path(__file__).resolve().parents[2]
STATE_DIR = ROOT_DIR / "state"
DB_PATH = Path(os.getenv("ITV_DB_PATH", str(STATE_DIR / "production.sqlite3")))
PROJECT_FILE = ROOT_DIR / "config" / "project.json"
SEASON_FILE = ROOT_DIR / "manifests" / "season_01.json"
EPISODE_MANIFEST_DIR = ROOT_DIR / "manifests"
