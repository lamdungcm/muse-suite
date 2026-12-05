import os
import sys
from pathlib import Path


def bundle_root() -> Path:
    """Return the directory containing bundled code, static assets, and vendor/."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    return Path(__file__).resolve().parents[1]


def suite_root() -> Path:
    """Return the Muse Suite installation root when frozen, or project root in dev."""
    env_root = os.environ.get("MUSE_SUITE_ROOT", "").strip()
    if env_root:
        return Path(env_root).resolve()
    if getattr(sys, "frozen", False):
        cur = Path(sys.executable).resolve().parent
        for candidate in (cur, *cur.parents):
            if (candidate / "suite_config.json").is_file() or (candidate / "data").is_dir():
                return candidate
        return cur
    return Path(__file__).resolve().parents[1]


def default_data_dir() -> Path:
    """Resolve persistent data directory for muse-http (SQLite, secret.key, bin/mihomo.exe)."""
    env_dir = os.environ.get("MUSE_DATA_DIR", "").strip()
    if env_dir:
        return Path(env_dir)
    if getattr(sys, "frozen", False):
        return suite_root() / "data" / "muse-http"
    return bundle_root() / "data"
