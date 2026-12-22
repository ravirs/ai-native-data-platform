"""Paths. Set GDP_DATA to keep data somewhere other than ./data."""
import os
from pathlib import Path

ROOT = Path(os.environ.get("GDP_ROOT", Path(__file__).resolve().parent.parent))
DATA = Path(os.environ.get("GDP_DATA", ROOT / "data"))
RAW = DATA / "raw"
RELEASES = DATA / "releases"
CURRENT = DATA / "current"
AUDIT_DB = DATA / "audit.sqlite"
CATALOG_DB = DATA / "catalog.sqlite"
TOKENS = DATA / "tokens.json"
WAREHOUSE = ROOT / "warehouse"
POLICY = ROOT / "policies" / "access.yml"
SCHEMA = "main_marts"
