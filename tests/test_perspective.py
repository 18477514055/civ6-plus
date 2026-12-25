"""v3.0.0 tool grouping and single-player safety tests (replacing old runtime perspective lock)."""
import asyncio
from unittest.mock import Mock

import pytest
from civ_mcp import preferences as prefs, server, tool_groups
from civ_mcp.plus import civ6_mcp as plus


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setenv('CIV6PLUS_SETTINGS', str(tmp_path / 'settings.json'))
    monkeypatch.setattr(plus.API, 'data', tmp_path)


def test_tools_are_tagged_into_four_groups_and_no_ai_play_mode():
    tools = asyncio.run(server.mcp.list_tools())
    names = {t.name for t in tools}
    assert 'ai_play_mode' not in names
    prefixes = tuple(tool_groups.GROUP_LABELS.values())
    for item in tools:
        assert (item.description or '').startswith(prefixes), f'{item.name} missing group prefix'
    grouped = tool_groups.summarize_groups(names)
    assert len(grouped['advisor']) >= 16
    assert len(grouped['omniscient']) == 6
    assert len(grouped['cheat']) == 8


def test_settings_has_no_perspective_and_survives_corrupt_file():
    prefs.config_path().write_text('{', encoding='utf8')
    cfg = prefs.settings()
    assert 'perspective' not in cfg and cfg['search'] == 'keyword'
    prefs.configure(search='cloud')
    assert prefs.settings()['search'] == 'cloud'


def test_lab_and_omniscient_only_guard_single_player(monkeypatch):
    # Multiplayer is still rejected by require_lab
    monkeypatch.setattr(
        plus.API, 'session',
        lambda: {'phase': 'PLAYER_TURN', 'hotseat': False, 'human': True, 'multiplayer': True, 'turn': 5},
    )
    with pytest.raises(ValueError):
        plus.API.require_lab()
    # Normal single-player human turn is allowed without needing lab=true at T1
    monkeypatch.setattr(
        plus.API, 'session',
        lambda: {'phase': 'PLAYER_TURN', 'hotseat': False, 'human': True, 'multiplayer': False, 'turn': 5, 'boot': 'a' * 24, 'run': '0'},
    )
    s = plus.API.require_lab()
    assert s['turn'] == 5
