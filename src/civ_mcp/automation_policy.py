"""Opt-ins for legacy UI automation. No implicit restart or save management."""

import os


def auto_dismiss_popups() -> bool:
    """Allow background and incidental dismissals, not explicit dismiss_popup()."""
    return os.getenv("CIV_MCP_AUTO_DISMISS_POPUPS") == "1"


def auto_decisions() -> bool:
    """Allow legacy end-turn choices (e.g. keep cities, spy escape, Congress)."""
    return os.getenv("CIV_MCP_AUTO_DECISIONS") == "1"
