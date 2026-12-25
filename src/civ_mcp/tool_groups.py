"""Tool grouping tags for civ6 plus (v3.0.0).

Groups are purely organizational metadata and description prefixes so MCP hosts
and tool-gate plugins can load/toggle groups on demand without runtime locks:
- [玩家]  Normal single-player play, observation, and snapshots
- [顾问]  Real-time + offline-fallback strategy advisors
- [全知]  Omniscient inspection, logs, and replay diagnostics
- [作弊]  Single-player lab sandbox grants, scenarios, and raw Lua
"""
from __future__ import annotations

from collections import defaultdict
from typing import Iterable

OMNISCIENT_TOOLS = frozenset({
    'get_omniscient_map',
    'civ6_log_tail',
    'get_active_mods',
    'get_grand_campaign_state',
    'get_civilization_performance',
    'plan_unlocks',
})

CHEAT_TOOLS = frozenset({
    'lab_catalog',
    'lab_prepare',
    'lab_apply',
    'lab_receipt',
    'lab_advance',
    'lab_scenario',
    'resume_test_run',
    'run_lua',
})

GROUP_LABELS = {
    'player': '[玩家]',
    'advisor': '[顾问]',
    'omniscient': '[全知]',
    'cheat': '[作弊]',
}


def group_of(tool_name: str) -> str:
    if tool_name in CHEAT_TOOLS or tool_name.startswith('lab_'):
        return 'cheat'
    if tool_name in OMNISCIENT_TOOLS:
        return 'omniscient'
    if tool_name.startswith('advisor_'):
        return 'advisor'
    return 'player'


def tag_description(tool_name: str, description: str | None) -> str:
    prefix = GROUP_LABELS[group_of(tool_name)]
    text = (description or '').strip()
    if text.startswith(tuple(GROUP_LABELS.values())):
        return text
    return f'{prefix} {text}' if text else prefix


def summarize_groups(tool_names: Iterable[str]) -> dict[str, list[str]]:
    buckets: dict[str, list[str]] = defaultdict(list)
    for name in sorted(tool_names):
        buckets[group_of(name)].append(name)
    return {k: buckets.get(k, []) for k in ('player', 'advisor', 'omniscient', 'cheat')}
