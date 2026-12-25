"""Event-driven push advisor dispatcher for end_turn (v3.0.0).

Contract (aligned 2026-12-26):
- Strictly responds ONLY to engine turn-transition events & notifications
  (never scans non-event empire state — that belongs to state-driven pull tools
  such as ``advisor_turn`` and ``get_live_snapshot``).
- Runs matching real-time advisors in one pass so the model gets concrete
  recommendations right inside the ``end_turn`` report without extra round-trips.
- Enforces strict per-advisor (2.0s) and total (6.0s) budgets; any timeout or
  unbound API degrades gracefully to a 1-line pointer and NEVER breaks ``end_turn``.
"""
from __future__ import annotations

import asyncio
import re
import time
from typing import Any

from . import coach, daily


def detect_triggers(events: list[Any], notifications: list[Any]) -> dict[str, Any]:
    """Extract strictly event-driven triggers from post-turn events & notifications."""
    ev_texts = [str(getattr(e, 'message', e) or '') for e in (events or [])]
    n_types = [str(getattr(n, 'type_name', '') or '').upper() for n in (notifications or [])]
    n_msgs = [str(getattr(n, 'message', '') or '') for n in (notifications or [])]
    n_blocks = [str(getattr(n, 'blocking_type', '') or '').upper() for n in (notifications or [])]

    blob_upper = ' '.join(n_types + n_blocks + ev_texts + n_msgs).upper()
    triggers: dict[str, Any] = {}

    if any(k in blob_upper for k in ('CIVIC_COMPLETED', 'FILL_CIVIC_SLOT', 'CONSIDER_GOVERNMENT_CHANGE', 'POLICY', '市政完成', '填补政策槽')):
        triggers['policies'] = True

    need_tech = any(k in blob_upper for k in ('TECH_COMPLETED', 'ENDTURN_BLOCKING_RESEARCH', '科技完成', '选择科技'))
    need_civic = any(k in blob_upper for k in ('CIVIC_COMPLETED', 'ENDTURN_BLOCKING_CIVIC', '市政完成', '选择市政'))
    if need_tech or need_civic:
        triggers['research'] = 'both' if (need_tech and need_civic) else ('tech' if need_tech else 'civic')

    if any(k in blob_upper for k in ('GREAT_PERSON', 'CLAIM_GREAT_PERSON', '伟人')):
        triggers['great_person'] = True

    if any(k in blob_upper for k in ('GIVE_INFLUENCE_TOKEN', 'ENVOY', '使者')):
        triggers['diplomacy_envoys'] = True

    # Detect threat coordinates from THREAT events: "... at (x,y)"
    for txt in ev_texts:
        if 'THREAT' in txt.upper() or 'WAR' in txt.upper() or '宣战' in txt:
            m = re.search(r'\((\d+)\s*,\s*(\d+)\)', txt)
            if m:
                triggers['front'] = (int(m.group(1)), int(m.group(2)))
                break

    # Detect special mode / congress / era guide triggers
    guide_topics: list[str] = []
    if any(k in blob_upper for k in ('WORLD_CONGRESS', '世界议会')):
        guide_topics.append('世界议会 投票 议案')
    if any(k in blob_upper for k in ('HERO', '英雄')):
        guide_topics.append('英雄 寿命 技能 召回')
    if any(k in blob_upper for k in ('COMMEMORATION', 'ERA_COMPLETE', '时代', '着力点')):
        guide_topics.append('黄金时代 着力点 时代分')
    if guide_topics:
        triggers['guides'] = ' '.join(guide_topics[:2])

    return triggers


def _format_policies_push(res: dict[str, Any]) -> str:
    if not res.get('ok'):
        return ''
    calls = res.get('recommended_calls') or []
    assign = f" -> set_policies(assignments='{calls[0]['args']['assignments']}')" if calls else ''
    return f"  * [政策建议] {res.get('verdict', '')}{assign}"


def _format_research_push(res: dict[str, Any]) -> str:
    if not res.get('ok'):
        return ''
    parts = []
    techs = res.get('top_techs') or []
    civics = res.get('top_civics') or []
    if techs:
        t0 = techs[0]
        parts.append(f"科技首选 {t0['name']}({t0['type']}, {t0['turns']}T: {t0['reason']})")
    if civics:
        c0 = civics[0]
        parts.append(f"市政首选 {c0['name']}({c0['type']}, {c0['turns']}T: {c0['reason']})")
    for alert in (res.get('overflow_alerts') or [])[:1]:
        parts.append(f"防溢出: {alert}")
    return f"  * [科研建议] {' | '.join(parts)}" if parts else ''


def _format_gp_push(res: dict[str, Any]) -> str:
    if not res.get('ok'):
        return ''
    summary = str(res.get('summary') or '').replace('\n', ' ')[:200]
    calls = res.get('recommended_calls') or []
    hint = f" -> {calls[0]['tool']}({calls[0]['args']})" if calls else ''
    return f"  * [伟人建议] {summary}{hint}"


def _format_envoys_push(res: dict[str, Any]) -> str:
    if not res.get('ok'):
        return ''
    targets = res.get('envoy_targets') or []
    if not targets:
        return ''
    top = targets[0]
    return f"  * [使者建议] 可用 {res.get('envoys_available', 0)} 使 -> 优先 {top['name']}(player_id={top['player_id']}): {top['reason']}"


def _format_front_push(res: dict[str, Any], xy: tuple[int, int]) -> str:
    if not isinstance(res, dict):
        return ''
    to = res.get('tactical_order') or {}
    seq = to.get('sequence') or []
    warns = to.get('warnings') or []
    bits = [f"{s['phase']}:{s['advice'][:80]}" for s in seq[:2]]
    if warns:
        bits.append(warns[0][:90])
    return f"  * [战区建议@({xy[0]},{xy[1]})] {' | '.join(bits)}" if bits else ''


async def build_event_push_section(
    api: Any,
    turn_after: int,
    events: list[Any],
    notifications: list[Any],
    *,
    per_advisor_timeout: float = 2.0,
    total_budget: float = 6.0,
) -> str:
    """Run triggered event advisors within strict time budget and format concise section."""
    if api is None or getattr(api, 'app', None) is None:
        return ''
    triggers = detect_triggers(events, notifications)
    if not triggers:
        return ''

    deadline = time.monotonic() + total_budget
    lines: list[str] = []

    async def _run_bounded(label: str, fn, *args) -> Any:
        rem = deadline - time.monotonic()
        if rem <= 0.15:
            lines.append(f'  * [{label}] 预算已满，请按需直调对应顾问')
            return None
        try:
            return await asyncio.wait_for(asyncio.to_thread(fn, *args), timeout=min(per_advisor_timeout, rem))
        except Exception:
            lines.append(f'  * [{label}] 实时推送超时/不可用，请按需直调对应顾问')
            return None

    if triggers.get('policies'):
        r = await _run_bounded('政策建议', daily.run_policies, {}, api)
        if r:
            s = _format_policies_push(r)
            if s:
                lines.append(s)

    if triggers.get('research'):
        r = await _run_bounded('科研建议', daily.run_research, {'category': triggers['research']}, api)
        if r:
            s = _format_research_push(r)
            if s:
                lines.append(s)

    if triggers.get('great_person'):
        r = await _run_bounded('伟人建议', coach.run_great_person, {}, api)
        if r:
            s = _format_gp_push(r)
            if s:
                lines.append(s)

    if triggers.get('diplomacy_envoys'):
        r = await _run_bounded('使者建议', daily.run_diplomacy, {'focus': 'envoys'}, api)
        if r:
            s = _format_envoys_push(r)
            if s:
                lines.append(s)

    if 'front' in triggers:
        x, y = triggers['front']
        r = await _run_bounded('战区建议', coach.run_front, {'x': x, 'y': y, 'radius': 3}, api)
        if r:
            s = _format_front_push(r, (x, y))
            if s:
                lines.append(s)

    if triggers.get('guides'):
        rem = deadline - time.monotonic()
        if rem > 0.25:
            try:
                guides, backend = await asyncio.wait_for(
                    asyncio.to_thread(coach.match_guides, triggers['guides'], turn=int(turn_after or -1), limit=2),
                    timeout=min(per_advisor_timeout, rem),
                )
                for g in guides[:2]:
                    lines.append(f"  * [攻略:{g['id']}|{backend}] {g['title']} — {g['advice'][:140]}")
            except Exception:
                pass

    if not lines:
        return ''
    return '\n== Event Advisors ==\n' + '\n'.join(lines)
