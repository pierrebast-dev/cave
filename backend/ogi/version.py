"""Runtime version of the installed ``ogi`` package."""
from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version


def get_runtime_ogi_version() -> str:
    try:
        return version("ogi")
    except PackageNotFoundError:
        return "0.0.0"
