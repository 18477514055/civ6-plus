"""Read-only player-perspective heritage, culture-victory and theming helpers.

All observations come from the resident InGame bridge and the local player's
own objects.  The theming helper reuses ``plus_lenses.get_great_works`` for
slot enumeration and only adds read-only display/rules/attribution fields.

Official reference points used while implementing (installed game tree):
  * Base/Assets/UI/Civ6Common.lua:318-435 (leader/civ unique traits)
  * Base/Assets/UI/Panels/TechFilterFunctions.lua:384-412 (leader/civ traits)
  * Base/Assets/UI/Civilopedia/CivilopediaPage_Civilization.lua:43-110
  * Base/Assets/UI/PartialScreens/WorldRankings.lua:33,154-155,1656-1770
  * Base/Assets/UI/Panels/TopPanel.lua:159-172 (tourism + GetTourismToolTip)
  * Base/Assets/UI/GreatWorksOverview.lua:318-370,555-637,640-688
  * Base/Assets/UI/GreatWorksSupport.lua:14-46
  * Base/Assets/UI/GreatWorkShowcase.lua:97-117
  * Base/Assets/UI/UnitFlagManager.lua:874-885 (GetGreatWorkPlayer)
  * DLC/Expansion2/UI/Replacements/GreatWorksOverview_Expansion2.lua:40-65,68-230
  * Base/Assets/Gameplay/Data/Schema/01_GameplaySchema.sql:423-470,659-723,
    1014-1055,1586-1642,1701-1740,1889-1924,2833-2885
"""
from __future__ import annotations

import json
import math
import re

from .plus_api import tool
from .plus_observe import _capture, _probe

MAX_HERITAGE_ITEMS = 32
MAX_CULTURE_RIVALS = 16
MAX_TOURISM_TOOLTIP_CHARS = 4000
MAX_TOURISM_SOURCE_LINES = 32
MAX_THEME_BUILDINGS = 32
MAX_THEME_SLOTS = 12
MAX_THEME_RULES = 8

TOOLS = [
    tool(
        "get_civ_heritage",
        "只读本地玩家文明传承：当前领袖（含 InheritFrom 继承链）、文明、按本局 GameInfo.LeaderTraits / "
        "CivilizationTraits 与 Traits 关系得到的特性与能力，以及按实际 GameInfo 的 TraitType 关联的领袖/文明"
        "特色单位、建筑、区域、改良（支持自定义文明，不读取或输出对手）。"
        f"特性/能力及各特色列表最多返回 {MAX_HERITAGE_ITEMS} 条，同时给出总数与截断标记；未知字段为 null。",
    ),
    tool(
        "get_culture_victory",
        "只读本地玩家文化胜利面板：每回合旅游业绩 GetTourism、国内游客 GetStaycationers、来访游客 GetTouristsTo、"
        "GetTurnsUntilVictory 的正数倒计时、GetTourismToolTip 原文及去掉图标标记后的逐行来源；"
        f"旅游来源逐行最多 {MAX_TOURISM_SOURCE_LINES} 行，原文最多 {MAX_TOURISM_TOOLTIP_CHARS} 字符。"
        f"另列已相遇且存活的对手（最多 {MAX_CULTURE_RIVALS} 名）的 GetTouristsFrom 数值，未遇对手不读取也不输出；"
        "缺失 API 或未知字段为 null，不推算、不修改任何状态。",
    ),
    tool(
        "get_theming_helper",
        "只读巨作主题化辅助：复用 get_great_works 的本地城市/建筑/槽位索引，再按官方界面同源字段补充"
        "建筑名、GameInfo.Building_GreatWorks 主题化规则、自动主题化条件、IsBuildingThemedCorrectly，"
        "以及每个已放巨作的名字/对象类型/时代(EraType 与官方 UI 类型名)/作者(GetCreatorNameFromIndex)/"
        "归属(Game.GetGreatWorkPlayer，文明类型与简称仅对本地或已遇玩家输出)/创作回合。"
        f"未知为 null，不猜测；最多 {MAX_THEME_BUILDINGS} 座建筑、每座 {MAX_THEME_SLOTS} 槽、"
        f"{MAX_THEME_RULES} 条规则，并报告总数与截断。只读，不移动或更改任何巨作。",
    ),
]


# ---------------------------------------------------------------------------
# Lua snippets.  Queries are appended to plus_observe._BASE, which provides
# safe/put/read, `me`, `player` and already checks turn/player for _probe.
# ---------------------------------------------------------------------------

_HERITAGE_TEMPLATE = r'''
local MAX = __MAX__
local cfg = safe(function() return PlayerConfigurations[me] end)
local leader_type = safe(function() return cfg:GetLeaderTypeName() end)
local civ_type = safe(function() return cfg:GetCivilizationTypeName() end)
put('heritage.leader_type', leader_type)
put('heritage.civilization_type', civ_type)

local leader_row = nil
if type(leader_type) == 'string' then
    leader_row = safe(function() return GameInfo.Leaders[leader_type] end)
end
local civ_row = nil
if type(civ_type) == 'string' then
    civ_row = safe(function() return GameInfo.Civilizations[civ_type] end)
end
local lname, cname, cadj = nil, nil, nil
if leader_row and leader_row.Name ~= nil then
    lname = safe(function() return Locale.Lookup(leader_row.Name) end)
end
if civ_row and civ_row.Name ~= nil then
    cname = safe(function() return Locale.Lookup(civ_row.Name) end)
end
if civ_row and civ_row.Adjective ~= nil then
    cadj = safe(function() return Locale.Lookup(civ_row.Adjective) end)
end
put('heritage.leader_name', lname)
put('heritage.civilization_name', cname)
put('heritage.civilization_adjective', cadj)

-- Follow the same leader inheritance chain as GetLeaderUniqueTraits().
local leader_chain, leader_in_chain = {}, {}
local seen = {}
if type(leader_type) == 'string' then
    leader_in_chain[leader_type] = true
    leader_chain[#leader_chain + 1] = leader_type
    seen[leader_type] = true
end
local cur = leader_row
while cur and type(cur.InheritFrom) == 'string' and not seen[cur.InheritFrom] do
    local parent_type = cur.InheritFrom
    seen[parent_type] = true
    leader_in_chain[parent_type] = true
    leader_chain[#leader_chain + 1] = parent_type
    cur = safe(function() return GameInfo.Leaders[parent_type] end)
end
put('heritage.leader_chain_count', #leader_chain)
for i, t in ipairs(leader_chain) do
    put('heritage.leader_chain.' .. i, t)
end

local leader_traits, civ_traits, has_trait = {}, {}, {}
if type(leader_type) == 'string' then
    for row in GameInfo.LeaderTraits() do
        if leader_in_chain[row.LeaderType] and type(row.TraitType) == 'string' then
            leader_traits[row.TraitType] = true
            has_trait[row.TraitType] = true
        end
    end
end
if type(civ_type) == 'string' then
    for row in GameInfo.CivilizationTraits() do
        if row.CivilizationType == civ_type and type(row.TraitType) == 'string' then
            civ_traits[row.TraitType] = true
            has_trait[row.TraitType] = true
        end
    end
end

-- A trait that owns a unique unit/building/district/improvement is
-- infrastructure, not a unique ability (official Civ6Common convention).
local not_ability = {}
local uu, ub, ud, ui = {}, {}, {}, {}
local function consider(list, row, type_field)
    local t = row.TraitType
    if type(t) == 'string' then
        not_ability[t] = true
        if has_trait[t] and type(row[type_field]) == 'string' then
            list[#list + 1] = {
                type = row[type_field],
                name = row.Name,
                description = row.Description,
                trait = t,
            }
        end
    end
end
for row in GameInfo.Units() do
    consider(uu, row, 'UnitType')
end
for row in GameInfo.Buildings() do
    consider(ub, row, 'BuildingType')
end
for row in GameInfo.Districts() do
    consider(ud, row, 'DistrictType')
end
for row in GameInfo.Improvements() do
    consider(ui, row, 'ImprovementType')
end
local function by_type(a, b)
    return tostring(a.type) < tostring(b.type)
end
table.sort(uu, by_type)
table.sort(ub, by_type)
table.sort(ud, by_type)
table.sort(ui, by_type)

local trait_keys = {}
for t in pairs(has_trait) do
    trait_keys[#trait_keys + 1] = t
end
table.sort(trait_keys)
local traits_all, abilities_all = {}, {}
for _, t in ipairs(trait_keys) do
    local row = safe(function() return GameInfo.Traits[t] end)
    local internal = nil
    if row and row.InternalOnly ~= nil then
        internal = (row.InternalOnly == true or row.InternalOnly == 1)
    end
    local item = {
        type = t,
        row = row,
        internal = internal,
        infra = not_ability[t] == true,
        leader = leader_traits[t] == true,
        civ = civ_traits[t] == true,
    }
    traits_all[#traits_all + 1] = item
    if row ~= nil and item.infra ~= true and item.internal ~= true then
        abilities_all[#abilities_all + 1] = item
    end
end

local function emit_traits(prefix, items)
    put(prefix .. '_total', #items)
    local n = math.min(#items, MAX)
    for i = 1, n do
        local it = items[i]
        local k = prefix .. '.' .. i .. '.'
        local row = it.row
        local name, desc = nil, nil
        if row and row.Name ~= nil then
            name = safe(function() return Locale.Lookup(row.Name) end)
        end
        if row and row.Description ~= nil then
            desc = safe(function() return Locale.Lookup(row.Description) end)
        end
        put(k .. 'type', it.type)
        put(k .. 'name', name)
        put(k .. 'description', desc)
        put(k .. 'internal_only', it.internal)
        put(k .. 'infrastructure_trait', it.infra)
        put(k .. 'from_leader', it.leader)
        put(k .. 'from_civilization', it.civ)
    end
end

local function emit_items(prefix, items)
    put(prefix .. '_total', #items)
    local n = math.min(#items, MAX)
    for i = 1, n do
        local it = items[i]
        local k = prefix .. '.' .. i .. '.'
        local name, desc = nil, nil
        if it.name ~= nil then
            name = safe(function() return Locale.Lookup(it.name) end)
        end
        if it.description ~= nil then
            desc = safe(function() return Locale.Lookup(it.description) end)
        end
        put(k .. 'type', it.type)
        put(k .. 'name', name)
        put(k .. 'description', desc)
        put(k .. 'trait', it.trait)
        put(k .. 'from_leader', leader_traits[it.trait] == true)
        put(k .. 'from_civilization', civ_traits[it.trait] == true)
    end
end

emit_traits('heritage.traits', traits_all)
emit_traits('heritage.abilities', abilities_all)
emit_items('heritage.unique_units', uu)
emit_items('heritage.unique_buildings', ub)
emit_items('heritage.unique_districts', ud)
emit_items('heritage.unique_improvements', ui)
'''


def _heritage_query(max_items=None):
    from ..extensions import get_registry
    if max_items is None:
        max_items = MAX_HERITAGE_ITEMS
    code = _HERITAGE_TEMPLATE.replace("__MAX__", str(max_items))
    ext_lua = "\n".join(get_registry().heritage_lua_hooks)
    if ext_lua:
        anchor = "put('heritage.civilization_type', civ_type)"
        code = code.replace(anchor, anchor + "\n" + ext_lua, 1)
    return code


_CULTURE_TEMPLATE = r'''
local MAXR = __MAXR__
local stats = safe(function() return player:GetStats() end)
local culture = safe(function() return player:GetCulture() end)
put('culture.stats_available', stats ~= nil)
put('culture.culture_available', culture ~= nil)

local rate, stay, visit, turns, tip = nil, nil, nil, nil, nil
if stats then
    rate = safe(function() return stats:GetTourism() end)
    tip = safe(function() return stats:GetTourismToolTip() end)
end
if culture then
    stay = safe(function() return culture:GetStaycationers() end)
    visit = safe(function() return culture:GetTouristsTo() end)
    turns = safe(function() return culture:GetTurnsUntilVictory() end)
end
if type(tip) == 'string' then
    -- put() sanitizes real newlines; preserve UI line breaks as the game's
    -- rich-text [NEWLINE] token before emitting.
    tip = tip:gsub('\r\n', '[NEWLINE]'):gsub('\r', '[NEWLINE]'):gsub('\n', '[NEWLINE]')
end
put('culture.tourism_rate', rate)
put('culture.domestic_tourists', stay)
put('culture.visiting_tourists', visit)
if type(turns) == 'number' and turns > 0 then
    put('culture.turns_until_victory', turns)
else
    put('culture.turns_until_victory', nil)
end
put('culture.tourism_tooltip', tip)

local diplo = safe(function() return player:GetDiplomacy() end)
put('culture.diplomacy_available', diplo ~= nil)
local total, emitted = nil, 0
if diplo ~= nil then total = 0 end
for i = 0, 62 do
    if i ~= me then
        local other = Players[i]
        local met = false
        if diplo and other then
            met = safe(function() return diplo:HasMet(i) end) == true
        end
        if met and safe(function() return other:IsAlive() end) == true
                and safe(function() return other:IsMajor() end) == true then
            total = total + 1
            if emitted < MAXR then
                emitted = emitted + 1
                local k = 'culture.rivals.' .. emitted .. '.'
                local cfgp = safe(function() return PlayerConfigurations[i] end)
                put(k .. 'player_id', i)
                local civ_name, leader_name = nil, nil
                if cfgp then
                    civ_name = safe(function() return Locale.Lookup(cfgp:GetCivilizationShortDescription()) end)
                    leader_name = safe(function() return Locale.Lookup(cfgp:GetLeaderName()) end)
                end
                put(k .. 'civ_name', civ_name)
                put(k .. 'leader_name', leader_name)
                local from = nil
                if culture then
                    from = safe(function() return culture:GetTouristsFrom(i) end)
                end
                put(k .. 'tourists_from_them', from)
            end
        end
    end
end
put('culture.rivals_total', total)
'''


def _culture_query(max_rivals=None):
    if max_rivals is None:
        max_rivals = MAX_CULTURE_RIVALS
    return _CULTURE_TEMPLATE.replace("__MAXR__", str(max_rivals))


_THEME_TEMPLATE = r'''
local MAX_RULES = __MAX_RULES__
local targets = __TARGETS__
local all_rules = {}
for row in GameInfo.Building_GreatWorks() do
    local t = row.BuildingType
    if type(t) == 'string' then
        all_rules[t] = all_rules[t] or {}
        all_rules[t][#all_rules[t] + 1] = row
    end
end

local function boolput(key, v)
    if v == nil then
        put(key, nil)
    else
        put(key, v == true or v == 1)
    end
end

local auto_building = safe(function() return player:GetCulture():GetAutoThemedBuilding() end)
put('theming.buildings_returned', #targets)
for ti, target in ipairs(targets) do
    local k = 'theming.buildings.' .. ti .. '.'
    put(k .. 'city_id', target.city_id)
    put(k .. 'building_type', target.building)
    local city = safe(function() return player:GetCities():FindID(target.city_id) end)
    local bldgs = nil
    if city then
        bldgs = safe(function() return city:GetBuildings() end)
    end
    local row = safe(function() return GameInfo.Buildings[target.building] end)
    put(k .. 'building_found', row ~= nil)
    local bname = nil
    if row and row.Name ~= nil then
        bname = safe(function() return Locale.Lookup(row.Name) end)
    end
    put(k .. 'building_name', bname)

    local capacity_now = nil
    if row and bldgs then
        capacity_now = safe(function() return bldgs:GetNumGreatWorkSlots(row.Index) end)
    end
    put(k .. 'capacity_now', capacity_now)
    local themed_now = nil
    if row and bldgs then
        themed_now = safe(function() return bldgs:IsBuildingThemedCorrectly(row.Index) end)
    end
    boolput(k .. 'themed_now', themed_now)

    local auto_elig = nil
    if row then
        auto_elig = safe(function() return player:GetCulture():IsAutoThemedEligible(row.Hash) end)
    end
    boolput(k .. 'auto_themed_eligible', auto_elig)
    local auto_build = (auto_building ~= nil and row ~= nil and auto_building == row.Index) or auto_elig == true

    local rules = {}
    if row then
        rules = all_rules[target.building] or {}
    end
    local desc = nil
    if auto_build then
        desc = safe(function() return Locale.Lookup('LOC_BUILDING_THEMINGBONUS_FULL_MUSEUM') end)
    else
        for _, r in ipairs(rules) do
            if r.ThemingBonusDescription ~= nil then
                desc = safe(function() return Locale.Lookup(r.ThemingBonusDescription) end)
                break
            end
        end
    end
    put(k .. 'theme_description', desc)
    put(k .. 'theming_available', desc ~= nil)

    put(k .. 'rules_total', #rules)
    local rn = math.min(#rules, MAX_RULES)
    for ri = 1, rn do
        local r = rules[ri]
        local rk = k .. 'rules.' .. ri .. '.'
        put(rk .. 'slot_type', r.GreatWorkSlotType)
        boolput(rk .. 'unique_person', r.ThemingUniquePerson)
        boolput(rk .. 'same_object_type', r.ThemingSameObjectType)
        boolput(rk .. 'unique_civs', r.ThemingUniqueCivs)
        boolput(rk .. 'same_eras', r.ThemingSameEras)
        put(rk .. 'yield_multiplier', r.ThemingYieldMultiplier)
        put(rk .. 'tourism_multiplier', r.ThemingTourismMultiplier)
        local rd = nil
        if r.ThemingBonusDescription ~= nil then
            rd = safe(function() return Locale.Lookup(r.ThemingBonusDescription) end)
        end
        put(rk .. 'description', rd)
    end

    put(k .. 'slots_seen', #target.slots)
    for si, s in ipairs(target.slots) do
        local sk = k .. 'slots.' .. si .. '.'
        put(sk .. 'slot_position', s.pos)
        put(sk .. 'expected_work_index', s.expected)
        local observed = nil
        if row and bldgs then
            observed = safe(function() return bldgs:GetGreatWorkInSlot(row.Index, s.pos) end)
        end
        put(sk .. 'observed_work_index', observed)

        local detail_work = nil
        if type(observed) == 'number' then
            if observed >= 0 then detail_work = observed end
        elseif type(s.expected) == 'number' and s.expected >= 0 then
            detail_work = s.expected
        end

        if detail_work ~= nil then
            local wk = sk .. 'work.'
            put(wk .. 'work_index', detail_work)
            local inst = safe(function() return Game.GetGreatWorkDataFromIndex(detail_work) end)
            local wt = nil
            if type(inst) == 'table' and type(inst.GreatWorkType) == 'string' then
                wt = inst.GreatWorkType
            end
            local wrow = nil
            if wt ~= nil then
                wrow = safe(function() return GameInfo.GreatWorks[wt] end)
            end
            if not wrow and bldgs then
                local idx = safe(function() return bldgs:GetGreatWorkTypeFromIndex(detail_work) end)
                if type(idx) == 'number' then
                    wrow = safe(function() return GameInfo.GreatWorks[idx] end)
                end
            end
            if not wrow then
                local idx = safe(function() return Game.GetGreatWorkType(detail_work) end)
                if type(idx) == 'number' then
                    wrow = safe(function() return GameInfo.GreatWorks[idx] end)
                end
            end

            local wname, wlabel = nil, nil
            if wrow then
                wt = wrow.GreatWorkType
                if wrow.Name ~= nil then
                    wname = safe(function() return Locale.Lookup(wrow.Name) end)
                end
                local label_key = 'LOC_' .. tostring(wrow.GreatWorkObjectType)
                if wrow.EraType ~= nil then
                    label_key = label_key .. '_' .. tostring(wrow.EraType)
                end
                wlabel = safe(function() return Locale.Lookup(label_key) end)
                put(wk .. 'type', wrow.GreatWorkType)
                put(wk .. 'name', wname)
                put(wk .. 'object_type', wrow.GreatWorkObjectType)
                put(wk .. 'era_type', wrow.EraType)
                put(wk .. 'type_label', wlabel)
            else
                put(wk .. 'type', wt)
                put(wk .. 'name', nil)
                put(wk .. 'object_type', nil)
                put(wk .. 'era_type', nil)
                put(wk .. 'type_label', nil)
            end

            local creator = nil
            if bldgs then
                creator = safe(function() return bldgs:GetCreatorNameFromIndex(detail_work) end)
            end
            if creator == nil and type(inst) == 'table' then
                creator = inst.CreatorName
            end
            local creator_loc = nil
            if creator ~= nil then
                creator_loc = safe(function() return Locale.Lookup(creator) end)
            end
            put(wk .. 'author_key', creator)
            put(wk .. 'author', creator_loc)

            local turn_created = nil
            if type(inst) == 'table' then
                turn_created = inst.TurnCreated
            end
            put(wk .. 'turn_created', turn_created)

            local owner = safe(function() return Game.GetGreatWorkPlayer(detail_work) end)
            put(wk .. 'owner_player_id', owner)
            local owner_visible = nil
            local ocfg = nil
            if type(owner) == 'number' then
                owner_visible = (owner == me)
                if not owner_visible and owner >= 0 and owner <= 62 then
                    local diplo = safe(function() return player:GetDiplomacy() end)
                    local other = Players[owner]
                    if diplo and other then
                        owner_visible = safe(function() return diplo:HasMet(owner) end) == true
                    end
                end
                if owner_visible then
                    ocfg = safe(function() return PlayerConfigurations[owner] end)
                end
            end
            boolput(wk .. 'owner_visible', owner_visible)
            local owner_civ_type, owner_civ = nil, nil
            if ocfg then
                owner_civ_type = safe(function() return ocfg:GetCivilizationTypeName() end)
                owner_civ = safe(function() return Locale.Lookup(ocfg:GetCivilizationShortDescription()) end)
            end
            put(wk .. 'owner_civ_type', owner_civ_type)
            put(wk .. 'owner_civ', owner_civ)
        else
            put(sk .. 'work', nil)
        end
    end
end
'''


def _lua_quote(value):
    return json.dumps(value, ensure_ascii=True)


def _theme_query(targets, max_rules=None):
    """Build the enrichment query for the selected get_great_works entries."""
    if max_rules is None:
        max_rules = MAX_THEME_RULES
    parts = []
    for target in targets:
        slots = []
        for slot in target["slots"]:
            expected = "nil" if slot["expected"] is None else str(slot["expected"])
            slots.append("{pos=%d,expected=%s}" % (slot["pos"], expected))
        parts.append(
            "{city_id=%d,building=%s,slots={%s}}"
            % (target["city_id"], _lua_quote(target["building"]), ",".join(slots))
        )
    literal = "{" + ",".join(parts) + "}"
    return (
        _THEME_TEMPLATE.replace("__MAX_RULES__", str(max_rules))
        .replace("__TARGETS__", literal)
    )


# ---------------------------------------------------------------------------
# Python formatting.  Null (missing key or nil line) stays None everywhere;
# nothing is filled with a guessed default.
# ---------------------------------------------------------------------------

_IDENT = re.compile(r"[A-Za-z0-9_]+")
_TOOLTIP_TAG = re.compile(r"\[ICON_[^\]]*\]")
_NEWLINE = re.compile(r"\[NEWLINE\]|\r\n|\r|\n")


def _numbered(mapping, what):
    """Turn OBS numeric children { '1': ..., '2': ... } into a dense list."""
    if mapping is None:
        return []
    if not isinstance(mapping, dict):
        raise ValueError("观测格式无效: " + what)
    keys = []
    for key in mapping:
        if not isinstance(key, str) or not key.isdigit():
            raise ValueError("观测包含非列表字段: " + what)
        keys.append(int(key))
    keys.sort()
    if keys != list(range(1, len(keys) + 1)):
        raise ValueError("观测列表不连续: " + what)
    return [mapping[str(i)] for i in keys]


def _section(data, key, prefix, fields, booleans=(), numbers=()):
    rows = _numbered(data.get(key), prefix + key)
    total = data.get(key + "_total")
    if type(total) is not int or total < len(rows):
        raise ValueError("缺少观测总数: " + prefix + key)
    out = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("观测条目格式无效: " + prefix + key)
        item = {}
        for field in fields:
            value = row.get(field)
            if field in booleans and value is not None and type(value) is not bool:
                raise ValueError("布尔字段类型不符: " + field)
            if field in numbers and value is not None and (
                type(value) not in (int, float) or not math.isfinite(value)
            ):
                raise ValueError("数值字段类型不符: " + field)
            item[field] = value
        out.append(item)
    return out, total


def _opt_str(value):
    return value if isinstance(value, str) else None


def _opt_num(value):
    return value if type(value) in (int, float) and math.isfinite(value) else None


def _opt_bool(value):
    return value if type(value) is bool else None


def _format_heritage(row, player_id):
    if not isinstance(row, dict) or not isinstance(row.get("heritage"), dict):
        raise ValueError("未收到文明传承观测")
    h = row["heritage"]
    chain = _numbered(h.get("leader_chain"), "leader_chain")
    chain_count = h.get("leader_chain_count")
    if type(chain_count) is not int or chain_count != len(chain):
        raise ValueError("领袖继承链计数不符")

    trait_fields = (
        "type", "name", "description", "internal_only", "infrastructure_trait",
        "from_leader", "from_civilization",
    )
    item_fields = (
        "type", "name", "description", "trait", "from_leader", "from_civilization",
    )
    bool_fields = (
        "internal_only", "infrastructure_trait", "from_leader", "from_civilization",
    )
    traits, traits_total = _section(h, "traits", "heritage.", trait_fields, bool_fields)
    abilities, abilities_total = _section(
        h, "abilities", "heritage.", trait_fields, bool_fields
    )
    units, units_total = _section(h, "unique_units", "heritage.", item_fields, (
        "from_leader", "from_civilization",
    ))
    buildings, buildings_total = _section(h, "unique_buildings", "heritage.", item_fields, (
        "from_leader", "from_civilization",
    ))
    districts, districts_total = _section(h, "unique_districts", "heritage.", item_fields, (
        "from_leader", "from_civilization",
    ))
    improvements, improvements_total = _section(
        h, "unique_improvements", "heritage.", item_fields,
        ("from_leader", "from_civilization"),
    )
    counts = {
        "leader_chain": len(chain),
        "traits": traits_total,
        "abilities": abilities_total,
        "unique_units": units_total,
        "unique_buildings": buildings_total,
        "unique_districts": districts_total,
        "unique_improvements": improvements_total,
    }
    sections = (
        ("traits", traits_total, len(traits)),
        ("abilities", abilities_total, len(abilities)),
        ("unique_units", units_total, len(units)),
        ("unique_buildings", buildings_total, len(buildings)),
        ("unique_districts", districts_total, len(districts)),
        ("unique_improvements", improvements_total, len(improvements)),
    )
    truncated = [name for name, total, length in sections if total > length]
    out = {
        "source": "InGame",
        "player": player_id,
        "leader": {
            "type": _opt_str(h.get("leader_type")),
            "name": _opt_str(h.get("leader_name")),
            "leader_chain": chain,
        },
        "civilization": {
            "type": _opt_str(h.get("civilization_type")),
            "name": _opt_str(h.get("civilization_name")),
            "adjective": _opt_str(h.get("civilization_adjective")),
        },
        "traits": traits,
        "abilities": abilities,
        "unique_units": units,
        "unique_buildings": buildings,
        "unique_districts": districts,
        "unique_improvements": improvements,
        "counts": counts,
        "truncated": truncated,
    }
    from ..extensions import get_registry
    for hook in get_registry().heritage_format_hooks:
        hook(h, out)
    return out


def _tooltip_lines(text):
    lines = []
    for piece in _NEWLINE.split(text):
        piece = _TOOLTIP_TAG.sub("", piece)
        piece = re.sub(r"\s+", " ", piece).strip()
        if piece:
            lines.append(piece)
    return lines


def _format_culture(row, player_id):
    if not isinstance(row, dict) or not isinstance(row.get("culture"), dict):
        raise ValueError("未收到文化胜利观测")
    c = row["culture"]
    stats_ok = _opt_bool(c.get("stats_available"))
    culture_ok = _opt_bool(c.get("culture_available"))
    diplo_ok = _opt_bool(c.get("diplomacy_available"))

    raw_tip = c.get("tourism_tooltip")
    if isinstance(raw_tip, str):
        all_lines = _tooltip_lines(raw_tip)
        sources = all_lines[:MAX_TOURISM_SOURCE_LINES]
        tooltip = raw_tip[:MAX_TOURISM_TOOLTIP_CHARS]
        tooltip_truncated = len(raw_tip) > len(tooltip)
        sources_truncated = len(all_lines) > len(sources)
        sources_total = len(all_lines)
    elif raw_tip is None:
        sources = None
        tooltip = None
        tooltip_truncated = None
        sources_truncated = None
        sources_total = None
    else:
        raise ValueError("旅游来源文本类型不符")

    rivals = None
    rivals_total = None
    rivals_truncated = None
    if diplo_ok is True:
        route = c.get("rivals")
        rivals = []
        for item in _numbered(route, "culture.rivals"):
            if not isinstance(item, dict):
                raise ValueError("对手游客条目格式无效")
            pid = item.get("player_id")
            if type(pid) is not int or pid == player_id or not 0 <= pid <= 62:
                raise ValueError("对手玩家编号无效")
            from_them = item.get("tourists_from_them")
            if from_them is not None:
                from_them = _opt_num(from_them)
                if from_them is None:
                    raise ValueError("对手游客数类型无效")
            rivals.append({
                "player_id": pid,
                "civ_name": _opt_str(item.get("civ_name")),
                "leader_name": _opt_str(item.get("leader_name")),
                "tourists_from_them": from_them,
            })
        total = c.get("rivals_total")
        if type(total) is not int or total < len(rivals):
            raise ValueError("已相遇对手游客总数无效")
        rivals_total = total
        rivals_truncated = total > len(rivals)
    else:
        # A missing diplomacy API must stay unknown rather than look empty.
        if c.get("rivals") is not None or c.get("rivals_total") is not None:
            raise ValueError("外交不可用时不应输出对手列表")
        rivals = None
        rivals_total = None

    return {
        "source": "InGame",
        "player": player_id,
        "available": {
            "stats": stats_ok,
            "culture": culture_ok,
            "diplomacy": diplo_ok,
            "tourism_tooltip": isinstance(raw_tip, str),
        },
        "tourism_rate": _opt_num(c.get("tourism_rate")),
        "domestic_tourists": _opt_num(c.get("domestic_tourists")),
        "visiting_tourists": _opt_num(c.get("visiting_tourists")),
        "turns_until_victory": _opt_num(c.get("turns_until_victory")),
        "tourism_tooltip": tooltip,
        "tourism_tooltip_truncated": tooltip_truncated,
        "tourism_sources": sources,
        "tourism_sources_total": sources_total,
        "tourism_sources_truncated": sources_truncated,
        "rivals": rivals,
        "rivals_total": rivals_total,
        "rivals_truncated": rivals_truncated,
    }


def _theme_entries(base_data):
    """Validate the get_great_works data and return sorted building entries."""
    if not isinstance(base_data, dict):
        raise ValueError("get_great_works 返回格式无效")
    cities = base_data.get("cities", {})
    if cities is None:
        cities = {}
    if not isinstance(cities, dict):
        raise ValueError("get_great_works cities 格式无效")
    entries = []
    for cid_key, buildings in cities.items():
        if not isinstance(cid_key, str) or not cid_key.isdigit():
            raise ValueError("get_great_works 城市键无效")
        cid = int(cid_key)
        if not isinstance(buildings, dict):
            raise ValueError("get_great_works 建筑表格式无效")
        for btype, info in buildings.items():
            if not isinstance(btype, str) or not _IDENT.fullmatch(btype) or not isinstance(info, dict):
                raise ValueError("get_great_works 建筑条目无效")
            capacity = info.get("capacity")
            if type(capacity) is not int or capacity < 0:
                raise ValueError("get_great_works 建筑槽数无效")
            themed = info.get("themed")
            themed = themed if type(themed) is bool else None
            slots_raw = info.get("slots", {})
            if slots_raw is None:
                slots_raw = {}
            if not isinstance(slots_raw, dict):
                raise ValueError("get_great_works 槽位表无效")
            slots = []
            for skey, srow in slots_raw.items():
                if not isinstance(skey, str) or not skey.isdigit() or not isinstance(srow, dict):
                    raise ValueError("get_great_works 槽位条目无效")
                raw_index = srow.get("index")
                raw_index = raw_index if type(raw_index) is int else None
                wtype = srow.get("work")
                wtype = wtype if isinstance(wtype, str) and _IDENT.fullmatch(wtype) else None
                stype = srow.get("slot_type")
                stype = stype if isinstance(stype, str) and _IDENT.fullmatch(stype) else None
                slots.append({
                    "pos": int(skey), "raw_index": raw_index,
                    "work_type": wtype, "slot_type": stype,
                })
            slots.sort(key=lambda s: s["pos"])
            if len({s["pos"] for s in slots}) != len(slots):
                raise ValueError("get_great_works 槽位序号重复")
            entries.append({
                "city_id": cid, "building_type": btype, "capacity": capacity,
                "themed": themed, "slots": slots,
            })
    entries.sort(key=lambda e: (e["city_id"], e["building_type"]))
    unknown = base_data.get("unknown_buildings")
    unknown = unknown if type(unknown) is int else None
    return entries, unknown


def _build_theme_targets(selected):
    targets = []
    for entry in selected:
        slots = entry["slots"][:MAX_THEME_SLOTS]
        targets.append({
            "city_id": entry["city_id"],
            "building": entry["building_type"],
            "slots": [{"pos": s["pos"], "expected": s["raw_index"]} for s in slots],
        })
    return targets


def _format_theming(raw, selected, total, unknown):
    if not isinstance(raw, dict):
        raise ValueError("未收到主题化观测")
    returned = raw.get("buildings_returned")
    buildings_raw = _numbered(raw.get("buildings"), "theming.buildings")
    if type(returned) is not int or returned != len(buildings_raw) or returned != len(selected):
        raise ValueError("主题化建筑数与 get_great_works 选择不符")

    out = []
    for entry, info in zip(selected, buildings_raw):
        if not isinstance(info, dict):
            raise ValueError("主题化建筑条目格式无效")
        if info.get("city_id") != entry["city_id"] or info.get("building_type") != entry["building_type"]:
            raise ValueError("主题化建筑与 get_great_works 不对应")
        cap_now = info.get("capacity_now")
        if type(cap_now) is int and cap_now != entry["capacity"]:
            raise ValueError("建筑巨作槽数在采集期间变化，已丢弃")
        base_themed = entry["themed"]
        theme_now = _opt_bool(info.get("themed_now"))
        if base_themed is not None and theme_now is not None and base_themed != theme_now:
            raise ValueError("主题化状态在采集期间变化，已丢弃")
        themed = base_themed if base_themed is not None else theme_now

        rules_total = info.get("rules_total")
        if type(rules_total) is not int or rules_total < 0:
            raise ValueError("主题化规则总数无效")
        rules_raw = _numbered(info.get("rules"), "theming.rules")
        if len(rules_raw) != min(rules_total, MAX_THEME_RULES):
            raise ValueError("主题化规则数量不符")
        rules = []
        for rule in rules_raw:
            if not isinstance(rule, dict):
                raise ValueError("主题化规则格式无效")
            rules.append({
                "slot_type": _opt_str(rule.get("slot_type")),
                "unique_person": _opt_bool(rule.get("unique_person")),
                "same_object_type": _opt_bool(rule.get("same_object_type")),
                "unique_civs": _opt_bool(rule.get("unique_civs")),
                "same_eras": _opt_bool(rule.get("same_eras")),
                "yield_multiplier": _opt_num(rule.get("yield_multiplier")),
                "tourism_multiplier": _opt_num(rule.get("tourism_multiplier")),
                "description": _opt_str(rule.get("description")),
            })

        base_slots = entry["slots"]
        selected_slots = base_slots[:MAX_THEME_SLOTS]
        seen = info.get("slots_seen")
        slots_raw = _numbered(info.get("slots"), "theming.slots")
        if type(seen) is not int or seen != len(slots_raw) or len(slots_raw) != len(selected_slots):
            raise ValueError("主题化槽位数量不符")
        slots = []
        for base_slot, sraw in zip(selected_slots, slots_raw):
            if not isinstance(sraw, dict):
                raise ValueError("主题化槽位格式无效")
            if sraw.get("slot_position") != base_slot["pos"]:
                raise ValueError("主题化槽位序号不符")
            observed = sraw.get("observed_work_index")
            observed = observed if type(observed) is int else None
            expected_raw = base_slot["raw_index"]
            expected_echo = sraw.get("expected_work_index")
            expected_echo = expected_echo if type(expected_echo) is int else None
            if expected_echo != expected_raw:
                raise ValueError("主题化槽位预期值不符")
            if expected_raw is not None:
                if observed is None:
                    raise ValueError("巨作槽位读数缺失，已丢弃")
                if observed != expected_raw:
                    raise ValueError("巨作槽位在采集期间变化，已丢弃")
            if observed is not None:
                work_index = observed if observed >= 0 else None
            elif expected_raw is not None and expected_raw >= 0:
                work_index = expected_raw
            else:
                work_index = None

            work = None
            if work_index is not None:
                wraw = sraw.get("work")
                if not isinstance(wraw, dict) or wraw.get("work_index") != work_index:
                    raise ValueError("巨作明细与槽位不符，已丢弃")
                wtype = _opt_str(wraw.get("type"))
                base_type = base_slot["work_type"]
                if wtype is not None and base_type is not None and wtype != base_type:
                    raise ValueError("巨作类型在采集期间变化，已丢弃")
                if wtype is None:
                    wtype = base_type
                owner_id = wraw.get("owner_player_id")
                owner_id = owner_id if type(owner_id) is int else None
                work = {
                    "work_index": work_index,
                    "type": wtype,
                    "name": _opt_str(wraw.get("name")),
                    "object_type": _opt_str(wraw.get("object_type")),
                    "era_type": _opt_str(wraw.get("era_type")),
                    "type_label": _opt_str(wraw.get("type_label")),
                    "author_key": _opt_str(wraw.get("author_key")),
                    "author": _opt_str(wraw.get("author")),
                    "owner_player_id": owner_id,
                    "owner_visible": _opt_bool(wraw.get("owner_visible")),
                    "owner_civ_type": _opt_str(wraw.get("owner_civ_type")),
                    "owner_civ": _opt_str(wraw.get("owner_civ")),
                    "turn_created": _opt_num(wraw.get("turn_created")),
                }
            slots.append({
                "slot_index": base_slot["pos"],
                "slot_type": base_slot["slot_type"],
                "work_index": work_index,
                "work": work,
            })

        filled = None
        if all(type(s["raw_index"]) is int for s in base_slots):
            filled = sum(1 for s in base_slots if s["raw_index"] >= 0)
        out.append({
            "city_id": entry["city_id"],
            "building_type": entry["building_type"],
            "building_name": _opt_str(info.get("building_name")),
            "capacity": entry["capacity"],
            "filled": filled,
            "themed": themed,
            "theming_available": _opt_bool(info.get("theming_available")),
            "theme_description": _opt_str(info.get("theme_description")),
            "auto_themed_eligible": _opt_bool(info.get("auto_themed_eligible")),
            "rules_total": rules_total,
            "rules_truncated": rules_total > len(rules),
            "rules": rules,
            "slots_total": len(base_slots),
            "slots_truncated": len(base_slots) > len(selected_slots),
            "slots": slots,
        })

    return {
        "buildings": out,
        "buildings_total": total,
        "buildings_returned": len(out),
        "buildings_truncated": total > len(out),
        "unknown_buildings": unknown,
        "limits": {
            "buildings": MAX_THEME_BUILDINGS,
            "slots_per_building": MAX_THEME_SLOTS,
            "rules_per_building": MAX_THEME_RULES,
        },
    }


# ---------------------------------------------------------------------------
# Dispatch
# ---------------------------------------------------------------------------

def _schema(name):
    return next((t["inputSchema"] for t in TOOLS if t["name"] == name), None)


def dispatch(name, args, api) -> dict:
    schema = _schema(name)
    if (schema is None or not isinstance(args, dict)
            or not set(schema.get("required", ())) <= args.keys()
            or not args.keys() <= schema["properties"].keys()):
        raise ValueError("未知工具或参数不符")
    # Every new tool takes no arguments; any supplied value is rejected above.
    if name == "get_civ_heritage":
        query = _heritage_query()

        def collect(session):
            row = _probe(api, session, query)
            return _format_heritage(row, session["player"])

        return _capture(api, collect)

    if name == "get_culture_victory":
        query = _culture_query()

        def collect(session):
            row = _probe(api, session, query)
            return _format_culture(row, session["player"])

        return _capture(api, collect)

    if name == "get_theming_helper":
        from . import plus_lenses

        base = plus_lenses.dispatch("get_great_works", {}, api)
        if not isinstance(base, dict) or "data" not in base:
            raise ValueError("get_great_works 返回格式无效")
        entries, unknown = _theme_entries(base["data"])
        total = len(entries)
        selected = entries[:MAX_THEME_BUILDINGS]
        targets = _build_theme_targets(selected)
        query = _theme_query(targets)

        def collect(session):
            row = _probe(api, session, query)
            return {
                "source": "InGame",
                "player": session["player"],
                "theming": _format_theming(row.get("theming"), selected, total, unknown),
            }

        captured = _capture(api, collect)
        if (captured.get("game") != base.get("game")
                or captured.get("turn") != base.get("turn")
                or captured.get("phase") != base.get("phase")):
            raise ValueError("get_great_works 与主题化补充采集不在同一对局回合，已丢弃")
        captured["reused"] = "get_great_works"
        return captured

    raise ValueError("未知工具或参数不符")
