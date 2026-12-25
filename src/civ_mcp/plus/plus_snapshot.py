"""Mid-turn rich live snapshot, 3-turn columnar evolution trail, and snapshot_id store.

Design contract (aligned 2026-12-25):
- Pure player-view InGame read-only probe; zero hidden info, zero automatic actions.
- Columnar evolution format: baseline line writes ``字段名：基线值`` once; each
  subsequent write-event row places ONLY changed values directly under the value
  column of that field using East-Asian display width alignment (zero repeated keys).
- Persisted per-boot under ``<data>/snapshots/<boot>.json`` with a 3-turn sliding
  window so MCP reconnects and context compactions retain recent causal history.
- Explicitly declares ``covered`` and ``not_covered`` boundaries so models never
  over-rely on snapshots when specialized tools are needed.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
import threading
import unicodedata
from typing import Any

from .plus_api import save_json, tool
from .plus_observe import _BRIEF, _capture, _probe

_LOCK = threading.Lock()
_STORES: dict[str, dict[str, Any]] = {}
_MAX_ID_HISTORY = 64
_WINDOW_TURNS = 3

TOOLS = [
    tool(
        'get_live_snapshot',
        '只读实时中途快照：一次采集当前最新单位/城市/资源/外交/待决态，签发 snapshot_id 供下游顾问与写操作机械自动填参；'
        '同时输出最近 3 回合内每次写操作后的纵向列式演进路径（仅首行写字段名，后续同行正下方只列变动值）及显式 covered/not_covered 边界。'
        '纯辅助视图，不强制依赖，专项细节仍可随时直调对应工具。',
        {
            'include_threats': {'type': 'boolean', 'default': True, 'description': '是否扫描单位周边 2 格可见敌军数'},
            'include_structured': {'type': 'boolean', 'default': False, 'description': 'true 时额外附带完整结构化 current 字典'},
        },
    ),
]

COVERAGE = {
    'covered': [
        '回合/boot/阶段与 snapshot_id',
        '国情：金币(+净金)、信仰(+净信)、科研、文化、人口、城数、在研科技与市政(含余轮)、政策空槽、总督可用点、商路占用/容量、战略资源库存、先知点与门槛',
        '己方全部城市：名称、坐标、人口、住房、净粮、产能、忠诚、外墙最大血量、当前排产/项目与余轮、主流宗教',
        '己方全部单位：完整 unit_id、类型、坐标、移动力、血量、剩余攻击、ready/queued 姿态、可晋升标记(can_promote)、剩余充能、英雄余命、周边可见敌情',
        '已遇主要文明：是否交战、外交关系等级、科研与军力读数',
        '待决态势：阻塞项列表、打开中的弹窗、待回应外交会话与交易数',
        '最近 3 回合内每次 MCP 写操作后的纵向变动轨迹',
    ],
    'not_covered': {
        '地块六产出/归属/地形改良细节': 'get_map_view / inspect_tile',
        '单位具体可达格与路径': 'get_unit_reach / get_pathing_estimate',
        '单位合法攻击目标候选与战斗预览': 'get_unit_targets / preview_unit_order',
        '政策卡与科技/市政完整文案及解锁详情': 'get_policies / get_tech_civics / get_research_choices',
        '总督完整晋升树与候选总督': 'get_governors',
        '城邦使者分布与宗主竞争': 'get_city_states',
        '具体贸易路线候选目的地与产出': 'get_trade_destinations / get_trade_routes',
        '外交具体可交易物品与条款': 'get_trade_options / get_pending_trades / get_pending_diplomacy',
        '世界议会具体议案文本与投票': 'get_world_congress / get_council_panel',
        '伟人/英雄完整候选列表与合法激活格': 'get_great_people / get_heroes / get_gp_advisor',
    },
}

_SNAPSHOT_EXTRA = r'''
local function sfact(k, fn) read('snap.'..k, fn) end
sfact('faith_per_turn', function() return player:GetReligion():GetFaithYield() end)
sfact('open_policy_slots', function() return player:GetCulture():GetNumPolicySlotsOpen() end)
sfact('governor_points_free', function()
    local g = player:GetGovernors()
    return g:GetGovernorPoints() - g:GetGovernorPointsSpent()
end)
sfact('trade_cap', function() return player:GetTrade():GetOutgoingRouteCapacity() end)
sfact('trade_used', function()
    local n = 0
    for _, c in player:GetCities():Members() do n = n + #(c:GetTrade():GetOutgoingRoutes() or {}) end
    return n
end)
sfact('royal_society', function()
    local idx = GameInfo.Buildings.BUILDING_GOV_SCIENCE and GameInfo.Buildings.BUILDING_GOV_SCIENCE.Index
    if not idx then return false end
    for _, c in player:GetCities():Members() do
        if c:GetBuildings():HasBuilding(idx) then return true end
    end
    return false
end)
sfact('religion_created', function() return player:GetReligion():GetReligionTypeCreated() end)
sfact('prophet_points', function()
    local cls = GameInfo.GreatPersonClasses.GREAT_PERSON_CLASS_PROPHET
    return cls and player:GetGreatPeoplePoints():GetPointsTotal(cls.Index) or 0
end)
sfact('prophet_rate', function()
    local cls = GameInfo.GreatPersonClasses.GREAT_PERSON_CLASS_PROPHET
    return cls and player:GetGreatPeoplePoints():GetPointsPerTurn(cls.Index) or 0
end)
sfact('prophet_cost', function()
    local cls = GameInfo.GreatPersonClasses.GREAT_PERSON_CLASS_PROPHET
    if not cls then return nil end
    for _, e in ipairs(Game.GetGreatPeople():GetTimeline()) do
        if e.Class == cls.Index and (not e.Claimant or e.Claimant < 0 or e.Claimant == me) then return e.Cost end
    end
    return nil
end)
sfact('research_turns', function()
    local t = player:GetTechs()
    local cur = t:GetResearchingTech()
    return cur and cur >= 0 and t:GetTurnsLeft() or nil
end)
sfact('civic_turns', function()
    local c = player:GetCulture()
    local cur = c:GetProgressingCivic()
    return cur and cur >= 0 and c:GetTurnsLeft() or nil
end)
for row in GameInfo.Resources() do
    if row.ResourceClassType == 'RESOURCECLASS_STRATEGIC' then
        local amt = safe(function() return player:GetResources():GetResourceAmount(row.Index) end)
        if amt and amt > 0 then put('resources.'..row.ResourceType, amt) end
    end
end
for i = 0, 62 do
    if i ~= me and safe(function() return player:GetDiplomacy():HasMet(i) end) == true then
        local p = Players[i]
        if p and p:IsMajor() and p:IsAlive() then
            local k = 'diplomacy.'..i..'.'
            read(k..'war', function() return player:GetDiplomacy():IsAtWarWith(i) end)
            read(k..'relation', function()
                local st = p:GetDiplomaticAI():GetDiplomaticStateIndex(me)
                local row = st and GameInfo.DiplomaticStates[st]
                return row and row.StateType or nil
            end)
            read(k..'science', function() return p:GetTechs():GetScienceYield() end)
            read(k..'military', function() return p:GetStats():GetMilitaryStrength() end)
        end
    end
end
for _, c in player:GetCities():Members() do
    local k = 'cities.'..c:GetID()..'.'
    put(k..'x', c:GetX()); put(k..'y', c:GetY())
    read(k..'pop', function() return c:GetPopulation() end)
    read(k..'housing', function() return c:GetGrowth():GetHousing() end)
    read(k..'production', function() return c:GetYield(GameInfo.Yields.YIELD_PRODUCTION.Index) end)
    read(k..'loyalty', function() return c:GetCulturalIdentity():GetLoyalty() end)
    read(k..'queue_size', function() return c:GetBuildQueue():GetSize() end)
    read(k..'producing', function()
        local q = c:GetBuildQueue()
        if q:GetSize() <= 0 then return 'NONE' end
        local h = q:GetCurrentProductionTypeHash()
        if not h or h == 0 then return 'UNKNOWN' end
        local r = GameInfo.Units[h] or GameInfo.Buildings[h] or GameInfo.Districts[h] or GameInfo.Projects[h]
        return r and (r.UnitType or r.BuildingType or r.DistrictType or r.ProjectType) or 'UNKNOWN'
    end)
    read(k..'producing_turns', function()
        local q = c:GetBuildQueue()
        return q:GetSize() > 0 and q:GetTurnsLeft() or 0
    end)
    read(k..'walls', function()
        local cc = GameInfo.Districts.DISTRICT_CITY_CENTER
        if not cc then return 0 end
        for _, d in c:GetDistricts():Members() do
            if d:GetType() == cc.Index then return d:GetMaxDamage(DefenseTypes.DISTRICT_OUTER) or 0 end
        end
        return 0
    end)
    read(k..'majority', function()
        local id = c:GetReligion():GetMajorityReligion()
        if not id or id < 0 then return 'NONE' end
        local rel = GameInfo.Religions[id]
        if rel and rel.Pantheon == false then return rel.ReligionType end
        return 'NONE'
    end)
end
local vis = safe(function() return PlayersVisibility[me] end)
local promoCmd = UnitCommandTypes and UnitCommandTypes.PROMOTE or nil
for _, u in player:GetUnits():Members() do
    local k = 'units.'..u:GetID()..'.'
    put(k..'x', u:GetX()); put(k..'y', u:GetY())
    read(k..'max_moves', function() return u:GetMaxMoves() end)
    read(k..'attacks', function() return u:GetAttacksRemaining() end)
    read(k..'ready', function() return u:IsReadyToMove() end)
    read(k..'queued', function() return u:GetQueuedDestinationPlot() ~= -1 end)
    read(k..'can_promote', function() return promoCmd ~= nil and UnitManager.CanStartCommand(u, promoCmd, false, true) == true end)
    read(k..'charges', function()
        local b = safe(function() return u:GetBuildCharges() end) or 0
        if b > 0 then return b end
        return safe(function() return u:GetActionCharges() end) or 0
    end)
    if UnitPropertyKeys and UnitPropertyKeys.LifespanRemaining then
        local life = safe(function() return u:GetProperty(UnitPropertyKeys.LifespanRemaining) end)
        if type(life) == 'number' then put(k..'hero_lifespan', life) end
    end
    if __INCLUDE_THREATS__ and vis and vis.IsVisible and vis.IsUnitVisible then
        local adj = 0
        local ux, uy = u:GetX(), u:GetY()
        for dx = -2, 2 do for dy = -2, 2 do
            local pl = Map.GetPlot(ux + dx, uy + dy)
            if pl and vis:IsVisible(pl:GetX(), pl:GetY()) and Map.GetPlotDistance(ux, uy, pl:GetX(), pl:GetY()) <= 2 then
                for _, v in pairs(Units.GetUnitsInPlotLayerID(pl:GetX(), pl:GetY(), MapLayers.ANY) or {}) do
                    if vis:IsUnitVisible(v) and v:GetOwner() ~= me and (v:GetOwner() == 63 or player:GetDiplomacy():IsAtWarWith(v:GetOwner())) then
                        adj = adj + 1
                    end
                end
            end
        end end
        if adj > 0 then put(k..'nearby_enemies', adj) end
    end
end
local openPopups = {}
local checkPopups = {'TechCivicCompletedPopup','BoostUnlockedPopup','HeroesPopup','SecretSocietyPopup',
    'CreateCorporationPopup','NaturalDisasterPopup','NaturalWonderPopup','WonderBuiltPopup',
    'DiplomacyActionView','DiplomacyDealView','WorldCongressPopup','WorldCongressIntro','HistoricMoments'}
for _, pname in ipairs(checkPopups) do
    local c = safe(function() return ContextPtr:LookUpControl('/InGame/'..pname) end)
    if c and safe(function() return c:IsHidden() end) == false then
        openPopups[#openPopups + 1] = pname
    end
end
put('pending.open_popups', table.concat(openPopups, ','))
'''


def _display_width(text: str) -> int:
    w = 0
    for ch in text:
        w += 2 if unicodedata.east_asian_width(ch) in ('F', 'W') else 1
    return w


def _pad_right(text: str, target_width: int) -> str:
    pad = target_width - _display_width(text)
    return text + (' ' * max(0, pad))


def _fmt_num(v: Any) -> str:
    if v is None:
        return '-'
    if isinstance(v, bool):
        return '1' if v else '0'
    if isinstance(v, float):
        return str(int(v)) if v.is_integer() else f'{v:.1f}'
    return str(v)


def _fmt_research(name: Any, turns: Any) -> str:
    if not name or name == 'NONE':
        return 'NONE'
    short = str(name).replace('TECH_', '').replace('CIVIC_', '')
    if isinstance(turns, (int, float)) and turns > 0:
        return f'{short}({int(turns)}T)'
    return short


def render_columnar_block(
    columns: list[tuple[str, str]],
    baseline_label: str,
    baseline_row: dict[str, Any],
    event_rows: list[tuple[str, dict[str, Any]]],
    gap: int = 4,
) -> str:
    """Render user's vertical evolution layout with zero repeated field names.

    Line 1:  <baseline_label>  <label1>：<val1>    <label2>：<val2> ...
    Line k:  <event_label>              <new1>              <new2>
    Only changed fields appear on event lines, aligned directly beneath the
    value start position of Line 1 using East-Asian display width.
    """
    if not columns:
        return ''
    all_labels = [baseline_label] + [lbl for lbl, _ in event_rows]
    label_col_w = max(_display_width(x) for x in all_labels) + 3

    # Pre-format strings per column and find maximum value width per column.
    col_specs: list[tuple[str, str, int, int]] = []  # (key, prefix, val_offset_in_col, total_col_w)
    base_vals: dict[str, str] = {}
    ev_vals: list[dict[str, str]] = [{} for _ in event_rows]

    for key, title in columns:
        prefix = f'{title}：'
        b_str = str(baseline_row.get(key, '-'))
        base_vals[key] = b_str
        max_v_w = _display_width(b_str)
        for idx, (_, diff) in enumerate(event_rows):
            if key in diff:
                v_str = str(diff[key])
                ev_vals[idx][key] = v_str
                max_v_w = max(max_v_w, _display_width(v_str))
        p_w = _display_width(prefix)
        col_specs.append((key, prefix, p_w, p_w + max_v_w + gap))

    # Build baseline line
    lines: list[str] = []
    cur = _pad_right(baseline_label, label_col_w)
    for key, prefix, _pw, total_w in col_specs:
        cell = prefix + base_vals[key]
        cur += _pad_right(cell, total_w)
    lines.append(cur.rstrip())

    # Build event lines (skip rows where none of this block's columns changed)
    for idx, (ev_label, _) in enumerate(event_rows):
        row_map = ev_vals[idx]
        if not row_map:
            continue
        cur = _pad_right(ev_label, label_col_w)
        for key, _prefix, p_w, total_w in col_specs:
            if key in row_map:
                cell = (' ' * p_w) + row_map[key]
                cur += _pad_right(cell, total_w)
            else:
                cur += ' ' * total_w
        lines.append(cur.rstrip())

    return '\n'.join(lines)


def _overview_row(snap: dict[str, Any]) -> dict[str, str]:
    o = snap.get('overview') or {}
    s = snap.get('snap') or {}
    return {
        'gold': _fmt_num(o.get('gold')),
        'gpt': _fmt_num(o.get('gold_per_turn')),
        'faith': _fmt_num(o.get('faith')),
        'sci': _fmt_num(o.get('science')),
        'cul': _fmt_num(o.get('culture')),
        'pop': _fmt_num(o.get('population')),
        'cities': _fmt_num(o.get('city_count')),
        'tech': _fmt_research(o.get('research'), s.get('research_turns')),
        'civic': _fmt_research(o.get('civic'), s.get('civic_turns')),
    }


def _unit_row(u: dict[str, Any]) -> dict[str, str]:
    x, y = u.get('x'), u.get('y')
    pos = f'{x},{y}' if x is not None and y is not None else '-'
    mv = f'{_fmt_num(u.get("moves"))}/{_fmt_num(u.get("max_moves"))}' if u.get('max_moves') is not None else _fmt_num(u.get('moves'))
    st = 'ready' if u.get('ready') else ('queued' if u.get('queued') else 'done')
    if u.get('can_promote'):
        st += '+PROMO'
    return {
        'pos': pos,
        'hp': _fmt_num(u.get('hp')),
        'mv': mv,
        'atk': _fmt_num(u.get('attacks')),
        'st': st,
    }


def _city_row(c: dict[str, Any]) -> dict[str, str]:
    prod = _fmt_research(c.get('producing'), c.get('producing_turns'))
    return {
        'pop': _fmt_num(c.get('pop')),
        'house': _fmt_num(c.get('housing')),
        'food': _fmt_num(c.get('food_surplus')),
        'prod': _fmt_num(c.get('production')),
        'wall': _fmt_num(c.get('walls')),
        'build': prod,
    }


def _dict_diff(old: dict[str, str], new: dict[str, str]) -> dict[str, str]:
    return {k: v for k, v in new.items() if old.get(k) != v}


def _store_path(data_dir: Path, boot: str) -> Path:
    safe_boot = re.sub(r'[^a-f0-9_-]', '_', str(boot or 'unknown'))[:48]
    return data_dir / 'snapshots' / f'{safe_boot}.json'


def _load_store(data_dir: Path, boot: str) -> dict[str, Any]:
    if boot in _STORES:
        return _STORES[boot]
    path = _store_path(data_dir, boot)
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding='utf-8'))
            if isinstance(loaded, dict) and loaded.get('boot') == boot:
                _STORES[boot] = loaded
                return loaded
        except Exception:
            pass
    store: dict[str, Any] = {
        'boot': boot,
        'seq': 0,
        'window_start_turn': None,
        'baseline_label': None,
        'baseline': None,
        'events': [],
        'latest_id': None,
        'latest': None,
        'by_id': {},
    }
    _STORES[boot] = store
    return store


def _save_store(data_dir: Path, store: dict[str, Any]) -> None:
    if not data_dir:
        return
    try:
        # Keep by_id bounded before persisting
        by_id = store.get('by_id') or {}
        if len(by_id) > _MAX_ID_HISTORY:
            keys = list(by_id.keys())[-_MAX_ID_HISTORY:]
            store['by_id'] = {k: by_id[k] for k in keys}
        save_json(_store_path(data_dir, store['boot']), store)
    except Exception:
        pass


def _trim_window(store: dict[str, Any], current_turn: int) -> None:
    """Keep strictly the last 3 turns [current_turn-2 .. current_turn]."""
    min_turn = max(0, current_turn - (_WINDOW_TURNS - 1))
    if store['baseline'] is None:
        return
    base_turn = store['baseline'].get('turn', current_turn)
    if base_turn >= min_turn:
        return
    # Advance baseline by folding events older than min_turn into baseline state.
    base_ov = dict(store['baseline']['overview'])
    base_units = {k: dict(v) for k, v in store['baseline']['units'].items()}
    base_cities = {k: dict(v) for k, v in store['baseline']['cities'].items()}
    kept: list[dict[str, Any]] = []
    new_base_turn = base_turn
    for ev in store['events']:
        if ev['turn'] < min_turn:
            new_base_turn = max(new_base_turn, ev['turn'])
            base_ov.update(ev.get('overview') or {})
            for uid, ud in (ev.get('units') or {}).items():
                base_units.setdefault(uid, {}).update(ud)
            for cid, cd in (ev.get('cities') or {}).items():
                base_cities.setdefault(cid, {}).update(cd)
        else:
            kept.append(ev)
    store['baseline'] = {
        'turn': max(min_turn, new_base_turn),
        'overview': base_ov,
        'units': base_units,
        'cities': base_cities,
    }
    store['baseline_label'] = f'T{store["baseline"]["turn"]}#0 baseline'
    store['window_start_turn'] = store['baseline']['turn']
    store['events'] = kept


def _compact_frozen(snap: dict[str, Any]) -> dict[str, Any]:
    """Frozen subset stored per snapshot_id for optimistic locking & auto-fill."""
    units = {}
    for uid, u in (snap.get('units') or {}).items():
        units[str(uid)] = {
            'x': u.get('x'), 'y': u.get('y'), 'moves': u.get('moves'),
            'max_moves': u.get('max_moves'), 'hp': u.get('hp'), 'attacks': u.get('attacks'),
            'ready': u.get('ready'), 'queued': u.get('queued'), 'type': u.get('type'),
            'charges': u.get('charges'), 'can_promote': u.get('can_promote'),
            'hero_lifespan': u.get('hero_lifespan'),
        }
    cities = {}
    for cid, c in (snap.get('cities') or {}).items():
        cities[str(cid)] = {
            'name': c.get('name'), 'x': c.get('x'), 'y': c.get('y'),
            'pop': c.get('pop'), 'housing': c.get('housing'),
            'production': c.get('production'), 'food_surplus': c.get('food_surplus'),
            'loyalty': c.get('loyalty'), 'loyalty_per_turn': c.get('loyalty_per_turn'),
            'walls': c.get('walls'), 'producing': c.get('producing'),
            'producing_turns': c.get('producing_turns'), 'majority': c.get('majority'),
        }
    return {
        'boot': snap['game'].get('boot'),
        'turn': snap['turn'],
        'phase': snap.get('phase'),
        'overview': snap.get('overview') or {},
        'snap': snap.get('snap') or {},
        'resources': snap.get('resources') or {},
        'diplomacy': snap.get('diplomacy') or {},
        'pending': snap.get('pending') or {},
        'units': units,
        'cities': cities,
    }


def record_snapshot(data_dir: Path, snap: dict[str, Any], event_tool: str = 'snapshot') -> tuple[str, dict[str, Any]]:
    """Ingest a live snapshot, append diff event if changed, persist, return (snapshot_id, store)."""
    boot = str((snap.get('game') or {}).get('boot') or 'local')
    turn = int(snap.get('turn') or 0)
    with _LOCK:
        store = _load_store(data_dir, boot)
        cur_ov = _overview_row(snap)
        cur_units = {str(uid): _unit_row(u) for uid, u in (snap.get('units') or {}).items()}
        cur_cities = {str(cid): _city_row(c) for cid, c in (snap.get('cities') or {}).items()}

        if store['baseline'] is None or (store['latest'] and store['latest'].get('turn', 0) > turn):
            # New game or reload/rewind -> start fresh baseline
            store['seq'] = 0
            store['events'] = []
            store['baseline'] = {
                'turn': turn,
                'overview': cur_ov,
                'units': cur_units,
                'cities': cur_cities,
            }
            store['baseline_label'] = f'T{turn}#0 baseline'
            store['window_start_turn'] = turn
        else:
            prev = store['latest']
            prev_ov = _overview_row(prev) if prev else {}
            prev_units = {str(uid): _unit_row(u) for uid, u in ((prev or {}).get('units') or {}).items()}
            prev_cities = {str(cid): _city_row(c) for cid, c in ((prev or {}).get('cities') or {}).items()}

            ov_diff = _dict_diff(prev_ov, cur_ov)
            u_diffs = {}
            for uid, urow in cur_units.items():
                d = _dict_diff(prev_units.get(uid, {}), urow)
                if d:
                    u_diffs[uid] = d
            for uid in prev_units:
                if uid not in cur_units:
                    u_diffs[uid] = {'st': 'GONE'}
            c_diffs = {}
            for cid, crow in cur_cities.items():
                d = _dict_diff(prev_cities.get(cid, {}), crow)
                if d:
                    c_diffs[cid] = d

            if ov_diff or u_diffs or c_diffs:
                turn_events = sum(1 for e in store['events'] if e['turn'] == turn)
                label = f'T{turn}#{turn_events + 1} {event_tool}'
                store['events'].append({
                    'label': label,
                    'turn': turn,
                    'tool': event_tool,
                    'overview': ov_diff,
                    'units': u_diffs,
                    'cities': c_diffs,
                })
            _trim_window(store, turn)

        store['seq'] += 1
        sid = f's_t{turn}_{store["seq"]:02d}'
        frozen = _compact_frozen(snap)
        store['latest_id'] = sid
        store['latest'] = frozen
        store['by_id'][sid] = frozen
        _save_store(data_dir, store)
        return sid, store


def record_write_delta(
    data_dir: Path,
    boot: str,
    turn: int,
    tool_name: str,
    *,
    unit_id: int | None = None,
    unit_after: dict[str, Any] | None = None,
    city_id: int | None = None,
    city_patch: dict[str, Any] | None = None,
    overview_patch: dict[str, Any] | None = None,
) -> str | None:
    """Fast in-memory + disk chain update after a write tool succeeds (zero extra Tuner RTT)."""
    if not boot:
        return None
    with _LOCK:
        store = _load_store(data_dir, boot)
        if store['latest'] is None:
            return None
        latest = json.loads(json.dumps(store['latest']))
        latest['turn'] = turn

        ov_diff: dict[str, str] = {}
        u_diffs: dict[str, dict[str, str]] = {}
        c_diffs: dict[str, dict[str, str]] = {}

        if overview_patch:
            prev_ov = _overview_row(latest)
            latest['overview'].update(overview_patch)
            ov_diff = _dict_diff(prev_ov, _overview_row(latest))

        if unit_id is not None and unit_after:
            uid_s = str(unit_id)
            prev_u = dict(latest['units'].get(uid_s) or {})
            prev_row = _unit_row(prev_u) if prev_u else {}
            if unit_after.get('present') is False:
                latest['units'].pop(uid_s, None)
                u_diffs[uid_s] = {'st': 'GONE'}
            else:
                for k in ('x', 'y', 'moves', 'hp', 'attacks', 'ready'):
                    if k in unit_after and unit_after[k] is not None:
                        prev_u[k] = unit_after[k]
                if 'queued' in unit_after:
                    prev_u['queued'] = unit_after['queued'] not in (None, False, -1)
                latest['units'][uid_s] = prev_u
                d = _dict_diff(prev_row, _unit_row(prev_u))
                if d:
                    u_diffs[uid_s] = d

        if city_id is not None and city_patch:
            cid_s = str(city_id)
            prev_c = dict(latest['cities'].get(cid_s) or {})
            prev_row = _city_row(prev_c) if prev_c else {}
            prev_c.update(city_patch)
            latest['cities'][cid_s] = prev_c
            d = _dict_diff(prev_row, _city_row(prev_c))
            if d:
                c_diffs[cid_s] = d

        if ov_diff or u_diffs or c_diffs:
            turn_events = sum(1 for e in store['events'] if e['turn'] == turn)
            store['events'].append({
                'label': f'T{turn}#{turn_events + 1} {tool_name}',
                'turn': turn,
                'tool': tool_name,
                'overview': ov_diff,
                'units': u_diffs,
                'cities': c_diffs,
            })
            _trim_window(store, turn)

        store['seq'] += 1
        sid = f's_t{turn}_{store["seq"]:02d}'
        store['latest_id'] = sid
        store['latest'] = latest
        store['by_id'][sid] = latest
        _save_store(data_dir, store)
        return sid


def lookup_snapshot(data_dir: Path, snapshot_id: str, boot: str | None = None) -> dict[str, Any]:
    """Retrieve a frozen snapshot by snapshot_id (supports reconnect recovery from disk)."""
    with _LOCK:
        for b, store in _STORES.items():
            if boot and b != boot:
                continue
            if snapshot_id in store.get('by_id', {}):
                return store['by_id'][snapshot_id]
        # Fallback: scan persisted snapshot files on disk
        snap_dir = data_dir / 'snapshots'
        if snap_dir.is_dir():
            files = [snap_dir / f'{boot}.json'] if boot else sorted(snap_dir.glob('*.json'), key=lambda p: p.stat().st_mtime, reverse=True)
            for path in files:
                if not path.is_file():
                    continue
                try:
                    store = json.loads(path.read_text(encoding='utf-8'))
                    if isinstance(store, dict) and snapshot_id in store.get('by_id', {}):
                        _STORES[store['boot']] = store
                        return store['by_id'][snapshot_id]
                except Exception:
                    continue
    raise ValueError(f'STALE_SNAPSHOT: 未找到 snapshot_id={snapshot_id}，请先调用 get_live_snapshot() 刷新')


def format_store_timeline(store: dict[str, Any]) -> str:
    """Render overview + active units + cities in Q15 vertical evolution layout."""
    base = store.get('baseline')
    latest = store.get('latest') or {}
    if not base:
        return '(no snapshot data)'
    events = store.get('events') or []
    parts: list[str] = []

    win_lo = base.get('turn', latest.get('turn', 0))
    win_hi = latest.get('turn', win_lo)
    parts.append(f'[快照 {store.get("latest_id")} | boot={store.get("boot")} | 演进窗口 T{win_lo}–T{win_hi}]')

    # 1. Overview evolution block
    ov_cols = [
        ('gold', '金币'), ('gpt', '净金'), ('faith', '信仰'),
        ('sci', '科研'), ('cul', '文化'), ('pop', '人口'),
        ('cities', '城数'), ('tech', '科技'), ('civic', '市政'),
    ]
    ov_events = [(e['label'], e.get('overview') or {}) for e in events]
    parts.append(render_columnar_block(ov_cols, store['baseline_label'], base['overview'], ov_events))

    # 2. City evolution blocks (compact per city)
    city_ids = sorted(set(base['cities']) | set((latest.get('cities') or {}).keys()), key=lambda x: int(x) if x.isdigit() else 0)
    if city_ids:
        parts.append('\n[城市演进]')
        c_cols = [('pop', '人口'), ('house', '住房'), ('food', '净粮'), ('prod', '产能'), ('wall', '城墙'), ('build', '生产')]
        for cid in city_ids:
            cname = ((latest.get('cities') or {}).get(cid) or {}).get('name') or f'city_{cid}'
            b_row = base['cities'].get(cid) or _city_row((latest.get('cities') or {}).get(cid, {}))
            c_evs = [(e['label'], (e.get('cities') or {}).get(cid, {})) for e in events if cid in (e.get('cities') or {})]
            parts.append(render_columnar_block(c_cols, f'{cname}({cid})', b_row, c_evs, gap=3))

    # 3. Unit evolution blocks
    unit_ids = sorted(set(base['units']) | set((latest.get('units') or {}).keys()), key=lambda x: int(x) if x.isdigit() else 0)
    if unit_ids:
        parts.append('\n[单位演进]')
        u_cols = [('pos', '坐标'), ('hp', 'HP'), ('mv', '移动'), ('atk', '攻击'), ('st', '状态')]
        for uid in unit_ids:
            uinfo = (latest.get('units') or {}).get(uid) or {}
            utype = str(uinfo.get('type') or '').replace('UNIT_', '') or 'UNIT'
            b_row = base['units'].get(uid) or _unit_row(uinfo)
            u_evs = [(e['label'], (e.get('units') or {}).get(uid, {})) for e in events if uid in (e.get('units') or {})]
            parts.append(render_columnar_block(u_cols, f'{utype}({uid})', b_row, u_evs, gap=3))

    # 4. Pending / diplomacy summary (concise current state)
    pend = latest.get('pending') or {}
    dip = latest.get('diplomacy') or {}
    wars = [pid for pid, r in dip.items() if r.get('war')]
    hostiles = [f'{pid}:{r.get("relation")}' for pid, r in dip.items() if not r.get('war') and r.get('relation') in ('DIPLO_STATE_UNFRIENDLY', 'DIPLO_STATE_DENOUNCED')]
    popups = pend.get('open_popups') or ''
    if wars or hostiles or popups:
        parts.append(f'\n[态势速览] 交战={wars or "无"} | 不友善/谴责={hostiles or "无"} | 打开弹窗={popups or "无"}')

    return '\n'.join(parts)


def capture_live_snapshot(api: Any, *, include_threats: bool = True, event_tool: str = 'get_live_snapshot') -> tuple[str, dict[str, Any], dict[str, Any]]:
    """Run one InGame read-only probe, record into 3-turn store, return (snapshot_id, frozen, store)."""
    lua = _BRIEF + '\n' + _SNAPSHOT_EXTRA.replace('__INCLUDE_THREATS__', 'true' if include_threats else 'false')

    def collect(s):
        return _probe(api, s, lua)

    raw = _capture(api, collect)
    sid, store = record_snapshot(api.data, raw, event_tool=event_tool)
    return sid, store['latest'], store


def resolve_snapshot(api: Any, snapshot_id: str | None = None) -> tuple[dict[str, Any], str]:
    """Fetch frozen snapshot by ID, or capture a fresh live snapshot when snapshot_id is omitted."""
    if snapshot_id:
        return lookup_snapshot(api.data, snapshot_id), snapshot_id
    sid, frozen, _ = capture_live_snapshot(api, include_threats=False, event_tool='auto_fill')
    return frozen, sid


def dispatch(name: str, args: dict[str, Any], api: Any) -> dict[str, Any]:
    if name != 'get_live_snapshot':
        raise ValueError('未知快照工具')
    include_threats = bool(args.get('include_threats', True))
    include_structured = bool(args.get('include_structured', False))
    sid, frozen, store = capture_live_snapshot(api, include_threats=include_threats)
    out: dict[str, Any] = {
        'snapshot_id': sid,
        'boot': frozen['boot'],
        'turn': frozen['turn'],
        'phase': frozen['phase'],
        'window_turns': [store['baseline']['turn'], frozen['turn']] if store.get('baseline') else [frozen['turn'], frozen['turn']],
        'events_in_window': len(store.get('events') or []),
        'timeline': format_store_timeline(store),
        'coverage': COVERAGE,
        'observed_at': datetime.now(timezone.utc).isoformat(),
    }
    if include_structured:
        out['current'] = frozen
    return out
