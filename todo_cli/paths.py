"""Platform-aware default paths for the todo database."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Mapping

APP_DIRECTORY = "todo-cli"
DATABASE_FILENAME = "todo.db"
DB_ENV_VAR = "TODO_DB"


def resolve_default_db_path(
    *,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
    platform: str | None = None,
) -> Path:
    """Return the configured database path.

    ``TODO_DB`` takes precedence.  Otherwise the path follows platform norms:
    XDG data home on Linux, Application Support on macOS, and Local AppData on
    Windows.
    """

    environment = os.environ if env is None else env
    override = environment.get(DB_ENV_VAR, "").strip()
    if override:
        return Path(override).expanduser()

    home_dir = Path.home() if home is None else Path(home)
    current_platform = sys.platform if platform is None else platform
    if current_platform.startswith("win"):
        base = Path(environment.get("LOCALAPPDATA", home_dir / "AppData" / "Local"))
    elif current_platform == "darwin":
        base = home_dir / "Library" / "Application Support"
    else:
        xdg = environment.get("XDG_DATA_HOME", "").strip()
        base = Path(xdg) if xdg else home_dir / ".local" / "share"
    return base / APP_DIRECTORY / DATABASE_FILENAME
