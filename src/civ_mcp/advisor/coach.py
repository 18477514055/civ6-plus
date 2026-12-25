"""High-cohesion real-time advisor layer (v3.0.0).

Principles (aligned 2026-12-26):
- Never touches guide database files (guides/*.json, cards.py, library.py,
  sources.csv) — reads ``library.LIBRARY`` dynamically so concurrent card
  expansions (527 -> 2000+) work seamlessly with zero conflict.
- Consolidates 5 fragmented offline worksheets into real-time entry points:
  * wonder + production_switch + royal_society -> ``advisor_city``
  * campaign + tactical action ordering -> ``advisor_front``
  * field_review + 7-step playbook + cloud guide linkage -> ``advisor_turn``
- Upgrades ``advisor_great_person`` and ``advisor_religion`` with dedicated
  Lua 5.1 live probes so zero manual copying is required while manual overrides
  always take precedence, and offline calls degrade gracefully to pure math.
- Active guide linkage uses ``cloud`` vector+rerank when configured and falls
  back straight to ``keyword`` on failure/timeout — NEVER auto-loads heavy
  local ONNX models (memory safety while Civilization VI is running).
- Strict zero auto-agency: advisors never issue game commands.
"""
from __future__ import annotations

import copy
import threading
import time
from typing import Any

from ..plus.plus_api import tool
from ..plus.plus_observe import _capture, _probe
from ..preferences import settings
from . import cloud, fieldcraft, production, retrieval, scenarios, strategy, terrain
from .library import LIBRARY

_GUIDE_CACHE_LOCK = threading.Lock()
_GUIDE_CACHE: dict[tuple[str, int, str], list[dict[str, Any]]] = {}
_GUIDE_CACHE_MAX = 64

# ---------------------------------------------------------------------------
# Active 527+ Guide Linkage (cloud -> keyword only; NEVER auto-loads local ONNX)
# ---------------------------------------------------------------------------

def match_guides(
    query: str,
    *,
    boot: str = '',
    turn: int = -1,
    leader: str | None = None,
    topic: str | None = None,
    limit: int = 2,
    timeout_s: float = 3.0,
) -> tuple[list[dict[str, Any]], str]:
    """Fetch top-k relevant cards from ``library.LIBRARY`` dynamically.

    Uses ``cloud`` when configured (strictly respecting memory rule: falls back
    directly to ``keyword``, NEVER triggers local ONNX loading).
    Returns ``(compact_cards, backend_used)``.
    """
    q = (query or '').strip()
    if not q or not LIBRARY:
        return [], 'none'
    cache_key = (str(boot or ''), int(turn), f'{topic or ""}|{leader or ""}|{q[:160]}|{limit}')
    with _GUIDE_CACHE_LOCK:
        if cache_key in _GUIDE_CACHE:
            return copy.deepcopy(_GUIDE_CACHE[cache_key]), 'cache'

    pool = [c for c in LIBRARY if c.get('rules') not in ('Vanilla', 'RF', 'Vanilla/RF')]
    if topic:
        t_pool = [c for c in pool if c.get('topic') == topic]
        if t_pool:
            pool = t_pool
    if leader:
        l_pool = [c for c in pool if leader in (c.get('signals') or [])]
        if l_pool:
            strat_rest = [c for c in pool if c not in l_pool and c.get('tier', 'strategy') == 'strategy']
            pool = l_pool + strat_rest[:240]
    elif len(pool) > 1000:
        strat_only = [c for c in pool if c.get('tier', 'strategy') == 'strategy']
        if strat_only:
            pool = strat_only

    backend = 'keyword'
    raw_results: list[dict[str, Any]] = []
    cfg = settings()
    if cfg.get('search') == 'cloud':
        try:
            st = cloud.status(LIBRARY)
            if st.get('configured') and st.get('ready'):
                t0 = time.monotonic()
                res = cloud.search(pool, q, limit)
                if time.monotonic() - t0 <= timeout_s + 2.0:
                    raw_results = res.get('results') or []
                    backend = 'cloud'
        except Exception:
            raw_results = []
            backend = 'keyword'

    if not raw_results:
        res = retrieval.search(pool, q, limit, False)
        raw_results = res.get('results') or []
        backend = 'keyword'

    compact = [
        {
            'id': c.get('id'),
            'title': c.get('title'),
            'advice': (c.get('advice') or '')[:260],
            'stop': (c.get('stop') or '')[:140],
        }
        for c in raw_results[:limit]
    ]
    with _GUIDE_CACHE_LOCK:
        if len(_GUIDE_CACHE) >= _GUIDE_CACHE_MAX:
            _GUIDE_CACHE.clear()
        _GUIDE_CACHE[cache_key] = copy.deepcopy(compact)
    return compact, backend


def _is_online(api: Any) -> tuple[bool, dict[str, Any]]:
    if api is None:
        return False, {}
    try:
        s = api.session()
        if isinstance(s, dict) and s.get('phase') in ('PLAYER_TURN', 'AI_TURN', 'GAME_OVER'):
            return True, s
    except Exception:
        pass
    return False, {}


# ---------------------------------------------------------------------------
# Dedicated Lua 5.1 Live Probes for Great People & Religion
# ---------------------------------------------------------------------------

_GP_LIVE_LUA = r'''
local gp = safe(function() return Game.GetGreatPeople() end)
local pts = safe(function() return player:GetGreatPeoplePoints() end)
read('treasury.gold', function() return player:GetTreasury():GetGoldBalance() end)
read('treasury.faith', function() return player:GetReligion():GetFaithBalance() end)
if gp and pts then
    local tl = safe(function() return gp:GetTimeline() end) or {}
    local idx = 0
    for _, e in ipairs(tl) do
        if e.Class ~= nil and e.Individual ~= nil then
            local cRow = GameInfo.GreatPersonClasses[e.Class]
            local iRow = GameInfo.GreatPersonIndividuals[e.Individual]
            if cRow and iRow then
                idx = idx + 1
                local k = 'gp.timeline.' .. idx .. '.'
                put(k .. 'individual_id', e.Individual)
                put(k .. 'individual', iRow.GreatPersonIndividualType)
                read(k .. 'name', function() return Locale.Lookup(iRow.Name) end)
                put(k .. 'class', cRow.GreatPersonClassType)
                put(k .. 'threshold', e.Cost or 0)
                put(k .. 'claimant', e.Claimant ~= nil and e.Claimant or -1)
                read(k .. 'points', function() return pts:GetPointsTotal(e.Class) end)
                read(k .. 'rate', function() return pts:GetPointsPerTurn(e.Class) end)
                read(k .. 'can_recruit', function() return gp:CanRecruitPerson(me, e.Individual) == true end)
                read(k .. 'can_pass', function() return gp:CanRejectPerson(me, e.Individual) == true end)
                read(k .. 'pass_points', function() return gp:GetRejectCost(me, e.Individual) end)
                local yg = YieldTypes and YieldTypes.GOLD or (GameInfo.Yields.YIELD_GOLD and GameInfo.Yields.YIELD_GOLD.Index)
                local yf = YieldTypes and YieldTypes.FAITH or (GameInfo.Yields.YIELD_FAITH and GameInfo.Yields.YIELD_FAITH.Index)
                if yg ~= nil then
                    read(k .. 'gold_cost', function()
                        local q = gp:GetPatronizeCost(me, e.Individual, yg)
                        return (type(q) == 'number' and q >= 0 and q < 1000000) and q or nil
                    end)
                end
                if yf ~= nil then
                    read(k .. 'faith_cost', function()
                        local q = gp:GetPatronizeCost(me, e.Individual, yf)
                        return (type(q) == 'number' and q >= 0 and q < 1000000) and q or nil
                    end)
                end
            end
        end
    end
    put('gp.count', idx)
end
'''

_RELIGION_LIVE_LUA = r'''
local prel = safe(function() return player:GetReligion() end)
local grel = safe(function() return Game.GetReligion() end)
read('rel.faith_now', function() return prel:GetFaithBalance() end)
read('rel.faith_per_turn', function() return prel:GetFaithYield() end)
read('rel.created', function() return prel:GetReligionTypeCreated() end)
read('rel.pantheon', function() return prel:GetPantheon() end)
read('rel.no_prophet', function()
    local cfg = PlayerConfigurations[me]
    local civ = cfg and cfg:GetCivilizationTypeName()
    local ldr = cfg and cfg:GetLeaderTypeName()
    local traits = {}
    for r in GameInfo.CivilizationTraits() do if r.CivilizationType == civ then traits[r.TraitType] = true end end
    for r in GameInfo.LeaderTraits() do if r.LeaderType == ldr then traits[r.TraitType] = true end end
    for r in GameInfo.ExcludedGreatPersonClasses() do
        if r.GreatPersonClassType == 'GREAT_PERSON_CLASS_PROPHET' and traits[r.TraitType] then return true end
    end
    return false
end)
read('rel.slots_left', function()
    local founded = 0
    for _, r in ipairs(grel:GetReligions() or {}) do
        if GameInfo.Religions[r.Religion] and GameInfo.Religions[r.Religion].Pantheon == false and grel:HasBeenFounded(r.Religion) then
            founded = founded + 1
        end
    end
    local sz = GameInfo.Maps[Map.GetMapSize()].MapSizeType
    for r in GameInfo.Map_GreatPersonClasses() do
        if r.MapSizeType == sz and r.GreatPersonClassType == 'GREAT_PERSON_CLASS_PROPHET' then
            return math.max(0, (r.MaxWorldInstances or 0) - founded)
        end
    end
    return nil
end)
local gp = safe(function() return Game.GetGreatPeople() end)
local pts = safe(function() return player:GetGreatPeoplePoints() end)
local pCls = GameInfo.GreatPersonClasses and GameInfo.GreatPersonClasses.GREAT_PERSON_CLASS_PROPHET
if gp and pts and pCls then
    read('prophet.points', function() return pts:GetPointsTotal(pCls.Index) end)
    read('prophet.rate', function() return pts:GetPointsPerTurn(pCls.Index) end)
    read('prophet.cost', function()
        for _, e in ipairs(gp:GetTimeline() or {}) do
            if e.Class == pCls.Index and (not e.Claimant or e.Claimant < 0 or e.Claimant == me) then return e.Cost end
        end
        return nil
    end)
    local comp = 0
    for i = 0, 62 do
        if i ~= me and safe(function() return player:GetDiplomacy():HasMet(i) end) == true then
            local p = Players[i]
            if p and p:IsMajor() and p:IsAlive() then
                local pp = safe(function() return p:GetGreatPeoplePoints():GetPointsTotal(pCls.Index) end) or 0
                local pr = safe(function() return p:GetGreatPeoplePoints():GetPointsPerTurn(pCls.Index) end) or 0
                if pp > 0 or pr > 0 then
                    comp = comp + 1
                    local ck = 'prophet.rivals.' .. comp .. '.'
                    put(ck .. 'player_id', i)
                    put(ck .. 'points', pp)
                    put(ck .. 'rate', pr)
                end
            end
        end
    end
    put('prophet.rival_count', comp)
end
'''

_CITY_ROYAL_LUA = r'''
local rsIdx = GameInfo.Buildings.BUILDING_GOV_SCIENCE and GameInfo.Buildings.BUILDING_GOV_SCIENCE.Index
local hasRS = false
local pIdx = 0
for _, c in player:GetCities():Members() do
    if rsIdx and safe(function() return c:GetBuildings():HasBuilding(rsIdx) end) == true then hasRS = true end
    local q = safe(function() return c:GetBuildQueue() end)
    if q and q:GetSize() > 0 then
        local h = safe(function() return q:GetCurrentProductionTypeHash() end)
        local pr = h and GameInfo.Projects[h]
        if pr and pr.ProjectType then
            pIdx = pIdx + 1
            local k = 'rs.projects.' .. pIdx .. '.'
            put(k .. 'city_id', c:GetID())
            read(k .. 'city', function() return Locale.Lookup(c:GetName()) end)
            put(k .. 'project', pr.ProjectType)
            read(k .. 'turns', function() return q:GetTurnsLeft() end)
            read(k .. 'prod_rate', function() return c:GetYield(GameInfo.Yields.YIELD_PRODUCTION.Index) end)
            read(k .. 'cost', function() return q:GetProjectCost(pr.Index) end)
            read(k .. 'progress', function() return q:GetProjectProgress(pr.Index) end)
        end
    end
end
put('rs.royal_society', hasRS)
put('rs.project_count', pIdx)
local bIdx = 0
for _, u in player:GetUnits():Members() do
    local d = GameInfo.Units[u:GetType()]
    if d and d.UnitType == 'UNIT_BUILDER' then
        local ch = safe(function() return u:GetBuildCharges() end) or 0
        if ch > 0 then
            bIdx = bIdx + 1
            local k = 'rs.builders.' .. bIdx .. '.'
            put(k .. 'unit_id', u:GetID())
            put(k .. 'charges', ch)
            put(k .. 'x', u:GetX())
            put(k .. 'y', u:GetY())
        end
    end
end
put('rs.builder_count', bIdx)
'''


def _rows_from_indexed(mapping: Any) -> list[dict[str, Any]]:
    if not isinstance(mapping, dict):
        return []
    out = []
    for k in sorted((x for x in mapping if str(x).isdigit()), key=lambda x: int(x)):
        if isinstance(mapping[k], dict):
            out.append(mapping[k])
    return out


# ---------------------------------------------------------------------------
# 1. Consolidated advisor_great_person (zero-copy live probe + offline fallback)
# ---------------------------------------------------------------------------

def run_great_person(args: dict[str, Any], api: Any) -> dict[str, Any]:
    a = dict(args or {})
    auto = a.pop('auto', True)
    a.pop('snapshot_id', None)
    want_id = a.pop('individual_id', None)
    want_class = a.pop('great_person_class', None)
    online, sess = _is_online(api) if auto else (False, {})
    filled: dict[str, Any] = {}
    timeline_summary: list[dict[str, Any]] = []

    if online:
        raw = _capture(api, lambda s: _probe(api, s, _GP_LIVE_LUA))
        tr = raw.get('treasury') or {}
        entries = _rows_from_indexed((raw.get('gp') or {}).get('timeline'))
        # Exclude ones already claimed by OTHER players
        avail = [e for e in entries if e.get('claimant') in (None, -1, 0)]
        timeline_summary = [
            {
                'individual_id': e.get('individual_id'),
                'individual': e.get('individual'),
                'name': e.get('name'),
                'class': e.get('class'),
                'points': e.get('points'),
                'threshold': e.get('threshold'),
                'rate': e.get('rate'),
                'can_recruit': e.get('can_recruit'),
                'can_pass': e.get('can_pass'),
                'gold_cost': e.get('gold_cost'),
                'faith_cost': e.get('faith_cost'),
            }
            for e in avail
        ]
        chosen = None
        if want_id is not None:
            chosen = next((e for e in avail if e.get('individual_id') == want_id), None)
        elif 'individual' in a:
            target_str = str(a['individual']).upper()
            chosen = next((e for e in avail if target_str in str(e.get('individual', '')).upper() or str(e.get('name', '')) == a['individual']), None)
        elif want_class:
            chosen = next((e for e in avail if str(e.get('class', '')).upper() == str(want_class).upper()), None)
        if chosen is None and avail:
            # Prefer recruitable first, then closest to threshold
            avail_sorted = sorted(
                avail,
                key=lambda e: (
                    0 if e.get('can_recruit') else 1,
                    max(0.0, float(e.get('threshold') or 99999) - float(e.get('points') or 0)) / max(0.1, float(e.get('rate') or 0.1)),
                ),
            )
            chosen = avail_sorted[0]

        if chosen is not None:
            a.setdefault('individual', chosen.get('individual') or chosen.get('name') or str(chosen.get('individual_id')))
            a.setdefault('points', float(chosen.get('points') or 0))
            a.setdefault('threshold', float(chosen.get('threshold') or 1))
            if chosen.get('rate') is not None:
                a.setdefault('rate', float(chosen['rate']))
            a.setdefault('can_recruit', bool(chosen.get('can_recruit')))
            if chosen.get('can_pass') is not None:
                a.setdefault('can_pass', bool(chosen['can_pass']))
            if chosen.get('pass_points') is not None:
                a.setdefault('pass_points', float(chosen['pass_points']))
            if chosen.get('gold_cost') is not None and 'gold' not in a:
                a['gold'] = {'balance': float(tr.get('gold') or 0), 'quote': float(chosen['gold_cost'])}
            if chosen.get('faith_cost') is not None and 'faith' not in a:
                a['faith'] = {'balance': float(tr.get('faith') or 0), 'quote': float(chosen['faith_cost'])}
            filled = {
                'source': 'live_probe',
                'turn': sess.get('turn'),
                'individual_id': chosen.get('individual_id'),
                'individual': a['individual'],
                'points': a['points'],
                'threshold': a['threshold'],
                'can_recruit': a['can_recruit'],
            }
        a.setdefault('priority', 'current')
    else:
        a.setdefault('priority', 'current')

    missing = [k for k in ('individual', 'points', 'threshold', 'can_recruit') if k not in a]
    if missing:
        return {
            'ok': False,
            'tool': 'advisor_great_person',
            'mode': 'offline_fallback' if not online else 'live_no_candidate',
            'missing_fields': missing,
            'timeline': timeline_summary,
            'message': '当前无可用实时伟人候选（或游戏离线），请手动传入 ' + ', '.join(missing),
        }

    # Filter only keys accepted by fieldcraft._GP validator
    allowed_keys = set(fieldcraft._GP.keys())
    clean = {k: v for k, v in a.items() if k in allowed_keys}
    res = fieldcraft.dispatch('advisor_great_person', clean, api)
    if filled:
        res['filled_inputs'] = filled
    if timeline_summary:
        res['timeline_candidates'] = timeline_summary
        if filled.get('individual_id') is not None and clean.get('can_recruit'):
            res['recommended_calls'] = [
                {'label': f'招募 {filled["individual"]}', 'tool': 'recruit_great_person', 'args': {'individual_id': filled['individual_id']}},
            ]
            if clean.get('can_pass'):
                res['recommended_calls'].append(
                    {'label': f'跳过 {filled["individual"]} (扣点)', 'tool': 'reject_great_person', 'args': {'individual_id': filled['individual_id']}}
                )
    guides, g_backend = match_guides(
        f'伟人 招募 赞助 {clean.get("individual", "")}',
        boot=str(sess.get('boot') or ''),
        turn=int(sess.get('turn') or -1),
        topic='economy',
        limit=1,
    )
    if guides:
        res['guides'] = guides
        res['guide_backend'] = g_backend
    return res


# ---------------------------------------------------------------------------
# 2. Consolidated advisor_religion (zero-copy live probe + offline fallback)
# ---------------------------------------------------------------------------

def run_religion(args: dict[str, Any], api: Any) -> dict[str, Any]:
    a = dict(args or {})
    auto = a.pop('auto', True)
    a.pop('snapshot_id', None)
    online, sess = _is_online(api) if auto else (False, {})
    filled: dict[str, Any] = {}

    if online:
        raw = _capture(api, lambda s: _probe(api, s, _RELIGION_LIVE_LUA))
        rel = raw.get('rel') or {}
        pro = raw.get('prophet') or {}
        p_in = dict(a.get('player') or {})
        created = rel.get('created')
        no_prop = bool(rel.get('no_prophet'))
        already_founded = isinstance(created, int) and created >= 0
        slots_left = rel.get('slots_left')
        if 'can_found_religion' not in p_in:
            p_in['can_found_religion'] = (not no_prop) and (not already_founded) and (slots_left is None or slots_left > 0)
        if 'already_founded' not in p_in:
            p_in['already_founded'] = already_founded
        if 'faith_now' not in p_in and rel.get('faith_now') is not None:
            p_in['faith_now'] = float(rel['faith_now'])
        if 'faith_per_turn' not in p_in and rel.get('faith_per_turn') is not None:
            p_in['faith_per_turn'] = float(rel['faith_per_turn'])
        if 'religion_slots_remaining' not in p_in and slots_left is not None:
            p_in['religion_slots_remaining'] = int(slots_left)
        if no_prop and 'note' not in p_in:
            p_in['note'] = '文明特性禁止获得大预言家，请将信仰转作经济/购买/英雄/伟人用途'
        a['player'] = p_in

        pr_in = dict(a.get('prophet') or {})
        if 'our_points' not in pr_in:
            pr_in['our_points'] = float(pro.get('points') or 0)
        if 'our_points_per_turn' not in pr_in:
            pr_in['our_points_per_turn'] = float(pro.get('rate') or 0)
        if 'cost_points' not in pr_in:
            pr_in['cost_points'] = float(pro.get('cost') or 60)
        if 'rivals' not in pr_in:
            rivals = _rows_from_indexed(pro.get('rivals'))
            if rivals:
                pr_in['rivals'] = [
                    {'name': f'Player_{r["player_id"]}', 'points': float(r.get('points') or 0), 'points_per_turn': float(r.get('rate') or 0)}
                    for r in rivals[:6]
                ]
        a['prophet'] = pr_in
        filled = {'source': 'live_probe', 'turn': sess.get('turn'), 'no_prophet': no_prop, 'slots_left': slots_left, 'player': p_in, 'prophet': pr_in}

    missing = [k for k in ('player', 'prophet') if k not in a]
    if missing:
        return {
            'ok': False,
            'tool': 'advisor_religion',
            'mode': 'offline_fallback',
            'missing_fields': missing,
            'message': '游戏未连接，离线调用请手动传入 player 与 prophet 对象。',
        }

    clean = {k: v for k, v in a.items() if k in ('constraints', 'player', 'prophet', 'fallback')}
    res = scenarios.dispatch('advisor_religion', clean, api)
    if filled:
        res['filled_inputs'] = filled
    guides, g_backend = match_guides(
        '创教 先知 信仰花费 万神殿',
        boot=str(sess.get('boot') or ''),
        turn=int(sess.get('turn') or -1),
        topic='religion',
        limit=1,
    )
    if guides:
        res['guides'] = guides
        res['guide_backend'] = g_backend
    return res


# ---------------------------------------------------------------------------
# 3. Consolidated advisor_city (merges wonder + production_switch + royal_society)
# ---------------------------------------------------------------------------

def run_city(args: dict[str, Any], api: Any) -> dict[str, Any]:
    a = dict(args or {})
    auto = a.pop('auto', True)
    a.pop('snapshot_id', None)
    wonder_arg = a.pop('wonder', None)
    switch_arg = a.pop('switch', None)
    royal_arg = a.pop('royal_society', None)

    online, sess = _is_online(api) if auto else (False, {})
    result: dict[str, Any] = {}

    # Offline pure-math mode when city_id omitted or game offline
    if not online or 'city_id' not in a:
        out: dict[str, Any] = {'ok': True, 'tool': 'advisor_city', 'mode': 'offline_sheets'}
        if isinstance(wonder_arg, dict):
            out['wonder_analysis'] = scenarios.dispatch('advisor_wonder', wonder_arg, api)
        if isinstance(switch_arg, dict):
            out['production_switch'] = fieldcraft.dispatch('advisor_production_switch', switch_arg, api)
        if isinstance(royal_arg, dict):
            out['royal_society'] = fieldcraft.dispatch('advisor_royal_society', royal_arg, api)
        if len(out) == 3:
            return {
                'ok': False,
                'tool': 'advisor_city',
                'message': '在线请传 city_id（自动拉实时排产/奇观/转产/皇家学会），离线请传 wonder / switch / royal_society 手填对象。',
            }
        return out

    # Real-time base city advisor
    base_args = {k: v for k, v in a.items() if k in ('city_id', 'focus', 'danger')}
    result = production.dispatch('advisor_city', base_args, api)

    # Extract real production rate & current build for inline sub-analyses
    city_info = result.get('city') or {}
    prod_rate = max(1.0, float((city_info.get('yields') or {}).get('production') or 1.0))
    city_name = city_info.get('name') or str(base_args['city_id'])

    # Inline wonder evaluation if explicitly asked OR if top candidates include a wonder
    if wonder_arg is not None:
        if isinstance(wonder_arg, dict) and 'candidates' in wonder_arg:
            result['wonder_analysis'] = scenarios.dispatch('advisor_wonder', wonder_arg, api)
        else:
            w_names = [wonder_arg] if isinstance(wonder_arg, str) else list(wonder_arg) if isinstance(wonder_arg, list) else []
            cands = []
            for wn in w_names:
                cands.append({
                    'name': str(wn),
                    'city': city_name,
                    'production_remaining': round(prod_rate * 12, 1),
                    'production_per_turn': prod_rate,
                    'prerequisites_met': True,
                    'note': '未指定精确剩余锤，按 12 回合保守估算；可传 wonder={"candidates":[...]} 覆盖精确锤数',
                })
            if cands:
                result['wonder_analysis'] = scenarios.dispatch('advisor_wonder', {'candidates': cands}, api)

    # Inline production switch analysis
    if isinstance(switch_arg, dict):
        sw = dict(switch_arg)
        sw.setdefault('current_turn', int(sess.get('turn') or 0))
        if 'before' not in sw:
            q = city_info.get('queue') or {}
            sw['before'] = {
                'city_id': base_args['city_id'],
                'item': q.get('current') or 'NONE',
                'turns_left': int(q.get('turns_left') or 0),
                'production_per_turn': prod_rate,
            }
        sw.setdefault('event', 'temporary_switch')
        sw.setdefault('reason', '临时应对局势变化')
        if 'temporary' in sw:
            result['production_switch'] = fieldcraft.dispatch('advisor_production_switch', sw, api)
        else:
            result['production_switch'] = {'ok': False, 'missing_fields': ['switch.temporary']}

    # Inline Royal Society builder contribution analysis when requested
    if royal_arg:
        if isinstance(royal_arg, dict):
            result['royal_society'] = fieldcraft.dispatch('advisor_royal_society', royal_arg, api)
        else:
            rs_raw = _capture(api, lambda s: _probe(api, s, _CITY_ROYAL_LUA))
            rs = rs_raw.get('rs') or {}
            projs = [
                {
                    'city_id': p['city_id'],
                    'project': p['project'],
                    'remaining_turns': max(1, int(p.get('turns') or 1)),
                    'production_per_turn': max(0.1, float(p.get('prod_rate') or 1.0)),
                }
                for p in _rows_from_indexed(rs.get('projects'))
            ]
            blds = [
                {'unit_id': b['unit_id'], 'charges': int(b.get('charges') or 1), 'x': b.get('x', 0), 'y': b.get('y', 0)}
                for b in _rows_from_indexed(rs.get('builders'))
            ]
            result['royal_society'] = fieldcraft.dispatch(
                'advisor_royal_society',
                {'royal_society': bool(rs.get('royal_society')), 'projects': projs, 'builders': blds},
                api,
            )

    # Add executable recommended_calls from top ranked production candidates
    ranked = (result.get('recommendations') or result.get('candidates') or [])
    if isinstance(ranked, list) and ranked:
        rec_calls = []
        for item in ranked[:2]:
            if isinstance(item, dict) and item.get('item_type') and item.get('type'):
                rec_calls.append({
                    'label': f'{city_name} 排产 {item.get("name") or item["type"]}',
                    'tool': 'set_city_production',
                    'args': {'city_id': base_args['city_id'], 'item_type': item['item_type'], 'item_name': item['type']},
                })
        if rec_calls:
            result['recommended_calls'] = rec_calls
    return result


# ---------------------------------------------------------------------------
# 4. Consolidated advisor_front (tactical action order + merged campaign math)
# ---------------------------------------------------------------------------

def _build_tactical_order(front_res: dict[str, Any]) -> dict[str, Any]:
    """Deterministic tactical sequencing for novice AI (zero auto-agency)."""
    units_sec = front_res.get('units') or {}
    friendly = units_sec.get('friendly') or units_sec.get('own') or []
    enemy = units_sec.get('enemy') or units_sec.get('hostile') or []
    steps: list[dict[str, Any]] = []
    warnings: list[str] = []

    # Sort enemy by lowest HP first (focus-fire kills reduce enemy counterattack immediately)
    enemy_sorted = sorted(enemy, key=lambda u: (u.get('hp') if isinstance(u.get('hp'), (int, float)) else 100))
    focus_target = enemy_sorted[0] if enemy_sorted else None

    ranged_ready = []
    ranged_low_move = []
    melee_healthy = []
    wounded = []

    for u in friendly:
        uid = u.get('unit_id') or u.get('id')
        hp = u.get('hp')
        mv = u.get('moves')
        ranged_str = u.get('ranged_combat') or u.get('bombard') or 0
        if isinstance(hp, (int, float)) and hp <= 40:
            wounded.append(u)
        if ranged_str and ranged_str > 0:
            if isinstance(mv, (int, float)) and mv <= 1 and mv > 0:
                ranged_low_move.append(u)
            else:
                ranged_ready.append(u)
        else:
            melee_healthy.append(u)

    if ranged_ready:
        steps.append({
            'step': 1,
            'phase': '远程先手集火',
            'unit_ids': [u.get('unit_id') or u.get('id') for u in ranged_ready[:6]],
            'advice': (
                f'优先集火残血敌军 {focus_target.get("type")}@({focus_target.get("x")},{focus_target.get("y")}) HP={focus_target.get("hp")}，先打死减敌方反击源。'
                if focus_target else '远程先原地射击，再视情况微调站位。'
            ),
        })
    if ranged_low_move:
        ids = [u.get('unit_id') or u.get('id') for u in ranged_low_move[:6]]
        warnings.append(f'远程单位 {ids} 仅余 ≤1 移动力：若先移动将耗尽移动力导致本回合无法射击，请原地开火或先查 get_unit_targets。')
    if melee_healthy:
        steps.append({
            'step': 2,
            'phase': '近战收割/卡地形驻防',
            'unit_ids': [u.get('unit_id') or u.get('id') for u in melee_healthy[:6]],
            'advice': '仅在远程压血后用近战收尾或占城；无击杀把握时优先停在丘陵/森林格 fortify 吃防御加成，避免白送。',
        })
    if wounded:
        ids = [u.get('unit_id') or u.get('id') for u in wounded[:6]]
        steps.append({
            'step': 3,
            'phase': '残血保命（撤退 vs 晋升）',
            'unit_ids': ids,
            'advice': '残血单位（HP≤40）先查 get_unit_reach 撤离敌射程；若原地晋升，注意 promote_unit 回血但清空当回合剩余移动力与攻击。',
        })

    return {'sequence': steps, 'warnings': warnings, 'focus_target': focus_target}


def run_front(args: dict[str, Any], api: Any) -> dict[str, Any]:
    a = dict(args or {})
    auto = a.pop('auto', True)
    a.pop('snapshot_id', None)
    campaign_arg = a.pop('campaign', None)
    include_campaign = bool(a.pop('include_campaign', False) or campaign_arg is not None)
    online, sess = _is_online(api) if auto else (False, {})

    # Pure offline campaign math path
    if not online or ('x' not in a and 'y' not in a):
        if isinstance(campaign_arg, dict):
            return scenarios.dispatch('advisor_campaign', campaign_arg, api)
        if 'attacker' in a and 'defender' in a:
            clean = {k: v for k, v in a.items() if k in ('strategy', 'current_turn', 'attacker', 'defender', 'levy', 'constraints')}
            return scenarios.dispatch('advisor_campaign', clean, api)
        return {
            'ok': False,
            'tool': 'advisor_front',
            'message': '在线请传 x, y（可选 radius/include_campaign=true）；离线攻城算术请传 campaign={"attacker":...,"defender":...}。',
        }

    base_args = {k: v for k, v in a.items() if k in ('x', 'y', 'radius')}
    res = terrain.dispatch('advisor_front', base_args, api)
    res['tactical_order'] = _build_tactical_order(res)

    # Auto-attach merged campaign assessment if target is an enemy city or requested
    city_info = res.get('city')
    is_enemy_city = isinstance(city_info, dict) and city_info.get('is_hostile') is True
    if include_campaign or is_enemy_city:
        if isinstance(campaign_arg, dict) and 'attacker' in campaign_arg and 'defender' in campaign_arg:
            res['campaign_analysis'] = scenarios.dispatch('advisor_campaign', campaign_arg, api)
        elif isinstance(city_info, dict):
            # Build honest multi-scenario inputs from live front units + city defense
            friendly = (res.get('units') or {}).get('friendly') or (res.get('units') or {}).get('own') or []
            att_units = []
            for u in friendly[:10]:
                pwr = max(int(u.get('combat') or 0), int(u.get('ranged_combat') or 0), int(u.get('bombard') or 0), 20)
                is_ranged = (u.get('ranged_combat') or 0) > 0 and (u.get('combat') or 0) == 0
                att_units.append({
                    'name': f'{u.get("type", "UNIT")}({u.get("unit_id", "?")})',
                    'power': pwr,
                    'hp': int(u.get('hp') or 100),
                    'arrival_turn': 0,
                    'wall_damage_per_turn': 8 if (u.get('bombard') or 0) > 0 else (3 if is_ranged else 5),
                    'city_damage_per_turn': 16 if pwr >= 35 else 10,
                    'can_capture': not is_ranged,
                })
            if att_units:
                c_payload = {
                    'current_turn': int(sess.get('turn') or 0),
                    'attacker': {'units': att_units},
                    'defender': {
                        'city_hp': int(city_info.get('hp') or 200),
                        'walls_hp': int(city_info.get('walls_hp') or 0),
                        'garrison_power': int(city_info.get('defense_strength') or 25),
                        'city_regen_per_turn': 20,
                        'city_max_hp': int(city_info.get('max_hp') or 200),
                    },
                }
                if isinstance(campaign_arg, dict):
                    c_payload.update(campaign_arg)
                camp_out = scenarios.dispatch('advisor_campaign', c_payload, api)
                camp_out['damage_estimate_note'] = '单回合攻城伤害为按兵种战力估算值（引擎未直接暴露），可用 campaign 参数手动覆盖实测预览伤害。'
                res['campaign_analysis'] = camp_out

    guides, g_backend = match_guides(
        '攻城 城墙 远程 围城 战斗站位',
        boot=str(sess.get('boot') or ''),
        turn=int(sess.get('turn') or -1),
        topic='military',
        limit=1,
    )
    if guides:
        res['guides'] = guides
        res['guide_backend'] = g_backend
    return res


# ---------------------------------------------------------------------------
# 5. Enhanced advisor_turn (state-driven master coach + field_review + playbook + cloud guides)
# ---------------------------------------------------------------------------

_PLAYBOOK_STAGES = [
    (1, '外交与资源变现', ('diplomacy-', 'economy-gold-spend')),
    (2, '政体与政策换卡', ('opening-policies',)),
    (3, '购买、升级与城心清位', ('opening-early-defense', 'economy-faith-spending')),
    (4, '城市排产、落区与科研', ('cities-', 'districts-', 'opening-research-civics', 'wonders-')),
    (5, '战区微操与防御', ('military-',)),
    (6, '工人、商人、开拓者与伟人/英雄', ('expansion-', 'economy-trade-routes', 'economy-great-people', 'mode-heroes', 'religion-')),
    (7, '主线复核与过回合终检', ('victory-', 'mode-', 'opening-recon')),
]


def _stage_for_card(card_id: str) -> tuple[int, str]:
    for idx, label, prefixes in _PLAYBOOK_STAGES:
        if any(card_id.startswith(p) for p in prefixes):
            return idx, label
    return 7, '主线复核与过回合终检'


def enhance_turn_advice(result: dict[str, Any], args: dict[str, Any], api: Any) -> dict[str, Any]:
    """Attach 7-step Playbook ordering, optional inline field_review, and cloud 527+ guides."""
    agenda = result.get('agenda') or []
    playbook: dict[str, list[dict[str, Any]]] = {}
    for job in agenda:
        s_idx, s_name = _stage_for_card(str(job.get('card') or ''))
        key = f'{s_idx}. {s_name}'
        playbook.setdefault(key, []).append({
            'reason': job.get('reason'),
            'next': job.get('next'),
            'tool': job.get('tool'),
            'params': job.get('params'),
        })
    result['turn_playbook'] = dict(sorted(playbook.items(), key=lambda kv: int(kv[0].split('.', 1)[0])))

    # Optional inline field_review (manual override or auto-derived from negative food)
    review_in = (args or {}).get('review')
    if isinstance(review_in, dict) and review_in:
        result['field_review'] = fieldcraft.dispatch('advisor_field_review', review_in, api)

    # Active 527+ guide linkage via cloud vector+rerank (falls back to keyword; never local ONNX)
    leader_type = ((result.get('leader') or {}).get('type')) or None
    stance = result.get('stance') or ''
    top_reasons = ' '.join(str(j.get('reason') or '') for j in agenda[:3])
    modes_on = [k for k, v in (result.get('modes') or {}).items() if v is True]
    primary = (result.get('victory') or {}).get('primary') or ''
    query = f'{stance} {primary} {" ".join(modes_on[:2])} {top_reasons}'.strip()
    if query:
        guides, g_backend = match_guides(
            query,
            boot=str(result.get('boot') or ''),
            turn=int(result.get('turn') or -1),
            leader=leader_type,
            limit=2,
        )
        if guides:
            result['guides'] = guides
            result['guide_backend'] = g_backend
    return result


# ---------------------------------------------------------------------------
# Consolidated MCP Tool Specs (zero required hand-copied blobs!)
# ---------------------------------------------------------------------------

_ID = {'type': 'integer', 'minimum': 0, 'maximum': 2147483647}
_S = {'type': 'string', 'maxLength': 240}
_B = {'type': 'boolean'}

CONSOLIDATED_TOOLS = [
    tool(
        'advisor_city',
        '实时城市综合顾问（合并原奇观投资/临时转产/皇家学会献工）：只需传 city_id 自动读取城产/队列/合法项目并给 Top-2 排产；'
        '可选传 wonder（奇观名或手填对象）、switch（临时切产意图）、royal_society=true 触发专项精算；游戏离线时支持纯手填降级。严格零代操。',
        {
            'city_id': _ID,
            'focus': {'type': 'string', 'enum': ['auto', 'science', 'culture', 'domination', 'religion', 'diplomacy', 'score', 'defense', 'growth', 'production']},
            'danger': {'type': 'string', 'enum': ['auto', 'none', 'low', 'medium', 'high']},
            'wonder': {'description': '可选：奇观 Type 字符串、名称列表，或手填奇观候选对象（手填优先）'},
            'switch': {'type': 'object', 'description': '可选：临时转产评估参数（自动填当前队首/回合/金库，手填优先）'},
            'royal_society': {'description': '可选：true 自动扫描皇家学会与建造者献工，或传手填对象'},
            'auto': _B,
            'snapshot_id': _S,
        },
        [],
    ),
    tool(
        'advisor_front',
        '实时战区与局部战役顾问（合并原 advisor_campaign 并升级战术微操顺序）：只需传 x, y（可选 radius=1..6），'
        '自动读取战区敌我部队、城墙与过河关系，输出「远程先手集火 → 近战收割/驻防 → 残血撤退/晋升」具体次序，敌城自动附攻城算术（黑盒伤害给保守情景分档，可用 campaign 手填覆盖）。离线可直传 campaign/attacker+defender。严格零代操。',
        {
            'x': _ID,
            'y': _ID,
            'radius': {'type': 'integer', 'minimum': 1, 'maximum': 6},
            'include_campaign': _B,
            'campaign': {'type': 'object', 'description': '可选：手动覆盖攻城战役参数（手填优先）'},
            'attacker': {'type': 'object', 'description': '离线手填兜底：我方参战单位'},
            'defender': {'type': 'object', 'description': '离线手填兜底：守城参数'},
            'auto': _B,
            'snapshot_id': _S,
        },
        [],
    ),
    tool(
        'advisor_great_person',
        '实时伟人决策顾问（零手抄）：不传参数自动读取当前时间线最紧迫伟人的点数、阈值、产速、放弃扣点与金信报价，比较招/等/跳过/赞助并给可执行参数；'
        '可传 individual_id 或 great_person_class 指定目标，任何手填字段优先覆盖，游戏离线时自动降级纯计算器。严格零代操。',
        {
            'individual_id': _ID,
            'great_person_class': _S,
            'individual': _S,
            'points': {'type': 'number'},
            'threshold': {'type': 'number'},
            'rate': {'type': 'number'},
            'can_recruit': _B,
            'can_pass': _B,
            'pass_points': {'type': 'number'},
            'priority': {'type': 'string', 'enum': ['current', 'next', 'undecided']},
            'gold': {'type': 'object'},
            'faith': {'type': 'object'},
            'auto': _B,
            'snapshot_id': _S,
        },
        [],
    ),
    tool(
        'advisor_religion',
        '实时宗教与创教顾问（零手抄）：不传参数自动读取本局创教资格、禁先知特性、剩余宗教名额、信仰余额产速与先知竞赛对手，'
        '给出冲教或转信仰经济结论；支持手填 player/prophet/fallback 覆盖，游戏离线自动降级纯计算器。严格零代操。',
        {
            'player': {'type': 'object', 'description': '可选：手动覆盖玩家信仰/创教状态'},
            'prophet': {'type': 'object', 'description': '可选：手动覆盖先知竞赛数据'},
            'fallback': {'type': 'object', 'description': '可选：备选信仰用途'},
            'constraints': {'type': 'object', 'description': '可选：约束条件'},
            'auto': _B,
            'snapshot_id': _S,
        },
        [],
    ),
]


def dispatch(name: str, args: dict[str, Any], api: Any) -> dict[str, Any]:
    if name == 'advisor_city':
        return run_city(args, api)
    if name == 'advisor_front':
        return run_front(args, api)
    if name == 'advisor_great_person':
        return run_great_person(args, api)
    if name == 'advisor_religion':
        return run_religion(args, api)
    raise ValueError('未知综合顾问: ' + name)
