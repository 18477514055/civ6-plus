"""Read-only player-perspective siege panel for one visible city tile.

Only the local player's InGame view is read. Every dynamic value is gated by
PlayersVisibility (tile visibility, IsUnitVisible); the tool never calls the
developer/omniscient observation endpoints and never touches GameCore_Tuner.
Unknown or fogged values stay null with an explicit status instead of being
filled with guesses. Attack candidates are only evaluated during PLAYER_TURN;
AI_TURN / GAME_OVER return attack_status="not_player_turn" with empty lists.
Melee candidates require distance==1 and no ZOC lock, and an explicit engine
false from CanStartOperation is never overridden by a listing.
"""
from __future__ import annotations

import math

from .plus_api import tool
from .plus_observe import _capture, _probe

INT = {"type": "integer", "minimum": 0, "maximum": 2147483647}

TOOLS = [
    tool(
        "get_siege_panel",
        "只读玩家视角的围城面板（目标格须当前可见且为城市）：城血、城墙、防御/城防强度、"
        "六邻格过河关系、城市格及邻格可见单位（标注攻城塔 siege_tower / 破城槌 battering_ram）、"
        "我方单位的攻击候选、候选模式、可执行性与限制码。雾内/未知值返回 null 并带状态；绝不读取全知。",
        {"x": INT, "y": INT},
        ["x", "y"],
    ),
]

# Limits legend returned with evaluated attack rows. Keep codes stable.
_LIMIT_LEGEND = {
    "UNIT_INFO_UNAVAILABLE": "读不到 GameInfo.Units 单位定义",
    "NO_ATTACK_STAT": "Combat/RangedCombat/Bombard 全为 0（平民或支援单位）",
    "NO_MOVES": "本回合剩余移动力 <= 0",
    "NO_ATTACKS": "本回合剩余攻击次数 <= 0",
    "STATE_UNKNOWN": "移动力或攻击次数读取失败，攻击状态未知",
    "ZOC_LOCKED": "本回合踏入敌方控制区，近战攻击需等下一回合（远程/空袭不受此限）",
    "NOT_ADJACENT": "仅有近战能力，距离城市格大于 1",
    "BEYOND_BASE_RANGE": "距离超过面板基础射程 Range（晋升/加成可能改变）",
    "NO_VALID_ATTACK": "引擎未给出对该城格的可用攻击（可能被视线/规则阻挡）",
    "ENGINE_UNKNOWN": "引擎攻击判定不可用或全部报错，结果未知",
}

_WALL_TIERS = {
    "BUILDING_WALLS": "ancient",
    "BUILDING_CASTLE": "medieval",
    "BUILDING_STAR_FORT": "renaissance",
    "BUILDING_TSIKHE": "renaissance",
}

_WALL_RANK = {
    "BUILDING_WALLS": 1,
    "BUILDING_CASTLE": 2,
    "BUILDING_STAR_FORT": 3,
    "BUILDING_TSIKHE": 4,
}

_STATUSES = {
    "visible_city", "visible_no_city", "revealed_fog", "unexplored",
    "out_of_bounds", "visibility_unavailable", "city_lookup_unavailable",
}

_VISIBLE_UNIT_KEYS = (
    "unit_id", "unit_type", "name", "owner", "relation", "x", "y",
    "hp", "max_hp", "moves", "attacks_remaining", "siege_role",
)

# Keep strings last in each OBS record: display names may contain "|".
# The query is appended after plus_observe._BASE (me/player/safe/put/read and
# the turn/player receipt lines are already emitted there).
_QUERY = r'''
local tx, ty = __X__, __Y__
local w, h = Map.GetGridSize()
if tx >= w or ty >= h then put('status', 'out_of_bounds'); put('visibility', 'out_of_bounds'); return end
local cityPlot = Map.GetPlot(tx, ty)
if not cityPlot or cityPlot:GetX() ~= tx or cityPlot:GetY() ~= ty then
    put('status', 'out_of_bounds'); put('visibility', 'out_of_bounds'); return
end
local vis = PlayersVisibility and PlayersVisibility[me]
if not vis then put('status', 'visibility_unavailable'); put('visibility', 'unknown'); return end
local okv, visible = pcall(function() return vis:IsVisible(tx, ty) end)
if not okv or type(visible) ~= 'boolean' then put('status', 'visibility_unavailable'); put('visibility', 'unknown'); return end
if not visible then
    local okr, revealed = pcall(function() return vis:IsRevealed(tx, ty) end)
    if okr and revealed == true then put('visibility', 'revealed'); put('status', 'revealed_fog')
    else put('visibility', 'unexplored'); put('status', 'unexplored') end
    return
end
put('visibility', 'visible')
local okc, city = pcall(function() return Cities.GetCityInPlot(tx, ty) end)
if not okc then put('status', 'city_lookup_unavailable'); return end
if not city then put('status', 'visible_no_city'); return end
put('status', 'visible_city')

put('city.city_id', safe(function() return city:GetID() end))
read('city.name', function() return Locale.Lookup(city:GetName()) end)
local owner = safe(function() return city:GetOwner() end)
put('city.owner', owner)
put('city.owner_is_me', owner == me)
put('city.barbarian', owner == 63)
local atwar = nil
if owner ~= nil then
    if owner == me then atwar = false
    elseif owner == 63 then atwar = true
    else atwar = safe(function() return player:GetDiplomacy():IsAtWarWith(owner) end) end
end
put('city.at_war_with_me', atwar)
local hostile = atwar
put('city.hostile', hostile)
read('city.population', function() return city:GetPopulation() end)
local centerIdx = safe(function() return GameInfo.Districts.DISTRICT_CITY_CENTER.Index end)
put('city.center_district_index', centerIdx)
local center = nil
if centerIdx ~= nil then center = safe(function() return city:GetDistricts():GetDistrict(centerIdx) end) end
put('city.center_district_found', center ~= nil)
if center then
    read('city.defense_strength', function() return center:GetDefenseStrength() end)
    read('city.ranged_strength', function() return center:GetAttackStrength() end)
    read('city.garrison_max', function() return center:GetMaxDamage(DefenseTypes.DISTRICT_GARRISON) end)
    read('city.garrison_damage', function() return center:GetDamage(DefenseTypes.DISTRICT_GARRISON) end)
    read('city.wall_max', function() return center:GetMaxDamage(DefenseTypes.DISTRICT_OUTER) end)
    read('city.wall_damage', function() return center:GetDamage(DefenseTypes.DISTRICT_OUTER) end)
end
local buildings = safe(function() return city:GetBuildings() end)
local wallBuildings = {}
if buildings then
    for row in GameInfo.Buildings() do
        if (row.OuterDefenseHitPoints or 0) > 0 or (row.OuterDefenseStrength or 0) > 0 then
            if safe(function() return buildings:HasBuilding(row.Index) end) == true then
                wallBuildings[#wallBuildings + 1] = row.BuildingType
            end
        end
    end
end
put('city.wall_buildings', table.concat(wallBuildings, ','))

local function relation(pid)
    if pid == nil then return nil end
    if pid == me then return 'own' end
    if pid == 63 then return 'hostile' end
    local war = safe(function() return player:GetDiplomacy():IsAtWarWith(pid) end)
    if war == true then return 'hostile' end
    if war == false then return 'other' end
    return nil
end

local function emit_unit(prefix, u)
    local ut = nil
    local idx = safe(function()
        if u.GetUnitType then return u:GetUnitType() end
        return u:GetType()
    end)
    if idx ~= nil then
        local row = safe(function() return GameInfo.Units[idx] end)
        if row then ut = row.UnitType end
    end
    local pid = safe(function() return u:GetOwner() end)
    put(prefix .. 'unit_id', safe(function() return u:GetID() end))
    put(prefix .. 'unit_type', ut)
    put(prefix .. 'name', safe(function() return Locale.Lookup(u:GetName()) end))
    put(prefix .. 'owner', pid)
    put(prefix .. 'relation', relation(pid))
    put(prefix .. 'x', safe(function() return u:GetX() end))
    put(prefix .. 'y', safe(function() return u:GetY() end))
    local maxhp = safe(function() return u:GetMaxDamage() end)
    local dmg = safe(function() return u:GetDamage() end)
    put(prefix .. 'max_hp', maxhp)
    if maxhp ~= nil and dmg ~= nil then put(prefix .. 'hp', maxhp - dmg) else put(prefix .. 'hp', nil) end
    put(prefix .. 'moves', safe(function() return u:GetMovesRemaining() end))
    put(prefix .. 'attacks_remaining', safe(function() return u:GetAttacksRemaining() end))
    local role = nil
    if ut == 'UNIT_SIEGE_TOWER' then role = 'siege_tower'
    elseif ut == 'UNIT_BATTERING_RAM' then role = 'battering_ram' end
    put(prefix .. 'siege_role', role)
end

local function visible_units_on(px, py, prefix, label)
    local ok, us = pcall(function() return Units.GetUnitsInPlotLayerID(px, py, MapLayers.ANY) end)
    if not ok or type(us) ~= 'table' then
        put(label .. '_status', 'unavailable')
        put(label .. '_count', nil)
        return
    end
    local n = 0
    for _, u in pairs(us) do
        local shown = safe(function() return vis:IsUnitVisible(u) end)
        local dead = safe(function() return u.IsDelayedDeath and u:IsDelayedDeath() end)
        if shown == true and dead ~= true then
            n = n + 1
            emit_unit(prefix .. n .. '.', u)
        end
    end
    put(label .. '_status', 'visible')
    put(label .. '_count', n)
end

visible_units_on(tx, ty, 'city_tile_units.', 'city_tile_units')

local DIRS = {
    {'NORTHEAST', 'DIRECTION_NORTHEAST'},
    {'EAST', 'DIRECTION_EAST'},
    {'SOUTHEAST', 'DIRECTION_SOUTHEAST'},
    {'SOUTHWEST', 'DIRECTION_SOUTHWEST'},
    {'WEST', 'DIRECTION_WEST'},
    {'NORTHWEST', 'DIRECTION_NORTHWEST'},
}
local nn = 0
for _, d in ipairs(DIRS) do
    local code = nil
    if DirectionTypes then code = DirectionTypes[d[2]] end
    local np = nil
    if code ~= nil then np = safe(function() return Map.GetAdjacentPlot(tx, ty, code) end) end
    if np then
        nn = nn + 1
        local k = 'neighbors.' .. nn .. '.'
        local nx = safe(function() return np:GetX() end)
        local ny = safe(function() return np:GetY() end)
        put(k .. 'direction', d[1])
        put(k .. 'x', nx)
        put(k .. 'y', ny)
        local tv = 'unknown'
        if nx ~= nil and ny ~= nil then
            local oki, isv = pcall(function() return vis:IsVisible(nx, ny) end)
            if oki and isv == true then tv = 'visible'
            else
                local okr, isr = pcall(function() return vis:IsRevealed(nx, ny) end)
                if okr and isr == true then tv = 'revealed'
                elseif okr and isr == false then tv = 'unexplored'
                else tv = 'unknown' end
            end
        end
        put(k .. 'visibility', tv)
        if tv == 'unexplored' then
            put(k .. 'river_status', 'neighbor_unexplored')
        elseif tv == 'unknown' then
            put(k .. 'river_status', 'neighbor_visibility_unknown')
        else
            local okrc, rc = pcall(function() return np:IsRiverCrossingToPlot(cityPlot) end)
            if okrc and type(rc) == 'boolean' then
                put(k .. 'river_crossing', rc)
                put(k .. 'river_status', 'observed')
            else
                put(k .. 'river_crossing', nil)
                put(k .. 'river_status', 'unavailable')
            end
        end
        if tv == 'visible' then
            visible_units_on(nx, ny, k .. 'units.', k .. 'units')
        else
            put(k .. 'units_status', 'not_visible')
            put(k .. 'units_count', nil)
        end
    end
end
put('neighbor_count', nn)

local active = __PLAYER_TURN__
local attack_status = 'not_evaluated'
if hostile == true then
    if active then attack_status = 'evaluated' else attack_status = 'not_player_turn' end
elseif hostile == false then attack_status = 'target_not_hostile'
else attack_status = 'hostility_unknown' end
put('attack_status', attack_status)

local function operation_listed(u, op, targetIndex)
    if targetIndex == nil or op == nil then return nil end
    local ok, res = pcall(function() return UnitManager.GetOperationTargets(u, op) end)
    if not ok or type(res) ~= 'table' then return nil end
    local plots = safe(function() return res[UnitOperationResults.PLOTS] end)
    local mods = safe(function() return res[UnitOperationResults.MODIFIERS] end)
    local marker = safe(function() return UnitOperationResults.MODIFIER_IS_TARGET end)
    if type(plots) ~= 'table' or type(mods) ~= 'table' or marker == nil then return nil end
    for i, idx in ipairs(plots) do
        if idx == targetIndex and mods[i] == marker then return true end
    end
    return false
end

local function reachable_listed(u, targetIndex)
    if targetIndex == nil then return nil end
    local ok, list = pcall(function() return UnitManager.GetReachableTargets(u) end)
    if not ok or type(list) ~= 'table' then return nil end
    for _, idx in ipairs(list) do
        if idx == targetIndex then return true end
    end
    return false
end

local function confirm_op(u, op, px, py, with_modifiers)
    if op == nil then return nil end
    local ok, v = pcall(function()
        local p = {}
        if UnitOperationTypes.PARAM_X ~= nil then p[UnitOperationTypes.PARAM_X] = px end
        if UnitOperationTypes.PARAM_Y ~= nil then p[UnitOperationTypes.PARAM_Y] = py end
        if with_modifiers then p[UnitOperationTypes.PARAM_MODIFIERS] = UnitOperationMoveModifiers.ATTACK end
        return UnitManager.CanStartOperation(u, op, nil, p)
    end)
    if not ok then return nil end
    if v == true then return true end
    if v == false then return false end
    return nil
end

-- A definite engine refusal wins over a stale candidate listing. The listing
-- is only a fallback when the authoritative check is unavailable (nil).
local function resolved(conf, listed)
    if conf == true then return true, false end
    if conf == false then return false, false end
    if listed == true then return true, false end
    if listed == false then return false, false end
    return false, true
end

if attack_status == 'evaluated' then
    local targetIndex = safe(function() return cityPlot:GetIndex() end)
    local opMove = safe(function() return UnitOperationTypes.MOVE_TO end)
    local opRange = safe(function() return UnitOperationTypes.RANGE_ATTACK end)
    local opAir = safe(function() return UnitOperationTypes.AIR_ATTACK end)
    local ourCount = 0
    for _, u in player:GetUnits():Members() do
        local ux = safe(function() return u:GetX() end)
        local uy = safe(function() return u:GetY() end)
        local dead = safe(function() return u.IsDelayedDeath and u:IsDelayedDeath() end)
        if ux ~= nil and uy ~= nil and ux >= 0 and uy >= 0 and dead ~= true then
            ourCount = ourCount + 1
            local k = 'our.' .. ourCount .. '.'
            emit_unit(k, u)
            local idx = safe(function()
                if u.GetUnitType then return u:GetUnitType() end
                return u:GetType()
            end)
            local info = nil
            if idx ~= nil then info = safe(function() return GameInfo.Units[idx] end) end
            local dist = safe(function() return Map.GetPlotDistance(ux, uy, tx, ty) end)
            put(k .. 'distance', dist)
            put(k .. 'max_moves', safe(function() return u:GetMaxMoves() end))
            local zoc = safe(function() return u:HasMovedIntoZOC() end)
            put(k .. 'zoc_locked', zoc)
            local combat, rcombat, bombard, base_range, domain, pclass = nil, nil, nil, nil, nil, nil
            if info then
                combat = info.Combat
                rcombat = info.RangedCombat
                bombard = info.Bombard
                base_range = info.Range
                domain = info.Domain
                pclass = info.PromotionClass
            end
            put(k .. 'combat', combat)
            put(k .. 'ranged_combat', rcombat)
            put(k .. 'bombard', bombard)
            put(k .. 'base_range', base_range)
            put(k .. 'domain', domain)
            put(k .. 'promotion_class', pclass)
            local can_fight = false
            if info then
                can_fight = ((combat or 0) > 0) or ((rcombat or 0) > 0) or ((bombard or 0) > 0)
            end
            if info then put(k .. 'attack_capable', can_fight) else put(k .. 'attack_capable', nil) end
            local limits = {}
            local function limit(code) limits[#limits + 1] = code end
            local moves = safe(function() return u:GetMovesRemaining() end)
            local attacks = safe(function() return u:GetAttacksRemaining() end)
            local modes = {}
            local can_now = nil
            local checked = false
            if info == nil then
                limit('UNIT_INFO_UNAVAILABLE')
            elseif not can_fight then
                limit('NO_ATTACK_STAT')
                can_now = false
            elseif moves == nil or attacks == nil then
                limit('STATE_UNKNOWN')
            elseif moves <= 0 or attacks <= 0 then
                if moves <= 0 then limit('NO_MOVES') end
                if attacks <= 0 then limit('NO_ATTACKS') end
                can_now = false
            else
                checked = true
                local unknown = false
                local melee_zoc_blocked = false
                if ((combat or 0) > 0) and domain ~= 'DOMAIN_AIR' then
                    if dist == 1 then
                        if zoc == true then
                            melee_zoc_blocked = true
                        else
                            local conf = confirm_op(u, opMove, tx, ty, true)
                            local listed = reachable_listed(u, targetIndex)
                            local okMode, isUnknown = resolved(conf, listed)
                            if okMode then modes[#modes + 1] = 'melee'
                            elseif isUnknown then unknown = true end
                        end
                    end
                end
                if ((rcombat or 0) > 0) or (((bombard or 0) > 0) and domain ~= 'DOMAIN_AIR') then
                    local conf = confirm_op(u, opRange, tx, ty, false)
                    local listed = operation_listed(u, opRange, targetIndex)
                    local okMode, isUnknown = resolved(conf, listed)
                    if okMode then modes[#modes + 1] = 'ranged'
                    elseif isUnknown then unknown = true end
                end
                if domain == 'DOMAIN_AIR' then
                    local conf = confirm_op(u, opAir, tx, ty, false)
                    local listed = operation_listed(u, opAir, targetIndex)
                    local okMode, isUnknown = resolved(conf, listed)
                    if okMode then modes[#modes + 1] = 'air'
                    elseif isUnknown then unknown = true end
                end
                if #modes > 0 then
                    can_now = true
                elseif unknown then
                    can_now = nil
                    limit('ENGINE_UNKNOWN')
                else
                    can_now = false
                    if melee_zoc_blocked then limit('ZOC_LOCKED') end
                    if #limits == 0 then
                        if base_range ~= nil and base_range > 0 and dist ~= nil and dist > base_range then
                            limit('BEYOND_BASE_RANGE')
                        elseif (combat or 0) > 0 and (rcombat or 0) <= 0 and (bombard or 0) <= 0
                                and domain ~= 'DOMAIN_AIR' and dist ~= nil and dist > 1 then
                            limit('NOT_ADJACENT')
                        else
                            limit('NO_VALID_ATTACK')
                        end
                    end
                end
            end
            put(k .. 'engine_checked', checked)
            put(k .. 'candidate_modes', table.concat(modes, ','))
            put(k .. 'can_attack_now', can_now)
            put(k .. 'limit_codes', table.concat(limits, ','))
        end
    end
    put('our_count', ourCount)
end
'''


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _pool(maximum, damage):
    hp = maximum - damage if _number(maximum) and _number(damage) else None
    ratio = hp / maximum if hp is not None and _number(maximum) and maximum > 0 else None
    return {"hp": hp, "max": maximum, "damage": damage, "ratio": ratio}


def _unit_sort(unit):
    uid = unit.get("unit_id")
    return (uid is None, uid if type(uid) is int else 0)


def _pick_wall(types):
    # A city keeps earlier wall buildings after upgrading: choose the highest
    # tier present, never the first matching row. Tsikhe is Renaissance tier.
    known = [name for name in types if name in _WALL_RANK]
    if known:
        return max(known, key=lambda name: _WALL_RANK[name])
    return types[-1] if types else None


def _visible_unit(raw):
    return {key: raw.get(key) for key in _VISIBLE_UNIT_KEYS}


def _indexed(container, count, label):
    if type(count) is not int or count < 0:
        raise ValueError(f"缺少有效计数: {label}")
    if container is None:
        container = {}
    if not isinstance(container, dict) or len(container) != count:
        raise ValueError(f"观测数量不符: {label}")
    rows = []
    for i in range(1, count + 1):
        row = container.get(str(i))
        if not isinstance(row, dict):
            raise ValueError(f"观测不完整: {label} {i}")
        rows.append(row)
    return rows


def _codes(value):
    if not isinstance(value, str):
        return []
    return [part for part in value.split(",") if part]


def _shape(row, x, y, session):
    status = row.get("status")
    if status not in _STATUSES:
        status = "unknown"
    visibility = row.get("visibility")
    if not isinstance(visibility, str):
        visibility = "unknown"
    result = {
        "source": "InGame",
        "perspective": "player",
        "player_id": session.get("player"),
        "boot": session.get("boot"),
        "x": x,
        "y": y,
        "visibility": "out_of_bounds" if status == "out_of_bounds" else visibility,
        "status": status,
        "city": None,
        "neighbors": None,
        "city_tile_units": None,
        "siege_support": None,
        "attack_status": None,
        "attack_candidates": None,
        "our_units": None,
        "warnings": [],
    }
    if status != "visible_city":
        if status == "unknown":
            result["warnings"].append("面板状态未知")
        elif status == "city_lookup_unavailable":
            result["warnings"].append("Cities.GetCityInPlot 不可用，城市未知")
        return result

    raw_city = row.get("city") or {}
    health = _pool(raw_city.get("garrison_max"), raw_city.get("garrison_damage"))
    walls = _pool(raw_city.get("wall_max"), raw_city.get("wall_damage"))
    wall_max = raw_city.get("wall_max")
    raw_wall_buildings = raw_city.get("wall_buildings")
    wall_buildings = _codes(raw_wall_buildings)
    wall_building = _pick_wall(wall_buildings)
    walls["present"] = None if wall_max is None else wall_max > 0
    walls["building"] = wall_building
    walls["buildings"] = wall_buildings
    walls["tier"] = _WALL_TIERS.get(wall_building) if isinstance(wall_building, str) else None
    defense = raw_city.get("defense_strength")
    city = {
        "city_id": raw_city.get("city_id"),
        "name": raw_city.get("name"),
        "owner": raw_city.get("owner"),
        "owner_is_me": raw_city.get("owner_is_me"),
        "barbarian": raw_city.get("barbarian"),
        "at_war_with_me": raw_city.get("at_war_with_me"),
        "hostile": raw_city.get("hostile"),
        "population": raw_city.get("population"),
        "center_district_found": raw_city.get("center_district_found"),
        "defense_strength": defense,
        "defense_strength_display": math.floor(defense + 0.5) if _number(defense) else None,
        "ranged_strength": raw_city.get("ranged_strength"),
        "health": health,
        "walls": walls,
        "has_walls": walls["present"],
    }
    if city["center_district_found"] is not True:
        result["warnings"].append("未取得市中心区域（DISTRICT_CITY_CENTER），城防值为未知")

    tile_status = row.get("city_tile_units_status")
    city_tile_units = None
    if tile_status == "visible":
        raw_tile_units = _indexed(
            row.get("city_tile_units"), row.get("city_tile_units_count"), "city_tile_units"
        )
        city_tile_units = sorted((_visible_unit(u) for u in raw_tile_units), key=_unit_sort)
    elif tile_status == "unavailable":
        result["warnings"].append("城格单位列表不可用")

    raw_neighbors = row.get("neighbors") or {}
    neighbor_count = row.get("neighbor_count")
    if type(neighbor_count) is not int or neighbor_count < 0:
        raise ValueError("缺少有效邻格计数")
    neighbors = []
    for i in range(1, neighbor_count + 1):
        nb = raw_neighbors.get(str(i))
        if not isinstance(nb, dict):
            raise ValueError(f"观测不完整: neighbors {i}")
        units_status = nb.get("units_status")
        units = None
        if units_status == "visible":
            raw_units = _indexed(nb.get("units"), nb.get("units_count"), f"neighbors.{i}.units")
            units = sorted((_visible_unit(u) for u in raw_units), key=_unit_sort)
        neighbors.append({
            "index": i,
            "direction": nb.get("direction"),
            "x": nb.get("x"),
            "y": nb.get("y"),
            "visibility": nb.get("visibility") if isinstance(nb.get("visibility"), str) else "unknown",
            "river_crossing": nb.get("river_crossing"),
            "river_status": nb.get("river_status"),
            "units_status": units_status,
            "units": units,
            "unit_count": len(units) if units is not None else None,
        })

    adjacent = []
    for nb in neighbors:
        for unit in nb["units"] or []:
            role = unit.get("siege_role")
            if role in ("siege_tower", "battering_ram"):
                adjacent.append({
                    "unit_id": unit.get("unit_id"),
                    "role": role,
                    "owner": unit.get("owner"),
                    "relation": unit.get("relation"),
                    "x": unit.get("x"),
                    "y": unit.get("y"),
                })
    own = [a for a in adjacent if a["relation"] == "own"]
    hostile_adj = [a for a in adjacent if a["relation"] == "hostile"]
    siege_support = {
        "adjacent": adjacent,
        "our_siege_tower_adjacent": any(a["role"] == "siege_tower" for a in own),
        "our_battering_ram_adjacent": any(a["role"] == "battering_ram" for a in own),
        "hostile_siege_tower_adjacent": any(a["role"] == "siege_tower" for a in hostile_adj),
        "hostile_battering_ram_adjacent": any(a["role"] == "battering_ram" for a in hostile_adj),
    }

    result.update(city=city, city_tile_units=city_tile_units, neighbors=neighbors,
                  siege_support=siege_support)

    attack_status = row.get("attack_status")
    result["attack_status"] = attack_status if isinstance(attack_status, str) else "unknown"
    if attack_status == "target_not_hostile":
        result["our_units"] = []
        result["attack_candidates"] = []
        result["warnings"].append("目标城市不与我方交战，未评估攻击候选")
        return result
    if attack_status == "hostility_unknown":
        result["warnings"].append("无法判定目标城市外交关系，攻击候选未知")
        return result
    if attack_status == "not_player_turn":
        result["our_units"] = []
        result["attack_candidates"] = []
        result["warnings"].append("当前不是玩家行动阶段（AI_TURN/GAME_OVER），不评估也不报告攻击候选")
        return result
    if attack_status != "evaluated":
        result["warnings"].append("攻击评估状态未知")
        return result

    raw_ours = _indexed(row.get("our"), row.get("our_count"), "our")
    river_by_xy = {}
    for nb in neighbors:
        if nb["river_crossing"] is not None:
            river_by_xy[(nb["x"], nb["y"])] = nb["river_crossing"]
    our_units = []
    for raw in raw_ours:
        ux, uy = raw.get("x"), raw.get("y")
        can_now = raw.get("can_attack_now")
        if can_now is not None and type(can_now) is not bool:
            can_now = None
        our_units.append({
            "unit_id": raw.get("unit_id"),
            "unit_type": raw.get("unit_type"),
            "name": raw.get("name"),
            "owner": raw.get("owner"),
            "relation": raw.get("relation"),
            "x": ux,
            "y": uy,
            "hp": raw.get("hp"),
            "max_hp": raw.get("max_hp"),
            "moves": raw.get("moves"),
            "max_moves": raw.get("max_moves"),
            "attacks_remaining": raw.get("attacks_remaining"),
            "distance": raw.get("distance"),
            "combat": raw.get("combat"),
            "ranged_combat": raw.get("ranged_combat"),
            "bombard": raw.get("bombard"),
            "base_range": raw.get("base_range"),
            "domain": raw.get("domain"),
            "promotion_class": raw.get("promotion_class"),
            "zoc_locked": raw.get("zoc_locked"),
            "river_crossing_to_city": river_by_xy.get((ux, uy)),
            "siege_role": raw.get("siege_role"),
            "attack_capable": raw.get("attack_capable"),
            "engine_checked": raw.get("engine_checked") is True,
            "candidate_modes": _codes(raw.get("candidate_modes")),
            "can_attack_now": can_now,
            "limits": _codes(raw.get("limit_codes")),
        })
    our_units.sort(key=_unit_sort)
    candidates = [u["unit_id"] for u in our_units if u["can_attack_now"] is True]
    by_mode = {
        mode: sum(1 for u in our_units if u["can_attack_now"] is True and mode in u["candidate_modes"])
        for mode in ("melee", "ranged", "air")
    }
    result["our_units"] = our_units
    result["attack_candidates"] = candidates
    result["attack_summary"] = {
        "units_total": len(our_units),
        "candidate_count": len(candidates),
        "by_mode": by_mode,
    }
    result["limit_legend"] = dict(_LIMIT_LEGEND)
    return result


def dispatch(name, args, api):
    schema = next((t["inputSchema"] for t in TOOLS if t["name"] == name), None)
    if schema is None:
        raise ValueError("未知工具")
    if not isinstance(args, dict) or not set(schema["required"]) <= args.keys() <= schema["properties"].keys():
        raise ValueError("参数不全或包含额外字段")
    for key, value in args.items():
        spec = schema["properties"][key]
        if type(value) is not int or not spec["minimum"] <= value <= spec["maximum"]:
            raise ValueError(f"无效参数: {key}")
    x, y = args["x"], args["y"]

    def collect(session):
        query = (_QUERY.replace("__X__", str(x)).replace("__Y__", str(y))
                 .replace("__PLAYER_TURN__", "true" if session.get("phase") == "PLAYER_TURN" else "false"))
        data = _probe(api, session, query)
        return _shape(data, x, y, session)

    return _capture(api, collect)
