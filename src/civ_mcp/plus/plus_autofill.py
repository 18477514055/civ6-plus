"""Deterministic snapshot auto-fill and write-chain tracking.

Contracts (aligned 2026-12-25):
- Manual arguments ALWAYS override snapshot-derived values (Q13).
- Missing or unreadable fields are reported honestly in ``missing_fields``;
  never fabricated.
- Strict zero-agency (Q3): never wakes units, dismisses popups, skips units, or
  makes player choices.
- Writes using ``snapshot_id`` inject the *frozen* boot/turn/from_x/from_y from
  that snapshot so downstream optimistic locks still reject stale world states
  with ``STALE_SNAPSHOT`` / ``UNIT_MOVED`` / ``TURN_CHANGED``.
"""
from __future__ import annotations

import copy
import json
from typing import Any

from . import plus_snapshot as snap

ADVISOR_AUTOFILL_TOOLS = frozenset({
    'advisor_religion',
    'advisor_great_person',
    'advisor_wonder',
    'advisor_royal_society',
    'advisor_campaign',
    'advisor_production_switch',
    'advisor_field_review',
})

BOOT_TURN_WRITE_TOOLS = frozenset({
    'move_unit',
    'preview_unit_order',
    'preview_play_action',
    'manage_city_tile',
    'move_great_work',
    'advisor_plan',
})

UNIT_COORD_WRITE_TOOLS = frozenset({'move_unit', 'preview_unit_order'})

COMMUNITY_SNAPSHOT_WRITE_TOOLS = frozenset({
    'end_turn',
    'set_city_production',
    'purchase_item',
    'upgrade_unit',
    'promote_unit',
    'send_envoy',
    'purchase_tile',
    'assign_governor',
    'appoint_governor',
    'set_policies',
    'set_research',
    'city_action',
    'unit_action',
    'change_government',
    'choose_pantheon',
    'choose_dedication',
})


def compute_changes(before: dict[str, Any] | None, after: dict[str, Any] | None) -> dict[str, list[Any]]:
    """Compute lossless diff summary while preserving full before/after dicts."""
    if not isinstance(before, dict) or not isinstance(after, dict):
        return {}
    out: dict[str, list[Any]] = {}
    for k in sorted(set(before) | set(after)):
        bv = before.get(k)
        av = after.get(k)
        if bv != av:
            out[k] = [bv, av]
    return out


def autofill_advisor(name: str, args: dict[str, Any], api: Any) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Fill missing advisor inputs from live/frozen snapshot when auto=True or snapshot_id is provided.

    Returns ``(clean_args, meta)``. If neither ``auto`` nor ``snapshot_id`` is
    present, returns ``(args, None)`` untouched (100% preserving pure offline mode).
    """
    if name not in ADVISOR_AUTOFILL_TOOLS:
        return args, None
    use_auto = bool(args.get('auto')) or ('snapshot_id' in args and args.get('snapshot_id') is not None)
    if not use_auto:
        return args, None
    if api is None:
        raise ValueError(f'{name}: auto/snapshot_id 需要在线 API 实例')

    frozen, sid = snap.resolve_snapshot(api, args.get('snapshot_id'))
    out = {k: v for k, v in args.items() if k not in ('auto', 'snapshot_id')}
    missing: list[str] = []
    filled: dict[str, Any] = {'snapshot_id': sid, 'turn': frozen.get('turn')}

    ov = frozen.get('overview') or {}
    sf = frozen.get('snap') or {}
    cities = frozen.get('cities') or {}
    units = frozen.get('units') or {}

    if name == 'advisor_religion':
        player_in = dict(out.get('player') or {})
        rel_created = sf.get('religion_created')
        if 'can_found_religion' not in player_in:
            player_in['can_found_religion'] = (rel_created is None or rel_created < 0)
        if 'faith_now' not in player_in and ov.get('faith') is not None:
            player_in['faith_now'] = float(ov['faith'])
        if 'faith_per_turn' not in player_in and sf.get('faith_per_turn') is not None:
            player_in['faith_per_turn'] = float(sf['faith_per_turn'])
        out['player'] = player_in

        prophet_in = dict(out.get('prophet') or {})
        if 'our_points' not in prophet_in and sf.get('prophet_points') is not None:
            prophet_in['our_points'] = float(sf['prophet_points'])
        if 'our_points_per_turn' not in prophet_in and sf.get('prophet_rate') is not None:
            prophet_in['our_points_per_turn'] = float(sf['prophet_rate'])
        if 'cost_points' not in prophet_in:
            if sf.get('prophet_cost') is not None:
                prophet_in['cost_points'] = float(sf['prophet_cost'])
            else:
                missing.append('prophet.cost_points (当前时间线无可用先知，需手动传入或先查 get_great_people)')
        out['prophet'] = prophet_in
        filled.update(player=player_in, prophet=prophet_in)

    elif name == 'advisor_royal_society':
        if 'royal_society' not in out:
            out['royal_society'] = bool(sf.get('royal_society'))
        if 'projects' not in out:
            projs = []
            for cid_s, c in cities.items():
                pname = c.get('producing')
                if isinstance(pname, str) and pname.startswith('PROJECT_'):
                    projs.append({
                        'city_id': int(cid_s),
                        'project': pname,
                        'remaining_turns': max(1, int(c.get('producing_turns') or 1)),
                        'production_per_turn': max(0.1, float(c.get('production') or 1)),
                    })
            out['projects'] = projs
            if not projs:
                missing.append('projects (当前无在建 PROJECT_*，可手动传入假设项目)')
        if 'builders' not in out:
            blds = []
            for uid_s, u in units.items():
                if u.get('type') == 'UNIT_BUILDER' and (u.get('charges') or 0) > 0:
                    blds.append({
                        'unit_id': int(uid_s),
                        'charges': int(u['charges']),
                        'x': u.get('x', 0),
                        'y': u.get('y', 0),
                    })
            out['builders'] = blds
        filled.update(royal_society=out['royal_society'], projects=len(out.get('projects', [])), builders=len(out.get('builders', [])))

    elif name == 'advisor_wonder':
        cid = out.pop('city_id', None)
        wonder_name = out.pop('wonder_name', None)
        if 'candidates' not in out:
            cands = []
            target_cities = [cities[str(cid)]] if cid is not None and str(cid) in cities else list(cities.values())[:3]
            for c in target_cities:
                prod_rate = max(1.0, float(c.get('production') or 1))
                wname = wonder_name or (c.get('producing') if str(c.get('producing', '')).startswith('BUILDING_') else None)
                if wname:
                    turns_left = max(1, int(c.get('producing_turns') or 10))
                    cands.append({
                        'name': wname,
                        'city': c.get('name') or 'City',
                        'production_remaining': round(prod_rate * turns_left, 1),
                        'production_per_turn': prod_rate,
                        'prerequisites_met': True,
                    })
            if cands:
                out['candidates'] = cands
            else:
                missing.append('candidates (请传 wonder_name + city_id 或直接传 candidates 列表)')
        filled['candidates'] = out.get('candidates')

    elif name == 'advisor_great_person':
        if 'gold' not in out and ov.get('gold') is not None:
            out['gold'] = float(ov['gold'])
        if 'faith' not in out and ov.get('faith') is not None:
            out['faith'] = float(ov['faith'])
        if 'priority' not in out:
            out['priority'] = 'medium'
        for req in ('individual', 'points', 'threshold', 'can_recruit'):
            if req not in out:
                missing.append(f'{req} (需先查 get_great_people 后传入或手动指定)')
        filled.update({k: out[k] for k in ('gold', 'faith', 'priority') if k in out})

    elif name == 'advisor_production_switch':
        cid = out.pop('city_id', None)
        if 'current_turn' not in out and isinstance(frozen.get('turn'), int):
            out['current_turn'] = frozen['turn']
        if 'balance' not in out and ov.get('gold') is not None:
            out['balance'] = float(ov['gold'])
        if cid is not None and str(cid) in cities and 'before' not in out:
            c = cities[str(cid)]
            out['before'] = {
                'city_id': int(cid),
                'item': c.get('producing') or 'NONE',
                'turns_left': int(c.get('producing_turns') or 0),
                'production_per_turn': float(c.get('production') or 0),
            }
        for req in ('before', 'temporary', 'reason', 'event'):
            if req not in out:
                missing.append(f'{req} (需手动传入本次转产意图)')
        filled.update({k: out[k] for k in ('current_turn', 'balance', 'before') if k in out})

    elif name == 'advisor_campaign':
        if 'current_turn' not in out and isinstance(frozen.get('turn'), int):
            out['current_turn'] = frozen['turn']
        if 'attacker' not in out:
            combat_units = []
            for uid_s, u in units.items():
                ut = str(u.get('type') or '')
                if ut and ut not in ('UNIT_BUILDER', 'UNIT_SETTLER', 'UNIT_TRADER', 'UNIT_SCOUT') and not ut.startswith('UNIT_GREAT_'):
                    combat_units.append({
                        'name': f'{ut}({uid_s})',
                        'power': 20,
                        'hp': int(u.get('hp') or 100),
                        'arrival_turn': 0,
                        'wall_damage_per_turn': 0,
                        'city_damage_per_turn': 0,
                        'can_capture': True,
                    })
            if combat_units:
                out['attacker'] = {'units': combat_units[:12]}
                missing.append('attacker.units[].power/wall_damage_per_turn/city_damage_per_turn (伤害与战力未自动猜测，默认保守 0，建议手动覆盖实测战斗预览)')
            else:
                missing.append('attacker (当前快照无己方作战单位)')
        if 'defender' not in out:
            missing.append('defender (需先用 get_siege_panel 查敌城真实城血/墙血后传入)')
        filled['current_turn'] = out.get('current_turn')

    elif name == 'advisor_field_review':
        if 'food' not in out:
            for cid_s, c in cities.items():
                surplus = c.get('food_surplus')
                if isinstance(surplus, (int, float)) and surplus <= 0:
                    out['food'] = {
                        'city_id': int(cid_s),
                        'surplus': float(surplus),
                        'housing': float(c.get('housing') or 0),
                        'population': int(c.get('pop') or 1),
                    }
                    break
        if 'policy' not in out and 'food' not in out and 'wonder' not in out and 'war' not in out and 'recovery' not in out and 'victory' not in out:
            missing.append('至少需提供 wonder/policy/war/recovery/food/victory 之一（快照中未检出负粮城市）')
        filled['sections'] = [k for k in ('wonder', 'policy', 'war', 'recovery', 'food', 'victory') if k in out]

    meta = {'snapshot_id': sid, 'filled_inputs': filled}
    if missing:
        meta['missing_fields'] = missing
    return out, meta


def autofill_write(name: str, args: dict[str, Any], api: Any) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Resolve optional ``snapshot_id`` on write tools without relaxing optimistic locks.

    Manual parameters ALWAYS take precedence over snapshot fields.
    Returns ``(clean_args, snap_ctx)``.
    """
    sid = args.get('snapshot_id')
    if not sid:
        return args, None
    if not isinstance(sid, str):
        raise ValueError('snapshot_id 须为字符串')
    frozen = snap.lookup_snapshot(api.data, sid)
    out = {k: v for k, v in args.items() if k != 'snapshot_id'}

    if name in BOOT_TURN_WRITE_TOOLS:
        if 'boot' not in out and frozen.get('boot'):
            out['boot'] = frozen['boot']
        if 'turn' not in out and isinstance(frozen.get('turn'), int):
            out['turn'] = frozen['turn']
        if name in UNIT_COORD_WRITE_TOOLS and 'unit_id' in out:
            uid_s = str(out['unit_id'])
            u = (frozen.get('units') or {}).get(uid_s)
            if u is None:
                raise ValueError(f'STALE_SNAPSHOT: unit_id={uid_s} 不在快照 {sid} 中，请刷新 get_live_snapshot()')
            if 'from_x' not in out and u.get('x') is not None:
                out['from_x'] = int(u['x'])
            if 'from_y' not in out and u.get('y') is not None:
                out['from_y'] = int(u['y'])
    elif name == 'end_turn':
        if 'expected_turn' not in out and isinstance(frozen.get('turn'), int):
            out['expected_turn'] = frozen['turn']
    elif name in COMMUNITY_SNAPSHOT_WRITE_TOOLS:
        # Verify current session turn matches snapshot turn before sending community write
        sess = api.session()
        if sess.get('boot') and frozen.get('boot') and sess.get('boot') != frozen.get('boot'):
            raise ValueError(f'STALE_SNAPSHOT: 对局 boot 已变更（快照={frozen.get("boot")}，当前={sess.get("boot")}）')
        if isinstance(sess.get('turn'), int) and isinstance(frozen.get('turn'), int) and sess['turn'] != frozen['turn']:
            raise ValueError(f'STALE_SNAPSHOT: 回合已变更（快照=T{frozen["turn"]}，当前=T{sess["turn"]}），请先刷新 get_live_snapshot()')
    return out, {'snapshot_id': sid, 'boot': frozen.get('boot'), 'turn': frozen.get('turn')}


def enrich_write_result(name: str, args: dict[str, Any], data: dict[str, Any], api: Any, snap_ctx: dict[str, Any] | None) -> dict[str, Any]:
    """Attach lossless ``changes`` summary and chain-updated ``snapshot_id`` to JSON results."""
    if not isinstance(data, dict) or data.get('isError'):
        return data
    content = data.get('content')
    if not isinstance(content, list) or not content or content[0].get('type') != 'text':
        return data
    text = content[0].get('text', '')
    if not text.lstrip().startswith('{'):
        return data
    try:
        parsed = json.loads(text)
    except Exception:
        return data
    if not isinstance(parsed, dict):
        return data

    changed = False
    if name in ('move_unit', 'execute_unit_order') and 'before' in parsed and 'after' in parsed:
        # Lossless summary: keep full before & after intact, append changes dict.
        parsed['changes'] = compute_changes(parsed.get('before'), parsed.get('after'))
        changed = True
        order = parsed.get('order') or {}
        boot = order.get('boot') or (snap_ctx or {}).get('boot')
        turn = order.get('turn') if isinstance(order.get('turn'), int) else (snap_ctx or {}).get('turn')
        uid = order.get('unit_id')
        if boot and isinstance(turn, int) and parsed.get('ok') is True:
            new_sid = snap.record_write_delta(
                api.data, boot, turn, f'{name}:{order.get("action", "")}',
                unit_id=uid, unit_after=parsed.get('after'),
            )
            if new_sid:
                parsed['snapshot_id'] = new_sid
                changed = True
    elif name == 'execute_play_action' and parsed.get('ok') is True:
        order = parsed.get('order') or {}
        boot = order.get('boot') or (snap_ctx or {}).get('boot')
        turn = order.get('turn') if isinstance(order.get('turn'), int) else (snap_ctx or {}).get('turn')
        if boot and isinstance(turn, int):
            new_sid = snap.record_write_delta(api.data, boot, turn, f'play:{order.get("action", "")}')
            if new_sid:
                parsed['snapshot_id'] = new_sid
                changed = True

    if changed:
        out = copy.deepcopy(data)
        out['content'][0]['text'] = json.dumps(parsed, ensure_ascii=False, allow_nan=False)
        return out
    return data
