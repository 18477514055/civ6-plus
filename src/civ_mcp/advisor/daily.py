"""Four high-frequency daily gameplay advisors designed for novice AI players (v3.0.0).

1. ``advisor_policies``  — optimal policy card slot assignment + unlock cost ROI
2. ``advisor_research``  — tech/civic Top-3 routing + Eureka/Inspiration overflow guard
3. ``advisor_builders``  — builder improvement/repair/chop priority avoiding visible enemies
4. ``advisor_diplomacy`` — surplus luxury/strategic resource monetization + city-state envoys

All probes are Lua 5.1 compatible, read-only (strict zero auto-agency), require
zero hand-copied fields, and honor manual overrides.
"""
from __future__ import annotations

from collections import defaultdict
import math
from typing import Any

from ..plus.plus_api import tool
from ..plus.plus_observe import _capture, _probe
from . import coach

# ---------------------------------------------------------------------------
# 1. advisor_policies — Policy Slot Optimization Engine
# ---------------------------------------------------------------------------

_POLICIES_LUA = r'''
local cul = player:GetCulture()
local govIdx = safe(function() return cul:GetCurrentGovernment() end)
local numSlots = safe(function() return cul:GetNumPolicySlots() end) or 0
put('pol.gov_idx', govIdx)
if govIdx and govIdx >= 0 and GameInfo.Governments[govIdx] then
    put('pol.gov_type', GameInfo.Governments[govIdx].GovernmentType)
    read('pol.gov_name', function() return Locale.Lookup(GameInfo.Governments[govIdx].Name) end)
end
put('pol.num_slots', numSlots)
read('pol.free_change', function() return cul:GetCostToUnlockPolicies() == 0 end)
read('pol.unlock_cost', function() return cul:GetCostToUnlockPolicies() end)
read('pol.gold', function() return player:GetTreasury():GetGoldBalance() end)
read('pol.faith', function() return player:GetReligion():GetFaithBalance() end)
read('pol.pantheon', function() return player:GetReligion():GetPantheon() end)

local slotNames = {[0]='SLOT_ECONOMIC', [1]='SLOT_MILITARY', [2]='SLOT_DIPLOMATIC', [3]='SLOT_WILDCARD', [4]='SLOT_WILDCARD'}
for s = 0, numSlots - 1 do
    local st = safe(function() return cul:GetSlotType(s) end)
    local sDef = st and GameInfo.GovernmentSlots and GameInfo.GovernmentSlots[st]
    local sType = (sDef and sDef.GovernmentSlotType) or slotNames[st] or ('SLOT_' .. tostring(st))
    local pIdx = safe(function() return cul:GetSlotPolicy(s) end) or -1
    local pType = 'NONE'
    if pIdx >= 0 and GameInfo.Policies[pIdx] then pType = GameInfo.Policies[pIdx].PolicyType end
    put('pol.slots.' .. s .. '.slot_type', sType)
    put('pol.slots.' .. s .. '.current', pType)
end

local aIdx = 0
for row in GameInfo.Policies() do
    if safe(function() return cul:IsPolicyUnlocked(row.Index) end) == true then
        aIdx = aIdx + 1
        local k = 'pol.avail.' .. aIdx .. '.'
        put(k .. 'type', row.PolicyType)
        put(k .. 'slot_type', row.GovernmentSlotType or 'SLOT_WILDCARD')
        read(k .. 'name', function() return Locale.Lookup(row.Name) end)
    end
end
put('pol.avail_count', aIdx)

-- Gather empire economy context for concrete scoring
local cityCount = 0
local buildSettlers, buildBuilders, buildMil, buildWonders, buildNaval = 0, 0, 0, 0, 0
local routes = 0
local campusCnt, commCnt, indCnt, harborCnt, holyCnt, theaterCnt = 0, 0, 0, 0, 0, 0
for _, c in player:GetCities():Members() do
    cityCount = cityCount + 1
    routes = routes + #(safe(function() return c:GetTrade():GetOutgoingRoutes() end) or {})
    local q = safe(function() return c:GetBuildQueue() end)
    if q and q:GetSize() > 0 then
        local h = safe(function() return q:GetCurrentProductionTypeHash() end)
        if h and h ~= 0 then
            local u = GameInfo.Units[h]
            local b = GameInfo.Buildings[h]
            if u then
                if u.UnitType == 'UNIT_SETTLER' then buildSettlers = buildSettlers + 1
                elseif u.UnitType == 'UNIT_BUILDER' then buildBuilders = buildBuilders + 1
                elseif u.Domain == 'DOMAIN_SEA' and (u.Combat or 0) > 0 then buildNaval = buildNaval + 1
                elseif math.max(u.Combat or 0, u.RangedCombat or 0, u.Bombard or 0) > 0 then buildMil = buildMil + 1 end
            elseif b and b.IsWonder then
                buildWonders = buildWonders + 1
            end
        end
    end
    for _, d in c:GetDistricts():Members() do
        local dr = GameInfo.Districts[d:GetType()]
        if dr and d:IsComplete() then
            local dt = dr.DistrictType
            if dt == 'DISTRICT_CAMPUS' or dr.Replaces == 'DISTRICT_CAMPUS' then campusCnt = campusCnt + 1
            elseif dt == 'DISTRICT_COMMERCIAL_HUB' or dr.Replaces == 'DISTRICT_COMMERCIAL_HUB' then commCnt = commCnt + 1
            elseif dt == 'DISTRICT_INDUSTRIAL_ZONE' or dr.Replaces == 'DISTRICT_INDUSTRIAL_ZONE' then indCnt = indCnt + 1
            elseif dt == 'DISTRICT_HARBOR' or dr.Replaces == 'DISTRICT_HARBOR' then harborCnt = harborCnt + 1
            elseif dt == 'DISTRICT_HOLY_SITE' or dr.Replaces == 'DISTRICT_HOLY_SITE' then holyCnt = holyCnt + 1
            elseif dt == 'DISTRICT_THEATER' or dr.Replaces == 'DISTRICT_THEATER' then theaterCnt = theaterCnt + 1 end
        end
    end
end
local unitCount, scoutCount, maintUnits = 0, 0, 0
for _, u in player:GetUnits():Members() do
    unitCount = unitCount + 1
    local dr = GameInfo.Units[u:GetType()]
    if dr then
        if dr.PromotionClass == 'PROMOTION_CLASS_RECON' then scoutCount = scoutCount + 1 end
        if (dr.Maintenance or 0) > 0 then maintUnits = maintUnits + 1 end
    end
end
local atWar = false
for i = 0, 62 do
    if i ~= me and safe(function() return player:GetDiplomacy():IsAtWarWith(i) end) == true then atWar = true; break end
end
put('ctx.cities', cityCount)
put('ctx.routes', routes)
put('ctx.units', unitCount)
put('ctx.scouts', scoutCount)
put('ctx.maint_units', maintUnits)
put('ctx.at_war', atWar)
put('ctx.build_settlers', buildSettlers)
put('ctx.build_builders', buildBuilders)
put('ctx.build_mil', buildMil)
put('ctx.build_wonders', buildWonders)
put('ctx.build_naval', buildNaval)
put('ctx.campus', campusCnt)
put('ctx.commercial', commCnt)
put('ctx.industrial', indCnt)
put('ctx.harbor', harborCnt)
put('ctx.holy', holyCnt)
put('ctx.theater', theaterCnt)
read('ctx.turn', function() return Game.GetCurrentGameTurn() end)
'''


def _score_policy(ptype: str, ctx: dict[str, Any], focus: str) -> tuple[float, str, bool]:
    """Return (score, explanation, modeled)."""
    c = int(ctx.get('cities') or 1)
    routes = int(ctx.get('routes') or 0)
    maint = int(ctx.get('maint_units') or 0)
    scouts = int(ctx.get('scouts') or 0)
    turn = int(ctx.get('turn') or 1)
    at_war = bool(ctx.get('at_war'))
    b_set = int(ctx.get('build_settlers') or 0)
    b_bld = int(ctx.get('build_builders') or 0)
    b_mil = int(ctx.get('build_mil') or 0)
    b_wnd = int(ctx.get('build_wonders') or 0)
    b_nav = int(ctx.get('build_naval') or 0)
    campus = int(ctx.get('campus') or 0)
    comm = int(ctx.get('commercial') or 0)
    ind = int(ctx.get('industrial') or 0)
    harbor = int(ctx.get('harbor') or 0)
    holy = int(ctx.get('holy') or 0)
    theater = int(ctx.get('theater') or 0)
    no_pantheon = ctx.get('pantheon', -1) in (None, -1)

    # Core high-impact policies modeled explicitly
    if ptype == 'POLICY_GOD_KING':
        return (92.0 if no_pantheon else 8.0, '尚未创万神殿，+1金+1信保首万神殿' if no_pantheon else '已创万神殿，收益过低应换下', True)
    if ptype == 'POLICY_URBAN_PLANNING':
        return (55.0 + min(20.0, c * 4.0) if turn <= 90 else 25.0 + c * 1.5, f'全帝国 {c} 城各 +1 锤（早中期稳定神卡）', True)
    if ptype == 'POLICY_COLONIZATION':
        return (95.0 if b_set > 0 else 18.0, f'当前 {b_set} 城在造开拓者，+50% 产能加速' if b_set > 0 else '当前无城造开拓者，可先换其他经济卡', True)
    if ptype == 'POLICY_ILKUM':
        return (85.0 if b_bld > 0 else 15.0, f'当前 {b_bld} 城在造建造者，+30% 产能加速' if b_bld > 0 else '当前无城造建造者', True)
    if ptype in ('POLICY_SERFDOM', 'POLICY_PUBLIC_WORKS'):
        bonus = 18.0 if ptype == 'POLICY_PUBLIC_WORKS' else 0.0
        return (96.0 + bonus if b_bld > 0 else 36.0 + bonus, f'新建造者 +2 次数（当前 {b_bld} 城在造建造者，核心必插）', True)
    if ptype == 'POLICY_CORVEE' or ptype == 'POLICY_GOTHIC_ARCHITECTURE' or ptype == 'POLICY_SKYSCRAPERS':
        return (82.0 if b_wnd > 0 else 10.0, f'当前 {b_wnd} 城在造奇观，+15% 奇观加速' if b_wnd > 0 else '当前无城造奇观', True)
    if ptype == 'POLICY_DISCIPLINE':
        return (78.0 if turn <= 70 else 22.0, '早期清蛮族 +5 战斗力（开荒必插）' if turn <= 70 else '中后期蛮族威胁下降', True)
    if ptype == 'POLICY_SURVEY':
        return (62.0 if (turn <= 45 and scouts > 0) else 12.0, f'有 {scouts} 支侦察单位探索期翻倍经验' if scouts > 0 else '无侦察收益', True)
    if ptype in ('POLICY_AGOGE', 'POLICY_FEUDAL_CONTRACT', 'POLICY_GRANDE_ARMEE', 'POLICY_MILITARY_FIRST'):
        return (88.0 if (b_mil > 0 or at_war) else 20.0, f'当前 {b_mil} 城在造陆军/备战，+50% 军产加速', True)
    if ptype in ('POLICY_MANEUVER', 'POLICY_CHIVALRY', 'POLICY_LIGHTNING_WARFARE'):
        return (72.0 if (b_mil > 0 or at_war) else 16.0, '骑兵/装甲单位 +50% 加速', True)
    if ptype in ('POLICY_MARITIME_INDUSTRIES', 'POLICY_PRESS_GANGS', 'POLICY_INTERNATIONAL_WATERS'):
        return (80.0 if b_nav > 0 else 8.0, f'当前 {b_nav} 城造海军，+100% 海军加速', True)
    if ptype in ('POLICY_CONSCRIPTION', 'POLICY_LEVEE_EN_MASSE'):
        save = maint * (2 if ptype == 'POLICY_LEVEE_EN_MASSE' else 1)
        return (35.0 + min(60.0, save * 4.5), f'预计每回合省约 {save} 金维护费（{maint} 支计费单位）', True)
    if ptype == 'POLICY_PROFESSIONAL_ARMY':
        return (70.0 if at_war else 28.0, '单位升级半价（集中升级当回合插，升完换下）', True)
    if ptype == 'POLICY_NATURAL_PHILOSOPHY':
        return (40.0 + campus * 14.0 + (15.0 if focus == 'science' else 0.0), f'{campus} 座学院相邻科研翻倍', True)
    if ptype == 'POLICY_FIVE_YEAR_PLAN':
        return (55.0 + (campus + ind) * 14.0, f'{campus} 学院 + {ind} 工业区相邻双翻倍（顶级神卡）', True)
    if ptype == 'POLICY_CRAFTSMEN':
        return (38.0 + ind * 14.0, f'{ind} 座工业区相邻产能翻倍', True)
    if ptype == 'POLICY_TOWN_CHARTERS':
        return (32.0 + comm * 12.0, f'{comm} 座商业中心相邻金币翻倍', True)
    if ptype == 'POLICY_NAVAL_INFRASTRUCTURE':
        return (30.0 + harbor * 12.0, f'{harbor} 座港口相邻金币翻倍', True)
    if ptype == 'POLICY_SCRIPTURE':
        return (30.0 + holy * 13.0 + (18.0 if focus == 'religion' else 0.0), f'{holy} 座圣地相邻信仰翻倍', True)
    if ptype == 'POLICY_AESTHETICS':
        return (30.0 + theater * 13.0 + (18.0 if focus == 'culture' else 0.0), f'{theater} 座剧场相邻文化翻倍', True)
    if ptype == 'POLICY_CARAVANSARIES':
        return (28.0 + routes * 11.0, f'{routes} 条商路各 +2 金（共 +{routes*2} 金/回合）', True)
    if ptype == 'POLICY_TRIANGULAR_TRADE':
        return (38.0 + routes * 14.0, f'{routes} 条商路各 +4 金 +1 信', True)
    if ptype == 'POLICY_RATIONALISM':
        return (42.0 + campus * 13.0 + (15.0 if focus == 'science' else 0.0), f'{campus} 座学院建筑科研加成（核对人口≥15或相邻≥4）', True)
    if ptype == 'POLICY_FREE_MARKET':
        return (36.0 + comm * 11.0, f'{comm} 座商业建筑金币加成', True)
    if ptype == 'POLICY_CHARISMATIC_LEADER' or ptype == 'POLICY_DIPLOMATIC_LEAGUE':
        return (58.0, '外交槽稳定积累使者点数/首使双倍', True)
    if ptype == 'POLICY_MERCHANT_CONFEDERATION':
        return (66.0, '按城邦使者数量直接创收每回合金', True)
    if ptype == 'POLICY_WISSELBANKEN':
        return (72.0 if routes > 0 else 25.0, '同盟商路大幅补粮锤', True)
    if ptype == 'POLICY_RETAINERS' or ptype == 'POLICY_LIBERALISM':
        return (52.0, '补城市宜居度稳产出', True)
    if ptype == 'POLICY_LAND_SURVEYORS':
        return (26.0, '买地八折（集中买地当回合插，买完换下）', True)
    return (24.0, '启发式基础分（未精确建模的政策卡，请结合具体描述权衡）', False)


def run_policies(args: dict[str, Any], api: Any) -> dict[str, Any]:
    a = dict(args or {})
    focus = str(a.get('focus') or 'auto')
    online, sess = coach._is_online(api)
    if not online:
        return {'ok': False, 'tool': 'advisor_policies', 'message': '当前游戏离线，需连接单人局读取政体与已解锁政策卡。'}

    raw = _capture(api, lambda s: _probe(api, s, _POLICIES_LUA))
    pol = raw.get('pol') or {}
    ctx = dict(raw.get('ctx') or {})
    ctx['pantheon'] = pol.get('pantheon')
    num_slots = int(pol.get('num_slots') or 0)
    slots_map = pol.get('slots') or {}
    slots = [
        {'index': i, 'slot_type': (slots_map.get(str(i)) or {}).get('slot_type', 'SLOT_WILDCARD'),
         'current': (slots_map.get(str(i)) or {}).get('current', 'NONE')}
        for i in range(num_slots)
    ]
    avail = coach._rows_from_indexed(pol.get('avail'))

    scored = []
    for item in avail:
        pt = item.get('type')
        if not pt:
            continue
        sc, why, modeled = _score_policy(pt, ctx, focus)
        scored.append({
            'type': pt,
            'name': item.get('name') or pt,
            'slot_type': item.get('slot_type') or 'SLOT_WILDCARD',
            'score': round(sc, 1),
            'reason': why,
            'modeled': modeled,
        })
    scored.sort(key=lambda x: -x['score'])

    # Greedy assignment: specific slots first, wildcard last
    used: set[str] = set()
    chosen: dict[int, dict[str, Any]] = {}
    specific_first = sorted(slots, key=lambda s: (1 if s['slot_type'] == 'SLOT_WILDCARD' else 0, s['index']))
    for sl in specific_first:
        st = sl['slot_type']
        pick = next(
            (c for c in scored if c['type'] not in used and (st == 'SLOT_WILDCARD' or c['slot_type'] == st)),
            None,
        )
        if pick:
            used.add(pick['type'])
            chosen[sl['index']] = pick

    recommended = []
    cur_score = 0.0
    rec_score = 0.0
    score_by_type = {c['type']: c['score'] for c in scored}
    changes_needed = False
    assign_pairs = []
    for sl in slots:
        idx = sl['index']
        cur = sl['current']
        cur_score += score_by_type.get(cur, 0.0)
        pick = chosen.get(idx)
        if pick:
            rec_score += pick['score']
            assign_pairs.append(f'{idx}={pick["type"]}')
            if pick['type'] != cur:
                changes_needed = True
            recommended.append({
                'slot': idx,
                'slot_type': sl['slot_type'],
                'current': cur,
                'recommended': pick['type'],
                'name': pick['name'],
                'score': pick['score'],
                'reason': pick['reason'],
                'changed': pick['type'] != cur,
            })

    free_change = bool(pol.get('free_change'))
    unlock_cost = int(pol.get('unlock_cost') or 0)
    gold = float(pol.get('gold') or 0)
    delta = round(rec_score - cur_score, 1)

    if not changes_needed:
        verdict = '当前政策卡组已接近最优，无需调整。'
    elif free_change:
        verdict = f'当前处于免费换卡窗口，建议立刻换卡（预期收益提升约 +{delta} 评分点）。'
    elif delta >= 45.0 and gold >= unlock_cost + 150:
        verdict = f'虽需花费 {unlock_cost} 金提前解锁，但当前换卡收益差高达 +{delta}（且金库 {int(gold)} 充裕），值得立刻花金换卡。'
    else:
        verdict = f'当前换卡需花费 {unlock_cost} 金，建议等到下一个市政完成免费换卡窗口再调整（收益差 +{delta}）。'

    out: dict[str, Any] = {
        'ok': True,
        'tool': 'advisor_policies',
        'turn': sess.get('turn'),
        'government': pol.get('gov_type'),
        'free_change': free_change,
        'unlock_cost': unlock_cost,
        'verdict': verdict,
        'changes_needed': changes_needed,
        'score_delta': delta,
        'slots': recommended,
        'context': ctx,
    }
    if changes_needed and assign_pairs:
        out['recommended_calls'] = [
            {'label': '应用推荐政策卡组', 'tool': 'set_policies', 'args': {'assignments': ','.join(assign_pairs)}}
        ]
    guides, g_backend = coach.match_guides(
        '政策卡 换卡 槽位 加速 维护费',
        boot=str(sess.get('boot') or ''),
        turn=int(sess.get('turn') or -1),
        topic='opening',
        limit=1,
    )
    if guides:
        out['guides'] = guides
        out['guide_backend'] = g_backend
    return out


# ---------------------------------------------------------------------------
# 2. advisor_research — Tech/Civic Routing + Boost Overflow Guard
# ---------------------------------------------------------------------------

_RESEARCH_LUA = r'''
local techs = player:GetTechs()
local cul = player:GetCulture()
local curT = safe(function() return techs:GetResearchingTech() end) or -1
local curC = safe(function() return cul:GetProgressingCivic() end) or -1

local function emitItem(prefix, row, typeField, cost, prog, turns, boosted, boostDesc, canDo)
    put(prefix .. 'type', row[typeField])
    read(prefix .. 'name', function() return Locale.Lookup(row.Name) end)
    put(prefix .. 'era', row.EraType or '')
    put(prefix .. 'cost', cost or 0)
    put(prefix .. 'progress', prog or 0)
    put(prefix .. 'pct', (cost and cost > 0) and math.floor((prog or 0) * 100 / cost) or 0)
    put(prefix .. 'turns', turns or -1)
    put(prefix .. 'boosted', boosted == true)
    if boostDesc then put(prefix .. 'boost_hint', boostDesc) end
    put(prefix .. 'can_select', canDo == true)
end

local tBoostDesc = {}
for b in GameInfo.Boosts() do
    if b.TechnologyType and b.TriggerDescription then
        tBoostDesc[b.TechnologyType] = safe(function() return Locale.Lookup(b.TriggerDescription) end)
    end
    if b.CivicType and b.TriggerDescription then
        tBoostDesc[b.CivicType] = safe(function() return Locale.Lookup(b.TriggerDescription) end)
    end
end

if curT >= 0 and GameInfo.Technologies[curT] then
    local r = GameInfo.Technologies[curT]
    emitItem('cur.tech.', r, 'TechnologyType',
        safe(function() return techs:GetResearchCost(curT) end),
        safe(function() return techs:GetResearchProgress(curT) end),
        safe(function() return techs:GetTurnsLeft() end),
        safe(function() return techs:HasBoostBeenTriggered(curT) end),
        tBoostDesc[r.TechnologyType], true)
end
if curC >= 0 and GameInfo.Civics[curC] then
    local r = GameInfo.Civics[curC]
    emitItem('cur.civic.', r, 'CivicType',
        safe(function() return cul:GetCultureCost(curC) end),
        safe(function() return cul:GetCulturalProgress(curC) end),
        safe(function() return cul:GetTurnsLeft() end),
        safe(function() return cul:HasBoostBeenTriggered(curC) end),
        tBoostDesc[r.CivicType], true)
end

local ti = 0
for r in GameInfo.Technologies() do
    if safe(function() return techs:CanResearch(r.Index) end) == true and safe(function() return techs:HasTech(r.Index) end) ~= true then
        ti = ti + 1
        emitItem('avail.techs.' .. ti .. '.', r, 'TechnologyType',
            safe(function() return techs:GetResearchCost(r.Index) end),
            safe(function() return techs:GetResearchProgress(r.Index) end),
            safe(function() return techs:GetTurnsToResearch(r.Index) end),
            safe(function() return techs:HasBoostBeenTriggered(r.Index) end),
            tBoostDesc[r.TechnologyType], true)
    end
end
put('avail.tech_count', ti)

local ci = 0
for r in GameInfo.Civics() do
    if safe(function() return cul:CanProgress(r.Index) end) == true and safe(function() return cul:HasCivic(r.Index) end) ~= true then
        ci = ci + 1
        emitItem('avail.civics.' .. ci .. '.', r, 'CivicType',
            safe(function() return cul:GetCultureCost(r.Index) end),
            safe(function() return cul:GetCulturalProgress(r.Index) end),
            safe(function() return cul:GetTurnsToProgressCivic(r.Index) end),
            safe(function() return cul:HasBoostBeenTriggered(r.Index) end),
            tBoostDesc[r.CivicType], true)
    end
end
put('avail.civic_count', ci)

local atWar = false
local maxEnemyMil = 0
local myMil = safe(function() return player:GetStats():GetMilitaryStrength() end) or 0
for i = 0, 62 do
    if i ~= me and safe(function() return player:GetDiplomacy():HasMet(i) end) == true then
        local p = Players[i]
        if p and p:IsMajor() and p:IsAlive() then
            if safe(function() return player:GetDiplomacy():IsAtWarWith(i) end) == true then atWar = true end
            local m = safe(function() return p:GetStats():GetMilitaryStrength() end) or 0
            if m > maxEnemyMil then maxEnemyMil = m end
        end
    end
end
put('ctx.at_war', atWar)
put('ctx.my_mil', myMil)
put('ctx.max_enemy_mil', maxEnemyMil)
'''

_BACKBONE_TECHS = {
    'science': {'TECH_WRITING', 'TECH_CURRENCY', 'TECH_APPRENTICESHIP', 'TECH_EDUCATION', 'TECH_INDUSTRIALIZATION', 'TECH_SCIENTIFIC_THEORY', 'TECH_CHEMISTRY', 'TECH_ROCKETRY', 'TECH_SATELLITES', 'TECH_NANOTECHNOLOGY'},
    'domination': {'TECH_ARCHERY', 'TECH_BRONZE_WORKING', 'TECH_IRON_WORKING', 'TECH_HORSEBACK_RIDING', 'TECH_MACHINERY', 'TECH_APPRENTICESHIP', 'TECH_STIRRUPS', 'TECH_GUNPOWDER', 'TECH_BALLISTICS', 'TECH_FLIGHT', 'TECH_COMBINED_ARMS'},
    'culture': {'TECH_WRITING', 'TECH_CURRENCY', 'TECH_PRINTING', 'TECH_FLIGHT', 'TECH_COMPUTERS', 'TECH_RADIO'},
    'religion': {'TECH_ASTROLOGY', 'TECH_THEOLOGY', 'TECH_WRITING', 'TECH_CURRENCY'},
}
_BACKBONE_CIVICS = {
    'ALL': {'CIVIC_CODE_OF_LAWS', 'CIVIC_EARLY_EMPIRE', 'CIVIC_POLITICAL_PHILOSOPHY', 'CIVIC_FEUDALISM', 'CIVIC_CIVIL_SERVICE', 'CIVIC_GUILDS', 'CIVIC_MERCANTILISM', 'CIVIC_ENLIGHTENMENT', 'CIVIC_NATIONALISM', 'CIVIC_GLOBALIZATION'},
}
_MILITARY_TECHS = {'TECH_ARCHERY', 'TECH_MASONRY', 'TECH_BRONZE_WORKING', 'TECH_IRON_WORKING', 'TECH_MACHINERY', 'TECH_APPRENTICESHIP', 'TECH_STIRRUPS', 'TECH_GUNPOWDER', 'TECH_METAL_CASTING', 'TECH_MILITARY_SCIENCE', 'TECH_BALLISTICS'}


def _rank_research_items(items: list[dict[str, Any]], category: str, focus: str, threatened: bool) -> list[dict[str, Any]]:
    backbone = _BACKBONE_TECHS.get(focus, _BACKBONE_TECHS['science']) if category == 'tech' else _BACKBONE_CIVICS['ALL']
    ranked = []
    for it in items:
        t = str(it.get('type') or '')
        boosted = bool(it.get('boosted'))
        pct = int(it.get('pct') or 0)
        turns = int(it.get('turns') or 99)
        has_boost_hint = bool(it.get('boost_hint'))
        score = 30.0
        reasons = []
        if boosted:
            score += 26.0
            reasons.append('已触发尤里卡/鼓舞（免溢出）')
        if t in backbone:
            score += 28.0
            reasons.append('主线骨干节点')
        if category == 'tech' and threatened and t in _MILITARY_TECHS:
            score += 34.0
            reasons.append('当前有战争/军力压力，优先解锁防线或新兵种')
        if turns > 0:
            score += max(0.0, 18.0 - min(turns, 18))
        overflow_warn = None
        if not boosted and has_boost_hint and 48 <= pct <= 68:
            score -= 22.0
            overflow_warn = f'已达 {pct}% 且未触发尤里卡/鼓舞（{it["boost_hint"]}），建议暂缓硬磕以白嫖 40% 进度'
            reasons.append('防尤里卡溢出扣分')
        ranked.append({
            'type': t,
            'name': it.get('name') or t,
            'turns': turns,
            'pct': pct,
            'boosted': boosted,
            'boost_hint': it.get('boost_hint'),
            'score': round(score, 1),
            'reason': '；'.join(reasons) or '常规推进',
            'overflow_warning': overflow_warn,
        })
    ranked.sort(key=lambda x: -x['score'])
    return ranked


def run_research(args: dict[str, Any], api: Any) -> dict[str, Any]:
    a = dict(args or {})
    focus = str(a.get('focus') or 'science')
    category = str(a.get('category') or 'both')
    online, sess = coach._is_online(api)
    if not online:
        return {'ok': False, 'tool': 'advisor_research', 'message': '当前游戏离线，需连接单人局读取可研科技与市政。'}

    raw = _capture(api, lambda s: _probe(api, s, _RESEARCH_LUA))
    cur = raw.get('cur') or {}
    avail = raw.get('avail') or {}
    ctx = raw.get('ctx') or {}
    threatened = bool(ctx.get('at_war')) or (float(ctx.get('max_enemy_mil') or 0) > max(1.0, float(ctx.get('my_mil') or 0)) * 1.4)

    overflow_alerts = []
    for k, label in (('tech', '当前在研科技'), ('civic', '当前在研市政')):
        c_item = cur.get(k)
        if isinstance(c_item, dict) and not c_item.get('boosted') and c_item.get('boost_hint'):
            pct = int(c_item.get('pct') or 0)
            if 48 <= pct <= 68:
                overflow_alerts.append(
                    f'{label} {c_item.get("name")}({c_item.get("type")}) 进度已达 {pct}% 且未触发尤里卡/鼓舞'
                    f'（触发条件：{c_item["boost_hint"]}），建议先切换其他项目避免浪费 40% 进度。'
                )

    out: dict[str, Any] = {
        'ok': True,
        'tool': 'advisor_research',
        'turn': sess.get('turn'),
        'focus': focus,
        'military_pressure': threatened,
        'current': cur,
        'overflow_alerts': overflow_alerts,
        'recommended_calls': [],
    }
    if category in ('both', 'tech'):
        tech_rank = _rank_research_items(coach._rows_from_indexed(avail.get('techs')), 'tech', focus, threatened)
        out['top_techs'] = tech_rank[:3]
        if tech_rank:
            out['recommended_calls'].append({
                'label': f'研究 {tech_rank[0]["name"]}',
                'tool': 'set_research',
                'args': {'tech_or_civic': tech_rank[0]['type'], 'category': 'tech'},
            })
    if category in ('both', 'civic'):
        civic_rank = _rank_research_items(coach._rows_from_indexed(avail.get('civics')), 'civic', focus, threatened)
        out['top_civics'] = civic_rank[:3]
        if civic_rank:
            out['recommended_calls'].append({
                'label': f'市政 {civic_rank[0]["name"]}',
                'tool': 'set_research',
                'args': {'tech_or_civic': civic_rank[0]['type'], 'category': 'civic'},
            })
    guides, g_backend = coach.match_guides(
        f'科技 市政 尤里卡 鼓舞 {focus}',
        boot=str(sess.get('boot') or ''),
        turn=int(sess.get('turn') or -1),
        topic='opening',
        limit=1,
    )
    if guides:
        out['guides'] = guides
        out['guide_backend'] = g_backend
    return out


# ---------------------------------------------------------------------------
# 3. advisor_builders — Builder Improvement & Repair Priority (enemy-aware)
# ---------------------------------------------------------------------------

_BUILDERS_LUA = r'''
local vis = safe(function() return PlayersVisibility[me] end)
local bIdx = 0
for _, u in player:GetUnits():Members() do
    local d = GameInfo.Units[u:GetType()]
    if d and d.UnitType == 'UNIT_BUILDER' then
        local ch = safe(function() return u:GetBuildCharges() end) or 0
        if ch > 0 then
            bIdx = bIdx + 1
            local k = 'builders.' .. bIdx .. '.'
            put(k .. 'unit_id', u:GetID())
            put(k .. 'x', u:GetX())
            put(k .. 'y', u:GetY())
            put(k .. 'moves', safe(function() return u:GetMovesRemaining() end) or 0)
            put(k .. 'charges', ch)
        end
    end
end
put('builder_count', bIdx)

-- Map owned luxury/strategic counts to detect unconnected luxuries
local ownedRes = {}
local pRes = player:GetResources()
for row in GameInfo.Resources() do
    if row.ResourceClassType == 'RESOURCECLASS_LUXURY' or row.ResourceClassType == 'RESOURCECLASS_STRATEGIC' then
        local amt = safe(function() return pRes:GetResourceAmount(row.Index) end) or 0
        ownedRes[row.ResourceType] = amt
    end
end

-- Map resource -> valid improvement
local resImp = {}
for r in GameInfo.Improvement_ValidResources() do
    if r.ResourceType and r.ImprovementType and not resImp[r.ResourceType] then
        resImp[r.ResourceType] = r.ImprovementType
    end
end

local function enemyNear(px, py)
    if not vis or not vis.IsVisible or not vis.IsUnitVisible then return false end
    for dx = -2, 2 do for dy = -2, 2 do
        local pl = Map.GetPlot(px + dx, py + dy)
        if pl and vis:IsVisible(pl:GetX(), pl:GetY()) and Map.GetPlotDistance(px, py, pl:GetX(), pl:GetY()) <= 2 then
            for _, v in pairs(Units.GetUnitsInPlotLayerID(pl:GetX(), pl:GetY(), MapLayers.ANY) or {}) do
                if vis:IsUnitVisible(v) and v:GetOwner() ~= me and (v:GetOwner() == 63 or player:GetDiplomacy():IsAtWarWith(v:GetOwner())) then
                    return true
                end
            end
        end
    end end
    return false
end

local seen = {}
local tIdx = 0
for _, c in player:GetCities():Members() do
    local cx, cy = c:GetX(), c:GetY()
    for dx = -3, 3 do for dy = -3, 3 do
        local pl = Map.GetPlot(cx + dx, cy + dy)
        if pl and not seen[pl:GetIndex()] and pl:GetOwner() == me and not pl:IsCity() and not pl:IsMountain() and not pl:IsWater() and Map.GetPlotDistance(cx, cy, pl:GetX(), pl:GetY()) <= 3 then
            seen[pl:GetIndex()] = true
            local impIdx = pl:GetImprovementType()
            local pillaged = impIdx >= 0 and safe(function() return pl:IsImprovementPillaged() end) == true
            local resIdx = pl:GetResourceType()
            local resRow = (resIdx and resIdx >= 0) and GameInfo.Resources[resIdx] or nil
            local resVis = resRow and safe(function() return pRes:IsResourceVisible(resRow.Hash) end) == true
            local hasDist = (pl:GetDistrictType() or -1) >= 0
            local featIdx = pl:GetFeatureType()
            local featRow = (featIdx and featIdx >= 0) and GameInfo.Features[featIdx] or nil
            local isHills = safe(function() return pl:IsHills() end) == true
            local isRiver = safe(function() return pl:IsRiver() end) == true
            local taskKind, impType, prio, reason = nil, nil, 0, nil
            if pillaged then
                taskKind = 'repair'
                prio = (resVis and resRow and resRow.ResourceClassType ~= 'RESOURCECLASS_BONUS') and 100 or 85
                reason = '修复被掠夺改良' .. (resVis and resRow and (' (' .. resRow.ResourceType .. ')') or '')
            elseif not hasDist and impIdx < 0 then
                if resVis and resRow and resRow.ResourceClassType == 'RESOURCECLASS_LUXURY' then
                    taskKind = 'improve'; impType = resImp[resRow.ResourceType] or 'IMPROVEMENT_MINE'
                    local isNew = (ownedRes[resRow.ResourceType] or 0) == 0
                    prio = isNew and 96 or 78
                    reason = (isNew and '接入新奢侈品 (+4全帝国宜居): ' or '开发多余奢侈品(可卖AI换回合金): ') .. resRow.ResourceType
                elseif resVis and resRow and resRow.ResourceClassType == 'RESOURCECLASS_STRATEGIC' then
                    taskKind = 'improve'; impType = resImp[resRow.ResourceType] or 'IMPROVEMENT_MINE'
                    prio = 90
                    reason = '开发战略资源: ' .. resRow.ResourceType
                elseif resVis and resRow and resRow.ResourceClassType == 'RESOURCECLASS_BONUS' then
                    taskKind = 'improve'; impType = resImp[resRow.ResourceType] or 'IMPROVEMENT_FARM'
                    prio = 70
                    reason = '改良加成资源: ' .. resRow.ResourceType
                elseif isHills then
                    taskKind = 'improve'; impType = 'IMPROVEMENT_MINE'
                    prio = 64
                    reason = '丘陵建矿山 (+1~2锤)'
                elseif isRiver and (not featRow or featRow.FeatureType == 'FEATURE_FLOODPLAINS') then
                    taskKind = 'improve'; impType = 'IMPROVEMENT_FARM'
                    prio = 55
                    reason = '沿河建农场 (养人口/凑三角农场)'
                end
            end
            if taskKind then
                local danger = enemyNear(pl:GetX(), pl:GetY())
                if danger then prio = prio - 40 end
                tIdx = tIdx + 1
                local k = 'tasks.' .. tIdx .. '.'
                put(k .. 'x', pl:GetX())
                put(k .. 'y', pl:GetY())
                put(k .. 'action', taskKind)
                if impType then put(k .. 'improvement', impType) end
                put(k .. 'priority', prio)
                put(k .. 'danger', danger)
                put(k .. 'reason', reason)
            end
        end
    end end
end
put('task_count', tIdx)
'''


def run_builders(args: dict[str, Any], api: Any) -> dict[str, Any]:
    online, sess = coach._is_online(api)
    if not online:
        return {'ok': False, 'tool': 'advisor_builders', 'message': '当前游戏离线，需连接单人局扫描建造者与地块。'}

    raw = _capture(api, lambda s: _probe(api, s, _BUILDERS_LUA))
    builders = coach._rows_from_indexed(raw.get('builders'))
    tasks = coach._rows_from_indexed(raw.get('tasks'))
    tasks.sort(key=lambda t: -float(t.get('priority') or 0))

    assignments = []
    for b in builders:
        bx, by = int(b.get('x') or 0), int(b.get('y') or 0)
        scored = []
        for t in tasks:
            dist = abs(int(t['x']) - bx) + abs(int(t['y']) - by)
            eff = float(t.get('priority') or 0) - dist * 4.0
            scored.append({**t, 'distance_est': dist, 'effective_score': round(eff, 1)})
        scored.sort(key=lambda x: -x['effective_score'])
        assignments.append({
            'unit_id': b.get('unit_id'),
            'at': [bx, by],
            'moves': b.get('moves'),
            'charges': b.get('charges'),
            'top_tasks': scored[:3],
        })

    return {
        'ok': True,
        'tool': 'advisor_builders',
        'turn': sess.get('turn'),
        'builder_count': len(builders),
        'assignments': assignments,
        'top_empire_tasks': tasks[:8],
        'note': '标有 danger=true 的格 2 格内有可见敌军，切勿让建造者无护送前往。具体改良可用性以到格后 preview_unit_order 为准。',
    }


# ---------------------------------------------------------------------------
# 4. advisor_diplomacy — Resource Monetization + City-State Envoys
# ---------------------------------------------------------------------------

_DIPLOMACY_LUA = r'''
local pRes = player:GetResources()
local sIdx = 0
for row in GameInfo.Resources() do
    local cls = row.ResourceClassType
    if cls == 'RESOURCECLASS_LUXURY' or cls == 'RESOURCECLASS_STRATEGIC' then
        local amt = safe(function() return pRes:GetResourceAmount(row.Index) end) or 0
        if (cls == 'RESOURCECLASS_LUXURY' and amt >= 2) or (cls == 'RESOURCECLASS_STRATEGIC' and amt >= 30) then
            sIdx = sIdx + 1
            local k = 'surplus.' .. sIdx .. '.'
            put(k .. 'type', row.ResourceType)
            read(k .. 'name', function() return Locale.Lookup(row.Name) end)
            put(k .. 'class', cls)
            put(k .. 'amount', amt)
            put(k .. 'sellable', cls == 'RESOURCECLASS_LUXURY' and (amt - 1) or (amt - 20))
        end
    end
end
put('surplus_count', sIdx)

local inf = player:GetInfluence()
read('envoys.available', function() return inf:GetTokensToGive() end)

local mIdx, csIdx = 0, 0
for i = 0, 62 do
    if i ~= me and safe(function() return player:GetDiplomacy():HasMet(i) end) == true then
        local p = Players[i]
        if p and p:IsAlive() then
            local cfg = PlayerConfigurations[i]
            if p:IsMajor() then
                mIdx = mIdx + 1
                local k = 'majors.' .. mIdx .. '.'
                put(k .. 'player_id', i)
                read(k .. 'civ', function() return cfg:GetCivilizationTypeName() end)
                read(k .. 'name', function() return Locale.Lookup(cfg:GetCivilizationShortDescription()) end)
                read(k .. 'war', function() return player:GetDiplomacy():IsAtWarWith(i) == true end)
                read(k .. 'relation', function()
                    local st = p:GetDiplomaticAI():GetDiplomaticStateIndex(me)
                    local r = st and GameInfo.DiplomaticStates[st]
                    return r and r.StateType or 'UNKNOWN'
                end)
                read(k .. 'gold', function() return p:GetTreasury():GetGoldBalance() end)
                read(k .. 'delegation', function() return player:GetDiplomacy():HasDelegationAt(i) == true end)
            elseif not p:IsBarbarian() then
                csIdx = csIdx + 1
                local k = 'city_states.' .. csIdx .. '.'
                put(k .. 'player_id', i)
                read(k .. 'name', function() return Locale.Lookup(cfg:GetCivilizationShortDescription()) end)
                local csInf = p:GetInfluence()
                read(k .. 'my_envoys', function() return csInf:GetTokensReceived(me) end)
                read(k .. 'suzerain', function() return csInf:GetSuzerain() end)
                read(k .. 'most_envoys', function() return csInf:GetMostTokensReceived() end)
                read(k .. 'war', function() return player:GetDiplomacy():IsAtWarWith(i) == true end)
            end
        end
    end
end
put('major_count', mIdx)
put('cs_count', csIdx)
'''


def run_diplomacy(args: dict[str, Any], api: Any) -> dict[str, Any]:
    a = dict(args or {})
    focus = str(a.get('focus') or 'all')
    online, sess = coach._is_online(api)
    if not online:
        return {'ok': False, 'tool': 'advisor_diplomacy', 'message': '当前游戏离线，需连接单人局读取外交、资源与城邦。'}

    raw = _capture(api, lambda s: _probe(api, s, _DIPLOMACY_LUA))
    surplus = coach._rows_from_indexed(raw.get('surplus'))
    majors = coach._rows_from_indexed(raw.get('majors'))
    city_states = coach._rows_from_indexed(raw.get('city_states'))
    envoys_avail = int((raw.get('envoys') or {}).get('available') or 0)

    buyers = sorted(
        [m for m in majors if not m.get('war') and m.get('relation') != 'DIPLO_STATE_DENOUNCED'],
        key=lambda m: -float(m.get('gold') or 0),
    )
    monetize = []
    if surplus and buyers:
        for res in surplus:
            monetize.append({
                'resource': res.get('type'),
                'name': res.get('name'),
                'owned': res.get('amount'),
                'sellable': res.get('sellable'),
                'top_buyers': [{'player_id': b['player_id'], 'name': b.get('name'), 'gold': b.get('gold'), 'relation': b.get('relation')} for b in buyers[:3]],
                'advice': f'保留自用部分后，可将 {res.get("sellable")} 份 {res.get("name")} 通过 propose_trade 卖给友好/中立富余 AI 换每回合金。',
            })

    relation_tips = []
    for m in majors:
        if m.get('war'):
            continue
        if m.get('relation') in ('DIPLO_STATE_NEUTRAL', 'DIPLO_STATE_UNFRIENDLY') and not m.get('delegation'):
            relation_tips.append({
                'player_id': m['player_id'],
                'name': m.get('name'),
                'relation': m.get('relation'),
                'advice': '尚未派代表团，可考虑先派代表团/开放边境缓和关系防背刺。',
                'tool': 'send_diplomatic_action',
                'args': {'other_player_id': m['player_id'], 'action': 'SEND_DELEGATION'},
            })

    envoy_recs = []
    for cs in city_states:
        if cs.get('war'):
            continue
        mine = int(cs.get('my_envoys') or 0)
        most = int(cs.get('most_envoys') or 0)
        suz = cs.get('suzerain')
        need_suz = max(3, most + 1) - mine if suz != 0 else 0
        sc = 20.0
        why = []
        if mine == 0:
            sc += 45.0
            why.append('补 1 使者立刻拿首都全局产出')
        elif mine == 2:
            sc += 38.0
            why.append('差 1 使达 3 使档')
        if suz != 0 and 0 < need_suz <= max(2, envoys_avail):
            sc += 42.0 - need_suz * 5.0
            why.append(f'再投 {need_suz} 使即可夺取宗主')
        elif suz == 0 and most == mine:
            sc += 25.0
            why.append('目前宗主但同票，留意补 1 使防被抢')
        envoy_recs.append({
            'player_id': cs['player_id'],
            'name': cs.get('name'),
            'my_envoys': mine,
            'most_envoys': most,
            'is_suzerain': suz == 0,
            'need_for_suzerain': need_suz,
            'score': round(sc, 1),
            'reason': '；'.join(why) or '常规积累',
        })
    envoy_recs.sort(key=lambda x: -x['score'])

    out: dict[str, Any] = {
        'ok': True,
        'tool': 'advisor_diplomacy',
        'turn': sess.get('turn'),
        'envoys_available': envoys_avail,
        'recommended_calls': [],
    }
    if focus in ('all', 'trade'):
        out['resource_monetization'] = monetize
        out['relation_actions'] = relation_tips[:4]
    if focus in ('all', 'envoys'):
        out['envoy_targets'] = envoy_recs[:6]
        if envoys_avail > 0 and envoy_recs:
            out['recommended_calls'].append({
                'label': f'向 {envoy_recs[0]["name"]} 派使者（{envoy_recs[0]["reason"]}）',
                'tool': 'send_envoy',
                'args': {'player_id': envoy_recs[0]['player_id']},
            })
    guides, g_backend = coach.match_guides(
        '外交 奢侈品 交易 城邦 使者 宗主',
        boot=str(sess.get('boot') or ''),
        turn=int(sess.get('turn') or -1),
        topic='diplomacy',
        limit=1,
    )
    if guides:
        out['guides'] = guides
        out['guide_backend'] = g_backend
    return out


# ---------------------------------------------------------------------------
# MCP Tool Definitions (zero required hand-copied parameters!)
# ---------------------------------------------------------------------------

TOOLS = [
    tool(
        'advisor_policies',
        '实时政策卡最优搭配顾问（零手抄）：读取当前政体槽位、已解锁政策、全城在造项目、区域数量、单位维护费与商路数，'
        '推荐最优卡组并直接给出 set_policies 参数，同时权衡免费换卡窗口 vs 花金提前解锁性价比。严格零代操。',
        {'focus': {'type': 'string', 'enum': ['auto', 'science', 'culture', 'domination', 'religion', 'diplomacy']}},
        [],
    ),
    tool(
        'advisor_research',
        '实时科技/市政选线与尤里卡防溢出顾问（零手抄）：结合主线与邻国军力威胁推荐 Top-3 科技/市政，'
        '并专门预警已达 48%–68% 且未触发尤里卡/鼓舞的半成品（建议先切走等白嫖 40% 进度），直接给出 set_research 参数。严格零代操。',
        {
            'focus': {'type': 'string', 'enum': ['science', 'culture', 'domination', 'religion', 'diplomacy']},
            'category': {'type': 'string', 'enum': ['both', 'tech', 'civic'], 'default': 'both'},
        },
        [],
    ),
    tool(
        'advisor_builders',
        '实时建造者改良与修复优先级顾问（零手抄）：扫描全帝国建造者与领土内可见格，'
        '按「修复受损资源 > 接入新奢侈(+4宜居) > 战略资源 > 加成/丘陵矿山/沿河农场」排序并避开 2 格内可见敌军威胁格。严格零代操。',
        {},
        [],
    ),
    tool(
        'advisor_diplomacy',
        '实时外交卖资源变现与城邦使者顾问（零手抄）：扫描多余奢侈品（≥2）与溢出战略资源卖金机会、友好/中立邻国代表团修补建议，'
        '以及城邦 1使/3使/夺宗主最优使者投向（直接给出 send_envoy 参数）。严格零代操。',
        {'focus': {'type': 'string', 'enum': ['all', 'trade', 'envoys'], 'default': 'all'}},
        [],
    ),
]


def dispatch(name: str, args: dict[str, Any], api: Any) -> dict[str, Any]:
    if name == 'advisor_policies':
        return run_policies(args, api)
    if name == 'advisor_research':
        return run_research(args, api)
    if name == 'advisor_builders':
        return run_builders(args, api)
    if name == 'advisor_diplomacy':
        return run_diplomacy(args, api)
    raise ValueError('未知日常顾问: ' + name)
