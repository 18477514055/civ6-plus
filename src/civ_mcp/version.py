"""Version and git metadata — computed once at import time."""

import importlib.metadata
import subprocess
from pathlib import Path


def _get_version() -> str:
    # A source checkout may be testing a newer release than the installed wheel.
    pyproject = Path(__file__).resolve().parent.parent.parent / "pyproject.toml"
    if pyproject.parent / 'src' == Path(__file__).resolve().parents[1] and pyproject.is_file():
        # pyproject.toml is UTF-8; Windows Chinese locales otherwise default
        # to GBK and prevent the MCP server from importing at all.
        for line in pyproject.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("version =") or line.strip().startswith(
                "version="
            ):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    try:
        return importlib.metadata.version("civ6-plus")
    except importlib.metadata.PackageNotFoundError:
        return "0.0.0-dev"


def _get_git_sha() -> str:
    if not (Path(__file__).resolve().parents[2]/'.git').exists():
        return ''
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], cwd=Path(__file__).resolve().parents[2],
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
    except Exception:
        return ""


def _get_git_describe() -> str:
    """Full version descriptor: tag + commits-since-tag + SHA + dirty flag.

    Example: ``v1.0.4-3-g2630adb-dirty``
    Falls back to short SHA if no tags exist, or empty string.
    """
    if not (Path(__file__).resolve().parents[2]/'.git').exists():
        return ''
    try:
        return subprocess.check_output(
            ["git", "describe", "--tags", "--always", "--dirty"], cwd=Path(__file__).resolve().parents[2],
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
    except Exception:
        return ""


VERSION = _get_version()
GIT_SHA = _get_git_sha()
GIT_DESCRIBE = _get_git_describe()
