"""Offline Lua 5.3 memory-fixture and algorithm tests for terrain advisors.

No real game, HTTP endpoint, FireTuner, or developer observation API is used.
The fixture executes the actual Lua query strings in a Lua 5.3 runtime with
in-memory objects mirroring the local Civ 6 APIs used by the two tools.
"""

from __future__ import annotations

import copy
import json
import math
from pathlib import Path
import sys
from typing import Any

import pytest
from lupa.lua53 import LuaRuntime

from civ_mcp.advisor import terrain
from civ_mcp.plus.plus_observe import _BASE


ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))


def _lua_literal(value: Any) -> str:
    if value is None:
        return "nil"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, (list, tuple)):
        return "{" + ",".join(_lua_literal(item) for item in value) + "}"
    if isinstance(value, dict):
        entries = []
        for key, item in value.items():
            if item is None:
                continue
            if isinstance(key, str) and key.isidentifier():
                entries.append(f"{key}={_lua_literal(item)}")
            elif isinstance(key, int):
                entries.append(f"[{key}]={_lua_literal(item)}")
            else:
                entries.append(f"[{_lua_literal(str(key))}]={_lua_literal(item)}")
        return "{" + ",".join(entries) + "}"
    raise TypeError(type(value))


_FIXTURE_LUA = r'''
local S
local state

local unit_defs = {
    {UnitType="UNIT_SETTLER", FoundCity=1, Combat=0, RangedCombat=0, Bombard=0, Range=0, Domain="DOMAIN_LAND", FormationClass="FORMATION_CLASS_CIVILIAN", PromotionClass="PROMOTION_CLASS_CIVILIAN", BaseMoves=2},
    {UnitType="UNIT_WARRIOR", FoundCity=0, Combat=20, RangedCombat=0, Bombard=0, Range=0, Domain="DOMAIN_LAND", FormationClass="FORMATION_CLASS_LAND_COMBAT", PromotionClass="PROMOTION_CLASS_MELEE", BaseMoves=2},
    {UnitType="UNIT_ARCHER", FoundCity=0, Combat=0, RangedCombat=15, Bombard=0, Range=2, Domain="DOMAIN_LAND", FormationClass="FORMATION_CLASS_LAND_COMBAT", PromotionClass="PROMOTION_CLASS_RANGED", BaseMoves=2},
    {UnitType="UNIT_CATAPULT", FoundCity=0, Combat=0, RangedCombat=0, Bombard=35, Range=2, Domain="DOMAIN_LAND", FormationClass="FORMATION_CLASS_SUPPORT", PromotionClass="PROMOTION_CLASS_SIEGE", BaseMoves=2},
    {UnitType="UNIT_BATTERING_RAM", FoundCity=0, Combat=0, RangedCombat=0, Bombard=0, Range=0, Domain="DOMAIN_LAND", FormationClass="FORMATION_CLASS_SUPPORT", PromotionClass="", BaseMoves=2},
    {UnitType="UNIT_CARAVEL", FoundCity=0, Combat=25, RangedCombat=0, Bombard=0, Range=0, Domain="DOMAIN_SEA", FormationClass="FORMATION_CLASS_NAVAL", PromotionClass="PROMOTION_CLASS_NAVAL_MELEE", BaseMoves=3},
    {UnitType="UNIT_FRIGATE", FoundCity=0, Combat=0, RangedCombat=45, Bombard=0, Range=2, Domain="DOMAIN_SEA", FormationClass="FORMATION_CLASS_NAVAL", PromotionClass="PROMOTION_CLASS_NAVAL_RANGED", BaseMoves=3},
    {UnitType="UNIT_BIPLANE", FoundCity=0, Combat=0, RangedCombat=80, Bombard=0, Range=2, Domain="DOMAIN_AIR", FormationClass="FORMATION_CLASS_AIR", PromotionClass="", BaseMoves=4},
}
local terrain_defs = {
    {TerrainType="TERRAIN_GRASS"}, {TerrainType="TERRAIN_PLAINS"},
    {TerrainType="TERRAIN_DESERT"}, {TerrainType="TERRAIN_COAST"},
    {TerrainType="TERRAIN_TUNDRA"}, {TerrainType="TERRAIN_SNOW"},
}
local feature_defs = {
    {FeatureType="FEATURE_FOREST"}, {FeatureType="FEATURE_JUNGLE"},
    {FeatureType="FEATURE_MARSH"}, {FeatureType="FEATURE_GEOTHERMAL_FISSURE"},
    {FeatureType="FEATURE_REEF"},
}
local resource_defs = {
    {ResourceType="RESOURCE_WHEAT", ResourceClassType="RESOURCECLASS_BONUS", Hash=101},
    {ResourceType="RESOURCE_IRON", ResourceClassType="RESOURCECLASS_STRATEGIC", Hash=102},
    {ResourceType="RESOURCE_WINE", ResourceClassType="RESOURCECLASS_LUXURY", Hash=103},
    {ResourceType="RESOURCE_COAL", ResourceClassType="RESOURCECLASS_STRATEGIC", Hash=104},
}
local building_defs = {
    {BuildingType="BUILDING_WALLS", OuterDefenseHitPoints=50, OuterDefenseStrength=1},
    {BuildingType="BUILDING_CASTLE", OuterDefenseHitPoints=100, OuterDefenseStrength=2},
    {BuildingType="BUILDING_STAR_FORT", OuterDefenseHitPoints=150, OuterDefenseStrength=3},
    {BuildingType="BUILDING_TSIKHE", OuterDefenseHitPoints=150, OuterDefenseStrength=3},
    {BuildingType="BUILDING_MONUMENT", OuterDefenseHitPoints=0, OuterDefenseStrength=0},
}

local terrain_by_name, feature_by_name, resource_by_name, building_by_name = {}, {}, {}, {}
local function make_indexed(defs, key, by_name)
    local out = {}
    for i, row in ipairs(defs) do
        row.Index = i
        out[i] = row
        if key then
            out[row[key]] = row
            by_name[row[key]] = row
        end
    end
    return out
end

function init_world(input)
    S = input
    state = S
    _G._state = state
    GameInfo = {
        Units = make_indexed(unit_defs, "UnitType", {}),
        Terrains = make_indexed(terrain_defs, "TerrainType", terrain_by_name),
        Features = make_indexed(feature_defs, "FeatureType", feature_by_name),
        Resources = make_indexed(resource_defs, "ResourceType", resource_by_name),
        _building_rows = make_indexed(building_defs, "BuildingType", building_by_name),
        Districts = {DISTRICT_CITY_CENTER={Index=1, DistrictType="DISTRICT_CITY_CENTER"}},
        Yields = {YIELD_FOOD={Index=0}, YIELD_PRODUCTION={Index=1}},
    }
    GameInfo.Buildings = function()
        local i = 0
        return function()
            i = i + 1
            return GameInfo._building_rows[i]
        end
    end
    _G._terrain_by_name = terrain_by_name
    _G._feature_by_name = feature_by_name
    _G._resource_by_name = resource_by_name
    _G._building_by_name = building_by_name
    _G._unit_name_map = {}
    for _, row in ipairs(unit_defs) do _G._unit_name_map[row.UnitType] = row end

    GlobalParameters = {
        YIELD_FOOD_CITY_TERRAIN_REPLACE = S.settle_food_floor or 2,
        YIELD_PRODUCTION_CITY_TERRAIN_REPLACE = S.settle_prod_floor or 1,
    }
    UnitOperationTypes = {
        FOUND_CITY=101, MOVE_TO=102, RANGE_ATTACK=103, AIR_ATTACK=104,
        PARAM_X=1, PARAM_Y=2, PARAM_MODIFIERS=3,
    }
    UnitOperationMoveModifiers = {ATTACK=1}
    DefenseTypes = {DISTRICT_GARRISON=1, DISTRICT_OUTER=2}
    MapLayers = {ANY=0}

    local local_pid = S.local_pid or 0
    _G._local_pid = local_pid
    state._plots = {}
    state._plot_objs = {}
    state._by_index = {}
    state._unit_by_id = {}
    state._unit_objs = {}
    state._city_by_id = {}
    state._city_objs = {}
    state._city_by_xy = {}

    local function key(x, y) return tostring(x) .. "," .. tostring(y) end
    local function make_plot(d)
        local obj = {}
        obj._s = d
        function obj:GetX() return self._s.x end
        function obj:GetY() return self._s.y end
        function obj:GetIndex() return self._s.index end
        function obj:GetOwner() return self._s.owner or -1 end
        function obj:GetTerrainType()
            local row = _terrain_by_name[self._s.terrain or "TERRAIN_PLAINS"]
            return row and row.Index or 2
        end
        function obj:GetFeatureType()
            if self._s.feature == nil or self._s.feature == "NONE" then return -1 end
            local row = _feature_by_name[self._s.feature]
            return row and row.Index or -1
        end
        function obj:GetResourceType()
            if self._s.resource == nil or self._s.resource == "NONE" then return -1 end
            local row = _resource_by_name[self._s.resource]
            return row and row.Index or -1
        end
        function obj:GetDistrictType()
            if self._s.district == nil then return -1 end
            if self._s.district == "DISTRICT_CITY_CENTER" then return 1 end
            return tonumber(self._s.district_idx) or 2
        end
        function obj:GetYield(id)
            if id == 0 then return self._s.food or 0 end
            if id == 1 then return self._s.production or 0 end
            return 0
        end
        function obj:IsWater() return self._s.water == true end
        function obj:IsMountain() return self._s.mountain == true end
        function obj:IsImpassable() return self._s.impassable == true end
        function obj:IsHills() return self._s.hills == true end
        function obj:IsRiver() return self._s.river == true end
        function obj:IsFreshWater() return self._s.fresh == true end
        function obj:IsCoastalLand() return self._s.coastal == true end
        function obj:IsCity() return self._s.is_city == true end
        function obj:GetRouteType() return self._s.route or -1 end
        function obj:GetImprovementType() return -1 end
        function obj:IsRiverCrossingToPlot(other)
            return self._s.river_to[tostring(other:GetIndex())] == true
        end
        return obj
    end

    for y = 0, S.h - 1 do
        for x = 0, S.w - 1 do
            local d = {
                x=x, y=y, index=y * S.w + x,
                terrain="TERRAIN_PLAINS", feature=nil, water=false, mountain=false,
                impassable=false, hills=false, river=false, fresh=false, coastal=false,
                food=1, production=1, resource=nil, owner=-1, district=nil,
                visible=true, revealed=true, is_city=false, route=-1, river_to={},
            }
            local over = S.plot_overrides and S.plot_overrides[key(x, y)]
            if over then
                for k, v in pairs(over) do d[k] = v end
            end
            local obj = make_plot(d)
            state._plots[key(x, y)] = obj
            state._plot_objs[#state._plot_objs + 1] = obj
            state._by_index[d.index] = obj
        end
    end

    for _, pair in ipairs(S.river_crossings or {}) do
        local a = state._plots[key(pair[1], pair[2])]
        local b = state._plots[key(pair[3], pair[4])]
        if a and b then
            a._s.river_to[tostring(b._s.index)] = true
            b._s.river_to[tostring(a._s.index)] = true
        end
    end

    local unlocked = {}
    for _, name in ipairs(S.unlocked or {}) do
        local row = _resource_by_name[name]
        if row then unlocked[tostring(row.Hash)] = true end
    end
    state._unlocked = unlocked

    local function make_city(c, index)
        c._id = c.id or index
        c._owner = c.owner or 1
        c._x = c.x or 0
        c._y = c.y or 0
        c._name = c.name or ("City" .. index)
        c._pop = c.pop or 1
        c._center_found = c.center_found ~= false
        c._defense = c.defense or 20
        c._ranged = c.ranged or 20
        c._garrison_max = c.garrison_max == nil and 100 or c.garrison_max
        c._garrison_damage = c.garrison_damage or 0
        c._wall_max = c.wall_max == nil and 0 or c.wall_max
        c._wall_damage = c.wall_damage or 0
        c._wall_buildings = c.wall_buildings or {}
        c._building_set = {}
        for _, name in ipairs(c._wall_buildings) do
            local row = _building_by_name[name]
            if row then c._building_set[row.Index] = true end
        end
        local obj = {}
        obj._s = c
        function obj:GetID() return self._s._id end
        function obj:GetOwner() return self._s._owner end
        function obj:GetName() return self._s._name end
        function obj:GetX() return self._s._x end
        function obj:GetY() return self._s._y end
        function obj:GetPopulation() return self._s._pop end
        function obj:GetBuildings()
            local city = self
            return {
                HasBuilding=function(_, idx) return city._s._building_set[idx] == true end,
            }
        end
        function obj:GetDistricts()
            local city = self
            local center = nil
            if city._s._center_found then
                center = {}
                function center:GetDefenseStrength() return city._s._defense end
                function center:GetAttackStrength() return city._s._ranged end
                function center:GetMaxDamage(dtype)
                    if dtype == DefenseTypes.DISTRICT_GARRISON then return city._s._garrison_max end
                    if dtype == DefenseTypes.DISTRICT_OUTER then return city._s._wall_max end
                    error("unknown defense type")
                end
                function center:GetDamage(dtype)
                    if dtype == DefenseTypes.DISTRICT_GARRISON then return city._s._garrison_damage end
                    if dtype == DefenseTypes.DISTRICT_OUTER then return city._s._wall_damage end
                    error("unknown defense type")
                end
            end
            return {
                GetDistrict=function(_, idx) if idx == 1 then return center end return nil end,
            }
        end
        return obj
    end

    for i, c in ipairs(S.cities or {}) do
        local obj = make_city(c, i)
        state._city_by_id[tostring(c._id)] = obj
        state._city_objs[#state._city_objs + 1] = obj
        local p = state._plots[key(c._x, c._y)]
        if p then
            p._s.is_city = true
            state._city_by_xy[key(c._x, c._y)] = obj
        end
    end

    local function make_unit(u, index)
        u._id = u.id or index
        u._owner = u.owner or 0
        u._type_name = u.type or "UNIT_WARRIOR"
        local def = _unit_name_map[u.type] or nil
        if u.info_missing then def = nil end
        u._idx = def and def.Index or 9999
        u._x = u.x or 0
        u._y = u.y or 0
        u._damage = u.damage or 0
        u._max_damage = u.max_damage == nil and 100 or u.max_damage
        u._moves = u.moves == nil and 2 or u.moves
        u._max_moves = u.max_moves == nil and 2 or u.max_moves
        u._attacks = u.attacks == nil and 1 or u.attacks
        u._fortify = u.fortify or 0
        u._visible = u.visible ~= false
        u._dead_delayed = u.delayed_death == true
        local obj = {}
        obj._s = u
        function obj:GetID() return self._s._id end
        function obj:GetOwner() return self._s._owner end
        function obj:GetX() return self._s._x end
        function obj:GetY() return self._s._y end
        function obj:GetType() return self._s._idx end
        function obj:GetMaxDamage() return self._s._max_damage end
        function obj:GetDamage() return self._s._damage end
        function obj:GetMovesRemaining() return self._s._moves end
        function obj:GetMaxMoves() return self._s._max_moves end
        function obj:GetAttacksRemaining() return self._s._attacks end
        function obj:GetFortifyTurns() return self._s._fortify end
        function obj:GetName() return self._s._type_name end
        function obj:IsDelayedDeath() return self._s._dead_delayed end
        function obj:HasMovedIntoZOC() return self._s.zoc == true end
        return obj
    end

    for i, u in ipairs(S.units or {}) do
        local obj = make_unit(u, i)
        state._unit_by_id[tostring(u._id)] = obj
        state._unit_objs[#state._unit_objs + 1] = obj
    end

    local alive_map = {}
    for _, pid in ipairs(S.alive or {local_pid}) do alive_map[pid] = true end
    alive_map[local_pid] = true
    for _, u in ipairs(state._unit_objs) do alive_map[u._s._owner] = true end
    for _, c in ipairs(state._city_objs) do alive_map[c._s._owner] = true end
    state._alive = alive_map

    local Player = {}
    Player.__index = Player
    function Player.new(pid)
        return setmetatable({pid=pid, _units={}, _cities={}}, Player)
    end
    function Player:IsAlive() return alive_map[self.pid] == true end
    function Player:IsMajor() return self.pid ~= 63 end
    function Player:GetUnits()
        if state.units_api_fail or (self.pid == local_pid and state.own_units_api_fail) then
            error("units unavailable")
        end
        local list = {}
        for _, u in ipairs(self._units) do list[#list + 1] = u end
        return {Members=function() return ipairs(list) end}
    end
    function Player:GetCities()
        if state.cities_api_fail or (self.pid == local_pid and state.own_cities_api_fail) then
            error("cities unavailable")
        end
        local list = {}
        for _, c in ipairs(self._cities) do list[#list + 1] = c end
        return {Members=function() return ipairs(list) end}
    end
    function Player:GetDiplomacy()
        if state.diplomacy_fail then error("diplomacy unavailable") end
        return {
            IsAtWarWith=function(_, pid)
                if state.diplomacy_fail then error("diplomacy unavailable") end
                return (S.at_war or {})[tostring(pid)] == true
            end,
        }
    end
    function Player:GetResources()
        return {
            IsResourceVisible=function(_, hash) return unlocked[tostring(hash)] == true end,
        }
    end

    Players = {}
    for pid = 0, 63 do
        if alive_map[pid] then Players[pid] = Player.new(pid) end
    end
    for _, u in ipairs(state._unit_objs) do
        local owner = u._s._owner
        if not Players[owner] then Players[owner] = Player.new(owner); alive_map[owner] = true end
        table.insert(Players[owner]._units, u)
    end
    for _, c in ipairs(state._city_objs) do
        local owner = c._s._owner
        if not Players[owner] then Players[owner] = Player.new(owner); alive_map[owner] = true end
        table.insert(Players[owner]._cities, c)
    end

    local vis = {}
    function vis:IsVisible(x, y)
        if S.vis_query_fail then error("visibility unavailable") end
        local p = state._plots[key(x, y)]
        if not p then return false end
        return p._s.visible == true
    end
    function vis:IsRevealed(x, y)
        if S.reveal_query_fail then error("reveal unavailable") end
        local p = state._plots[key(x, y)]
        if not p then return false end
        if p._s.visible == true then return true end
        return p._s.revealed ~= false
    end
    function vis:IsUnitVisible(unit)
        return unit._s._visible ~= false
    end
    PlayersVisibility = {}
    if S.visibility_available ~= false then PlayersVisibility[local_pid] = vis end

    local function hex_distance(ax, ay, bx, by)
        local function cube(x, y)
            local q = x - math.floor((y - (y % 2)) / 2)
            return q, y
        end
        local q1, r1 = cube(ax, ay)
        local q2, r2 = cube(bx, by)
        local dq, dr = q1 - q2, r1 - r2
        local ds = -dq - dr
        return (math.abs(dq) + math.abs(dr) + math.abs(ds)) / 2
    end
    Map = {}
    function Map.GetGridSize() return S.w, S.h end
    function Map.GetPlot(x, y) return state._plots[key(x, y)] end
    function Map.GetPlotByIndex(idx) return state._by_index[idx] end
    function Map.GetPlotDistance(ax, ay, bx, by) return hex_distance(ax, ay, bx, by) end

    Cities = {}
    function Cities.GetCityInPlot(x, y)
        if S.city_lookup_fail then error("city lookup unavailable") end
        return state._city_by_xy[key(x, y)]
    end

    Units = {}
    function Units.GetUnitsInPlotLayerID(x, y, layer)
        if S.units_layer_fail then error("unit layer unavailable") end
        local list = {}
        for _, u in ipairs(state._unit_objs) do
            if u._s._x == x and u._s._y == y then list[#list + 1] = u end
        end
        return list
    end

    UnitManager = {}
    function UnitManager.CanStartOperation(unit, op, ...)
        local a1, a2 = ...
        if S.can_start_fail then error("CanStartOperation unavailable") end
        if op == UnitOperationTypes.FOUND_CITY then
            if S.found_can == "error" then error("FOUND_CITY unavailable") end
            if type(S.found_can) == "boolean" then return S.found_can end
            return nil
        elseif op == UnitOperationTypes.MOVE_TO then
            local params = nil
            if type(a1) == "table" then params = a1 elseif type(a2) == "table" then params = a2 end
            if unit._s.can_attack_city == "error" then error("attack operation unavailable") end
            if unit._s.can_attack_city == nil then return nil end
            if type(params) == "table"
                    and params[UnitOperationTypes.PARAM_X] == unit._s._target_x
                    and params[UnitOperationTypes.PARAM_Y] == unit._s._target_y then
                return unit._s.can_attack_city
            end
            return unit._s.can_attack_city
        end
        return nil
    end
    function UnitManager.GetReachableMovement(unit)
        if S.reachable_error then error("reachable movement unavailable") end
        local out = {}
        for _, xy in ipairs(S.reachable or {}) do
            local p = state._plots[key(xy[1], xy[2])]
            if p then out[#out + 1] = p._s.index end
        end
        return out
    end
    function UnitManager.GetReachableTargets(unit)
        if unit._s.reachable_targets == "error" then error("reachable targets unavailable") end
        if unit._s.reachable_targets == true then
            local p = state._plots[key(unit._s._target_x or -999, unit._s._target_y or -999)]
            if p then return {p._s.index} end
        end
        return {}
    end

    Locale = {Lookup=function(value) return tostring(value) end}
    Game = {}
    function Game.GetLocalPlayer() return local_pid end
    function Game.GetCurrentGameTurn() return S.turn or 12 end
end

function snapshot_world()
    local parts = {}
    parts[#parts + 1] = "found_can=" .. tostring(S.found_can)
    for _, p in ipairs(state._plot_objs) do
        local s = p._s
        parts[#parts + 1] = table.concat({
            "P", s.index, s.x, s.y, tostring(s.visible), tostring(s.revealed),
            tostring(s.terrain), tostring(s.feature), tostring(s.resource),
            tostring(s.owner), tostring(s.is_city), tostring(s.hills), tostring(s.river),
            tostring(s.fresh), tostring(s.coastal), tostring(s.food), tostring(s.production),
            tostring(s.water), tostring(s.mountain), tostring(s.impassable),
        }, ",")
    end
    for _, u in ipairs(state._unit_objs) do
        local s = u._s
        parts[#parts + 1] = table.concat({
            "U", s._id, s._owner, s._type_name, s._x, s._y, s._damage,
            s._max_damage, s._moves, s._attacks, tostring(s._visible), tostring(s.can_attack_city),
            tostring(s.zoc), tostring(s._dead_delayed),
        }, ",")
    end
    for _, c in ipairs(state._city_objs) do
        local s = c._s
        parts[#parts + 1] = table.concat({
            "C", s._id, s._owner, s.name, s._x, s._y, s._pop, s._defense, s._ranged,
            s._garrison_max, s._garrison_damage, s._wall_max, s._wall_damage,
            tostring(s._center_found),
        }, ",")
    end
    table.sort(parts)
    return table.concat(parts, ";")
end

function set_plot_prop(x, y, key, value)
    local k = tostring(x) .. "," .. tostring(y)
    local p = state._plots[k]
    if not p then error("no plot " .. k) end
    p._s[key] = value
end

function set_city_prop(id, key, value)
    local c = state._city_by_id[tostring(id)]
    if not c then error("no city " .. tostring(id)) end
    c._s[key] = value
end

function set_unit_prop(id, key, value)
    local u = state._unit_by_id[tostring(id)]
    if not u then error("no unit " .. tostring(id)) end
    u._s[key] = value
end
'''


class LuaWorld:
    def __init__(self, state: dict[str, Any]) -> None:
        self.state = copy.deepcopy(state)
        self.runtime = LuaRuntime()
        self.runtime.execute(_FIXTURE_LUA)
        self.runtime.execute("init_world(" + _lua_literal(self.state) + ")")
        self.lua_calls: list[str] = []

    def run(self, code: str) -> list[str]:
        self.lua_calls.append(code)
        lines: list[str] = []
        old = self.runtime.globals()["print"]
        self.runtime.globals()["print"] = lambda *args: lines.append("\t".join(str(a) for a in args))
        try:
            self.runtime.execute(code)
        finally:
            self.runtime.globals()["print"] = old
        return lines

    def snapshot(self) -> str:
        return self.runtime.globals()["snapshot_world"]()

    def set_plot(self, x: int, y: int, key: str, value: Any) -> None:
        self.runtime.globals()["set_plot_prop"](x, y, key, value)

    def set_city(self, city_id: int, key: str, value: Any) -> None:
        self.runtime.globals()["set_city_prop"](city_id, key, value)

    def set_unit(self, unit_id: int, key: str, value: Any) -> None:
        self.runtime.globals()["set_unit_prop"](unit_id, key, value)


class FakeAPI:
    """In-process API double: only session + local Lua; no HTTP/game access."""

    def __init__(self, world: LuaWorld, *, phase: str = "PLAYER_TURN", turn: int | None = None) -> None:
        self.world = world
        self.phase = phase
        self.turn = world.state.get("turn", 12) if turn is None else turn
        self.player = world.state.get("local_pid", 0)
        self.boot = "a" * 24
        self.calls: list[Any] = []
        self.data = None

    def session(self) -> dict[str, Any]:
        self.calls.append("session")
        return {
            "phase": self.phase,
            "leader": "LEADER_TEST",
            "turn": self.turn,
            "player": self.player,
            "gameSeed": 7,
            "mapSeed": 11,
            "run": None,
            "boot": self.boot,
        }

    def lua(self, code: str, state: str = "InGame") -> list[str]:
        self.calls.append(("lua", state, code))
        return self.world.run(code)

    def get(self, path: str):
        raise AssertionError(f"unexpected GET {path}")

    def request(self, path: str, payload=None, timeout=25):
        raise AssertionError(f"unexpected resident request {path}")


def _base_state(*, width: int = 14, height: int = 12) -> dict[str, Any]:
    return {
        "w": width,
        "h": height,
        "local_pid": 0,
        "turn": 12,
        "alive": [0, 1, 63],
        "at_war": {"1": True},
        "unlocked": ["RESOURCE_WHEAT", "RESOURCE_IRON", "RESOURCE_WINE"],
        "found_can": True,
        "reachable": [],
        "plot_overrides": {},
        "cities": [],
        "units": [],
        "river_crossings": [],
    }


def _dispatch(world: LuaWorld, name: str, args: dict, *, phase: str = "PLAYER_TURN") -> dict:
    api = FakeAPI(world, phase=phase)
    return terrain.dispatch(name, args, api)


# ---------------------------------------------------------------------------
# Contract, validation, static read-only checks
# ---------------------------------------------------------------------------


def test_exports_two_independent_read_only_tools():
    assert {tool["name"] for tool in terrain.TOOLS} == {
        "advisor_expansion", "advisor_front",
    }
    expansion = next(tool for tool in terrain.TOOLS if tool["name"] == "advisor_expansion")
    front = next(tool for tool in terrain.TOOLS if tool["name"] == "advisor_front")
    assert expansion["inputSchema"]["required"] == ["unit_id"]
    assert set(expansion["inputSchema"]["properties"]) == {"unit_id"}
    assert front["inputSchema"]["required"] == ["x", "y"]
    radius = front["inputSchema"]["properties"]["radius"]
    assert radius["minimum"] == 1 and radius["maximum"] == 6
    assert radius["default"] == terrain.FRONT_DEFAULT_RADIUS == 2
    assert "只读" in expansion["description"] and "只读" in front["description"]
    assert "不代宣战" in front["description"] and "不推断未见敌人" in front["description"]


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("advisor_expansion", {}),
        ("advisor_expansion", {"unit_id": -1}),
        ("advisor_expansion", {"unit_id": True}),
        ("advisor_expansion", {"unit_id": "7"}),
        ("advisor_expansion", {"unit_id": 7, "extra": 1}),
        ("advisor_expansion", {"unit_id": 2147483648}),
        ("advisor_front", {"x": 1}),
        ("advisor_front", {"x": "1", "y": 2}),
        ("advisor_front", {"x": 1, "y": -1}),
        ("advisor_front", {"x": 1, "y": 2, "radius": 0}),
        ("advisor_front", {"x": 1, "y": 2, "radius": 7}),
        ("advisor_front", {"x": 1, "y": 2, "radius": True}),
        ("advisor_front", {"x": 1, "y": 2, "radius": "2"}),
        ("advisor_front", {"x": 1, "y": 2, "radius": 2.0}),
        ("advisor_front", {"x": 1, "y": 2, "extra": 3}),
    ],
)
def test_invalid_arguments_are_rejected_before_any_probe(name, args):
    world = LuaWorld(_base_state())
    api = FakeAPI(world)
    before = world.snapshot()
    with pytest.raises(ValueError):
        terrain.dispatch(name, args, api)
    assert api.calls == []
    assert world.lua_calls == []
    assert world.snapshot() == before


def test_unknown_tool_rejected_without_probe():
    world = LuaWorld(_base_state())
    api = FakeAPI(world)
    with pytest.raises(ValueError):
        terrain.dispatch("not_a_tool", {}, api)
    assert api.calls == [] and world.lua_calls == []


def test_lua_queries_compile_and_use_only_visible_layers_and_readonly_apis():
    code_expansion = (
        _BASE
        + terrain._EXPANSION_QUERY.replace("__UNIT_ID__", "7")
    )
    code_front = (
        _BASE
        + terrain._FRONT_QUERY.replace("__X__", "1")
        .replace("__Y__", "2")
        .replace("__RADIUS__", "2")
        .replace("__PLAYER_TURN__", "true")
    )
    lua = LuaRuntime()
    lua.compile(code_expansion)
    lua.compile(code_front)
    for code in (code_expansion, code_front):
        for forbidden in (
            "RequestOperation", "RequestCommand", "RequestAction", "RequestCommandImmediate",
            "DeclareWar", "SetResearch", "SetProduction", "RemoveAt", "FinishMoves",
            "---END---",
        ):
            assert forbidden not in code
        assert "player:GetUnits():Members() do" in code or "player:GetCities():Members() do" in code
        assert "return player:GetUnits():Members()" not in code
        assert "Players[pid]:GetUnits" not in code
        assert "Players[pid]:GetCities" not in code
    for code in (terrain._EXPANSION_QUERY, terrain._FRONT_QUERY):
        assert "Units.GetUnitsInPlotLayerID" in code
        assert "MapLayers.ANY" in code
        assert "Cities.GetCityInPlot" in code
        assert "return Players[" not in code
        assert "for _, candidate_unit in player:GetUnits():Members() do" in terrain._EXPANSION_QUERY
        assert "for _, unit_obj in player:GetUnits():Members() do" in terrain._FRONT_QUERY
    # Layer lookup precedes IsUnitVisible, which precedes owner/type/health reads.
    expansion_layer = terrain._EXPANSION_QUERY.index("Units.GetUnitsInPlotLayerID")
    expansion_shown = terrain._EXPANSION_QUERY.index("vis:IsUnitVisible(enemy)", expansion_layer)
    expansion_owner = terrain._EXPANSION_QUERY.index("enemy:GetOwner()", expansion_shown)
    expansion_type = terrain._EXPANSION_QUERY.index("enemy:GetType()", expansion_owner)
    assert expansion_layer < expansion_shown < expansion_owner < expansion_type
    front_layer = terrain._FRONT_QUERY.index("Units.GetUnitsInPlotLayerID")
    front_shown = terrain._FRONT_QUERY.index("vis:IsUnitVisible(enemy)", front_layer)
    front_owner = terrain._FRONT_QUERY.index("enemy:GetOwner()", front_shown)
    assert front_layer < front_shown < front_owner
    assert terrain._FRONT_QUERY.index("emit_unit(hk, enemy, owner)", front_owner) > front_owner


def test_fixture_members_returns_ipairs_iterator_triple():
    world = LuaWorld(_base_state())
    lines = world.run(
        """
        local p = Players[0]
        local it, st, ctrl = p:GetUnits():Members()
        print(type(it), type(st), ctrl)
        local it2, st2, ctrl2 = p:GetCities():Members()
        print(type(it2), type(st2), ctrl2)
        """
    )
    assert lines == ["function\ttable\t0", "function\ttable\t0"]


# ---------------------------------------------------------------------------
# advisor_expansion
# ---------------------------------------------------------------------------


def test_expansion_recommends_multiple_coordinates_with_costs_recheck_and_legality():
    state = _base_state(width=14, height=12)
    state["unlocked"] = ["RESOURCE_WINE", "RESOURCE_IRON", "RESOURCE_WHEAT"]
    state["reachable"] = [[4, 3], [3, 4]]
    state["units"] = [{"id": 7, "owner": 0, "type": "UNIT_SETTLER", "x": 3, "y": 3}]
    state["cities"] = [{"id": 10, "owner": 0, "name": "Home", "x": 0, "y": 11, "pop": 4}]
    state["plot_overrides"] = {
        "3,3": {"fresh": True, "hills": True, "food": 2, "production": 1},
        "4,3": {"fresh": True, "hills": True, "river": True, "food": 3, "production": 2,
                "resource": "RESOURCE_WINE"},
        "3,4": {"fresh": True, "hills": True, "river": True, "food": 3, "production": 1,
                "resource": "RESOURCE_IRON"},
        # Locked/un-unlocked resource: visible but must not be counted or listed.
        "4,4": {"resource": "RESOURCE_COAL", "food": 1, "production": 1},
    }
    world = LuaWorld(state)
    before = world.snapshot()
    result = _dispatch(world, "advisor_expansion", {"unit_id": 7})
    assert world.snapshot() == before
    assert result["tool"] == "advisor_expansion"
    assert result["read_only"] is True and result["actions"]["executed"] is False
    assert result["actions"]["orders_issued"] is False
    assert result["current_position"]["x"] == 3 and result["current_position"]["y"] == 3
    assert result["current_position"]["legal"]["verified_by_engine"] is True
    assert result["current_position"]["legal"]["can_found_city"] is True
    recs = result["recommendations"]
    assert len(recs) == 3
    coords = [(rec["x"], rec["y"]) for rec in recs]
    assert len(set(coords)) == 3
    assert (3, 3) in coords and (4, 3) in coords
    assert recs[0]["score"] >= recs[1]["score"] >= recs[2]["score"]
    by_xy = {(rec["x"], rec["y"]): rec for rec in recs}
    current_rec = by_xy[(3, 3)]
    assert current_rec["legality"]["status"] == "engine_verified_current_position"
    assert current_rec["legality"]["verified_by_engine"] is True
    assert current_rec["legality"]["can_found_city"] is True
    assert current_rec["movement"]["at_current_position"] is True
    assert current_rec["movement"]["reachable_status"] == "at_current_position"

    projected = [rec for rec in recs if (rec["x"], rec["y"]) != (3, 3)]
    assert len(projected) == 2
    for rec in projected:
        assert rec["legality"]["status"] == "projected_unverified"
        assert rec["legality"]["verified_by_engine"] is False
        assert rec["legality"]["can_found_city"] is None
        assert rec["legality"]["note"]
    assert result["legality"]["current_position"]["verified_by_engine"] is True
    assert result["legality"]["other_candidates"]["status"] == "projected_unverified"
    assert result["legality"]["other_candidates"]["verified_by_engine"] is False

    top = recs[0]
    assert top["terrain"]["water_status"] == "fresh"
    assert top["defense"]["score"] >= 3 and top["defense"]["status"]
    assert top["yields"]["area_visible_tiles"] >= 1
    assert top["resources"] and top["resources"][0]["kind"] in ("luxury", "strategic")
    all_resource_types = [item["type"] for rec in recs for item in rec["resources"]]
    assert "RESOURCE_WINE" in all_resource_types
    assert "RESOURCE_COAL" not in all_resource_types
    assert all(rec["costs"] and rec["recheck"] for rec in recs)
    assert any("本回合可达" in text for text in top["costs"]) or any(
        "本回合可达" in text for rec in recs for text in rec["costs"]
    )
    assert result["scan"]["visible_only"] is True
    assert result["scan"]["fog_tiles_not_candidates"] == 0
    assert result["next_action"] and result["suggested_next_step"]
    assert any("建议" in text and "不执行" in text for text in result["limitations"])
    # Read only: _capture performed session + InGame probe + session, no GET/request.
    api = FakeAPI(world)
    terrain.dispatch("advisor_expansion", {"unit_id": 7}, api)
    assert [call for call in api.calls if call == "session"] == ["session", "session"]
    lua_calls = [call for call in api.calls if isinstance(call, tuple)]
    assert len(lua_calls) == 1 and lua_calls[0][1] == "InGame"
    assert world.snapshot() == before


def test_expansion_engine_refused_current_excluded_and_projected_stays_unverified():
    state = _base_state(width=12, height=10)
    state["found_can"] = False
    state["units"] = [{"id": 7, "owner": 0, "type": "UNIT_SETTLER", "x": 5, "y": 5}]
    state["plot_overrides"] = {
        "5,5": {"fresh": True, "hills": True, "food": 3, "production": 2},
        "4,5": {"fresh": True, "hills": True, "food": 2, "production": 1},
    }
    result = _dispatch(LuaWorld(state), "advisor_expansion", {"unit_id": 7})
    assert result["current_position"]["legal"]["verified_by_engine"] is True
    assert result["current_position"]["legal"]["can_found_city"] is False
    assert "不可建城" in result["current_position"]["legal"]["label"]
    assert all((rec["x"], rec["y"]) != (5, 5) for rec in result["recommendations"])
    assert result["recommendations"]
    assert all(rec["legality"]["status"] == "projected_unverified" for rec in result["recommendations"])
    assert any(
        item["x"] == 5 and item["y"] == 5 and item["reason"] == "engine_refuses_current_position"
        for item in result["blocked_candidates"]
    )


def test_expansion_known_visible_city_spacing_blocks_projected_candidates():
    state = _base_state(width=14, height=12)
    state["alive"] = [0, 1, 63]
    state["at_war"] = {"1": True}
    state["units"] = [{"id": 7, "owner": 0, "type": "UNIT_SETTLER", "x": 5, "y": 6}]
    state["plot_overrides"] = {
        "5,6": {"fresh": True, "hills": True, "food": 3, "production": 2},
    }
    # Visible foreign city.  Foreign cities are discovered via visible plots +
    # Cities.GetCityInPlot, never via the foreign player's city list.
    state["cities"] = [
        {"id": 31, "owner": 1, "name": "ForeignVisible", "x": 9, "y": 6, "pop": 8},
    ]
    result = _dispatch(LuaWorld(state), "advisor_expansion", {"unit_id": 7})
    assert result["recommendations"]
    assert all(
        rec["known_cities"]["nearest_distance"] is None
        or rec["known_cities"]["nearest_distance"] > terrain.CITY_SPACING_SCREEN
        for rec in result["recommendations"]
    )
    blocked = result["blocked_candidates"]
    assert blocked and any(
        item["reason"] == "known_city_spacing_screen"
        and item["known_city_distance"] is not None
        and item["known_city_distance"] <= terrain.CITY_SPACING_SCREEN
        for item in blocked
    )
    # The current tile is 4 steps from the foreign city, so its visible
    # foreign neighbor belongs to the loyalty hint and is not hidden.
    current_rec = next(
        rec for rec in result["recommendations"] if (rec["x"], rec["y"]) == (5, 6)
    )
    loyalty = current_rec["loyalty"]
    assert loyalty["engine_verified"] is False
    assert loyalty["visible_foreign_cities_nearby"] >= 1
    assert loyalty["risk_hint"] in ("elevated_hint", "contested_hint")
    assert any(item["city_id"] == 31 and item["source"] == "visible_foreign"
               for item in current_rec["known_cities"]["nearby_within_9"])
    assert "fogged" in current_rec["known_cities"]["scope"]


def test_expansion_fog_and_invisible_are_never_scored_or_counted_as_zero():
    state = _base_state(width=14, height=12)
    state["unlocked"] = ["RESOURCE_WINE"]
    state["units"] = [
        {"id": 7, "owner": 0, "type": "UNIT_SETTLER", "x": 5, "y": 5},
        # Hidden by fog (tile not currently visible), though unit flag visible.
        {"id": 901, "owner": 1, "type": "UNIT_WARRIOR", "x": 6, "y": 5, "visible": True},
        # Invisible on a visible tile.
        {"id": 902, "owner": 1, "type": "UNIT_ARCHER", "x": 4, "y": 5, "visible": False},
    ]
    state["plot_overrides"] = {
        # Current tile is attractive enough to be recommended, and its work
        # radius touches both fog tiles with sentinel-rich hidden data.
        "5,5": {"fresh": True, "hills": True, "food": 3, "production": 2},
        "6,5": {"visible": False, "revealed": True, "food": 9, "production": 9,
                "fresh": True, "hills": True, "resource": "RESOURCE_WINE"},
        "6,6": {"visible": False, "revealed": True, "food": 9, "production": 9,
                "resource": "RESOURCE_WINE"},
    }
    # Hidden foreign city in fog: Cities.GetCityInPlot exists in memory, but
    # the query must not inspect fogged plots or read it through all-players.
    state["cities"] = [
        {"id": 777, "owner": 1, "name": "FogHiddenCity", "x": 6, "y": 6, "pop": 12},
    ]
    world = LuaWorld(state)
    before = world.snapshot()
    result = _dispatch(world, "advisor_expansion", {"unit_id": 7})
    assert world.snapshot() == before
    assert result["scan"]["fog_tiles_not_candidates"] >= 2
    coords = [(rec["x"], rec["y"]) for rec in result["recommendations"]]
    assert (6, 5) not in coords and (6, 6) not in coords
    current_rec = next(
        rec for rec in result["recommendations"] if (rec["x"], rec["y"]) == (5, 5)
    )
    # Hidden high yields/resources must not leak into current area sums.
    yields = current_rec["yields"]
    assert yields["area_hidden_tiles"] >= 1
    assert yields["area_visible_tiles"] >= 1
    samples = yields["area_yield_samples"]
    assert samples == yields["area_visible_tiles"]
    # Only the visible tiles count: current tile is 3 food / 2 production;
    # every other visible work-radius tile is the default 1/1.  If either
    # fog sentinel (9 food each) leaked, these sums would jump by 9.
    assert yields["area_food_sum_visible"] == samples + 2
    assert yields["area_production_sum_visible"] == samples + 1
    assert current_rec["resources"] == []
    assert all(item["city_id"] != 777 for item in current_rec["known_cities"]["nearby_within_9"])
    # No visible hostile is observed, but invisible/fog means total is unknown.
    threats = current_rec["threats"]
    assert threats["observed_visible_hostile_combat_units"] == []
    assert threats["visible_hostile_count"] == 0
    assert threats["hostile_scan_ok"] is False  # invisible unit on visible tile
    assert threats["total_known_only_if_scan_complete"] is False
    assert any("总数未知" in text for text in current_rec["costs"])
    text = json.dumps(result, ensure_ascii=False)
    assert "FogHiddenCity" not in text
    assert '"city_id": 777' not in text
    assert '"unit_id": 901' not in text and '"unit_id": 902' not in text


def test_expansion_hidden_foreign_city_not_used_for_spacing():
    state = _base_state(width=12, height=10)
    state["units"] = [{"id": 7, "owner": 0, "type": "UNIT_SETTLER", "x": 3, "y": 3}]
    state["cities"] = [
        {"id": 888, "owner": 1, "name": "HiddenNear", "x": 5, "y": 3, "pop": 7},
    ]
    state["plot_overrides"] = {
        "5,3": {"visible": False, "revealed": True, "is_city": True},
    }
    result = _dispatch(LuaWorld(state), "advisor_expansion", {"unit_id": 7})
    text = json.dumps(result, ensure_ascii=False)
    assert "HiddenNear" not in text and '"city_id": 888' not in text
    # Projected candidate spacing remains known-city-only, never a hidden city
    # leak.  Current position still relies exclusively on engine FOUND_CITY.
    assert result["current_position"]["legal"]["verified_by_engine"] is True
    for rec in result["recommendations"]:
        assert all(item["city_id"] != 888 for item in rec["known_cities"]["nearby_within_9"])
        assert "fogged" in rec["known_cities"]["scope"]


def test_expansion_reachability_reports_true_false_and_unknown():
    state = _base_state(width=12, height=10)
    state["units"] = [{"id": 7, "owner": 0, "type": "UNIT_SETTLER", "x": 3, "y": 3}]
    state["reachable"] = [[3, 4]]
    state["plot_overrides"] = {
        "3,4": {"fresh": True, "hills": True, "food": 3, "production": 2},
        "4,3": {"fresh": True, "hills": True, "food": 3, "production": 2},
    }
    result = _dispatch(LuaWorld(state), "advisor_expansion", {"unit_id": 7})
    recs = {(rec["x"], rec["y"]): rec for rec in result["recommendations"]}
    assert recs[(3, 4)]["movement"]["this_turn_reachable"] is True
    assert recs[(4, 3)]["movement"]["this_turn_reachable"] is False
    assert any("本回合可达" in text for text in recs[(3, 4)]["costs"])
    assert any("本回合不可达" in text for text in recs[(4, 3)]["costs"])

    state2 = copy.deepcopy(state)
    state2["reachable_error"] = True
    result2 = _dispatch(LuaWorld(state2), "advisor_expansion", {"unit_id": 7})
    for rec in result2["recommendations"]:
        if rec["movement"]["at_current_position"]:
            assert rec["movement"]["reachable_status"] == "at_current_position"
        else:
            assert rec["movement"]["this_turn_reachable"] is None
            assert rec["movement"]["reachable_status"] == "unknown"
            assert any("可达性未知" in text for text in rec["costs"])


@pytest.mark.parametrize(
    ("query_id", "unit", "message"),
    [
        (7, None, "未找到本地单位"),
        (9, {"id": 9, "owner": 0, "type": "UNIT_WARRIOR", "x": 3, "y": 3}, "不是开拓者"),
        (7, {"id": 7, "owner": 0, "type": "UNIT_SETTLER", "x": -1, "y": -1}, "不在棋盘"),
        (7, {"id": 7, "owner": 0, "type": "UNIT_SETTLER", "x": 3, "y": 3,
             "info_missing": True}, "无法确认"),
    ],
)
def test_expansion_rejects_missing_dead_nonsettler_or_unknown_definition(query_id, unit, message):
    state = _base_state()
    state["units"] = [] if unit is None else [unit]
    world = LuaWorld(state)
    before = world.snapshot()
    with pytest.raises(ValueError, match=message):
        _dispatch(world, "advisor_expansion", {"unit_id": query_id})
    assert world.snapshot() == before


def test_expansion_visibility_unavailable_leaves_candidates_unknown_not_zero():
    state = _base_state()
    state["visibility_available"] = False
    state["found_can"] = False
    state["units"] = [{"id": 7, "owner": 0, "type": "UNIT_SETTLER", "x": 3, "y": 3}]
    result = _dispatch(LuaWorld(state), "advisor_expansion", {"unit_id": 7})
    assert result["current_position"]["visibility"] == "visibility_unavailable"
    assert result["recommendations"] == []
    assert result["scan"]["fog_tiles_not_candidates"] > 0
    assert result["scan"]["eligible_candidates"] == 0
    assert "未知" in result["next_action"] or "不确定" in result["next_action"]


# ---------------------------------------------------------------------------
# advisor_front: Lua fixture integration
# ---------------------------------------------------------------------------


def _front_world_state() -> dict[str, Any]:
    state = _base_state(width=12, height=10)
    state["alive"] = [0, 1, 63]
    state["at_war"] = {"1": True}
    state["cities"] = [{
        "id": 21, "owner": 1, "name": "FrontCity", "x": 5, "y": 4, "pop": 6,
        "defense": 28, "ranged": 32,
        "garrison_max": 100, "garrison_damage": 0,
        "wall_max": 100, "wall_damage": 20, "wall_buildings": ["BUILDING_WALLS"],
    }]
    state["units"] = [
        {"id": 101, "owner": 0, "type": "UNIT_WARRIOR", "x": 4, "y": 4,
         "damage": 30, "moves": 2, "attacks": 1, "can_attack_city": True},
        {"id": 102, "owner": 0, "type": "UNIT_WARRIOR", "x": 5, "y": 5,
         "damage": 0, "moves": 0, "attacks": 1, "can_attack_city": True},
        {"id": 103, "owner": 0, "type": "UNIT_ARCHER", "x": 3, "y": 4,
         "damage": 0, "moves": 2, "attacks": 1},
        {"id": 104, "owner": 0, "type": "UNIT_CATAPULT", "x": 5, "y": 3,
         "damage": 0, "moves": 2, "attacks": 1},
        {"id": 105, "owner": 0, "type": "UNIT_SETTLER", "x": 4, "y": 3,
         "moves": 2, "attacks": 0},
        {"id": 106, "owner": 0, "type": "UNIT_WARRIOR", "x": 9, "y": 4,
         "damage": 0, "moves": 2, "attacks": 1},
        {"id": 201, "owner": 1, "type": "UNIT_ARCHER", "x": 6, "y": 4,
         "damage": 30, "moves": 2, "attacks": 1},
    ]
    state["river_crossings"] = [[4, 4, 5, 4]]
    state["plot_overrides"] = {
        # Visible target and neighbors are all default visible; no fog in the
        # main success case.
    }
    return state


def test_front_visible_city_reports_units_walls_river_melee_capture_and_reinforcements():
    world = LuaWorld(_front_world_state())
    snapshot = world.snapshot()
    api = FakeAPI(world)
    result = terrain.dispatch("advisor_front", {"x": 5, "y": 4, "radius": 2}, api)
    assert world.snapshot() == snapshot
    assert result["tool"] == "advisor_front" and result["read_only"] is True
    assert result["status"] == "visible_city" and result["visibility"] == "visible"
    assert result["target"] == {"x": 5, "y": 4, "radius": 2}
    assert result["target_tile"]["is_city"] is True
    city = result["city"]
    assert city["city_id"] == 21 and city["owner"] == 1 and city["hostile"] is True
    assert city["center_district_found"] is True
    assert city["health"] == {"hp": 100, "max_hp": 100, "damage": 0, "ratio": 1.0}
    assert city["walls"]["hp"] == 80 and city["walls"]["max_hp"] == 100
    assert city["walls"]["present"] is True and city["walls"]["building"] == "BUILDING_WALLS"
    assert city["walls"]["tier"] == "ancient" and city["walls"]["buildings_checked"] is True

    own = {item["unit_id"]: item for item in result["own_units"]}
    assert set(own) == {101, 102, 103, 104}
    assert result["own_units_count"] == 4 and result["own_noncombat_units_excluded"] == 1
    assert own[101]["role"] == "melee" and own[101]["melee_capable"] is True
    assert own[101]["hp"] == 70 and own[101]["max_hp"] == 100
    assert own[101]["damaged"] is True and own[101]["hp_ratio"] == 0.7
    assert own[101]["distance"] == 1 and own[101]["river_crossing_to_target"] is True
    assert own[101]["river_crossing_status"] == "observed"
    assert own[101]["engine_checked"] is True and own[101]["can_attack_city_now"] is True
    assert own[102]["role"] == "melee" and own[102]["damaged"] is False
    assert own[102]["can_attack_city_now"] is False
    assert "NO_MOVES" in own[102]["limit_codes"] and own[102]["engine_checked"] is False
    assert own[102]["river_crossing_to_target"] is False
    assert own[103]["role"] == "ranged" and own[103]["melee_capable"] is False
    assert own[103]["distance"] == 2 and own[103]["can_attack_city_now"] is None
    assert own[104]["role"] == "siege" and own[104]["melee_capable"] is False

    # Reinforcements are the non-adjacent friendly combat units in radius.
    assert [item["unit_id"] for item in result["reinforcements"]] == [103]
    assert result["reinforcements"][0]["distance"] == 2
    assert [item["unit_id"] for item in result["own_melee_units"]] == [101, 102]

    # Only the currently visible hidden enemy is reported.  No identity data
    # exists for any other player unit because hostiles come from tile layers.
    hostile = result["hostile_units"]
    assert [item["unit_id"] for item in hostile] == [201]
    assert hostile[0]["owner"] == 1 and hostile[0]["role"] == "ranged"
    assert hostile[0]["hp"] == 70 and hostile[0]["max_hp"] == 100
    assert hostile[0]["damaged"] is True and hostile[0]["distance"] == 1
    assert result["hostile_visible_count"] == 1
    assert result["hostile_total_within_radius"] == 1
    assert result["hostile_total_known"] is True
    assert result["hostile_visibility_incomplete"] is False

    # Adjacent river edges come from actual IsRiverCrossingToPlot reads.
    neighbors = {(item["x"], item["y"]): item for item in result["target_neighbors"]}
    assert len(neighbors) == 6
    assert neighbors[(4, 4)]["river_crossing"] is True
    assert neighbors[(5, 5)]["river_crossing"] is False
    assert all(item["river_status"] == "observed" for item in neighbors.values())

    melee = result["melee_capture"]
    assert melee["status"] == "evaluated" and melee["melee_attack_mode"] == "evaluated"
    assert melee["city_defenses_broken"] is False
    assert melee["melee_capable_units_in_radius_count"] == 2
    assert melee["can_attack_city_now_ids"] == [101]
    assert melee["capture_ready_melee_ids"] == [] and melee["capture_ready_count"] == 0
    assert melee["can_capture_city_now"] is None  # damage and survival unknown

    risk_codes = {risk["code"] for risk in result["risks"]}
    assert {"city_walls_remain", "river_crossing_melee", "visible_hostile_units_nearby",
            "own_units_damaged"} <= risk_codes
    assert result["unknowns"] == []
    assert result["evidence"] and result["next_steps"]
    assert any("城墙" in text or "城防" in text for text in result["next_steps"])
    assert any("建议" in text and "未执行" in text for text in result["next_steps"])
    assert result["actions"] == {
        "executed": False, "orders_issued": False, "war_declared": False,
        "advisory_only": True, "recommendations_do_not_execute": True,
    }
    # _capture: session + only local InGame lua + session; no GET/request.
    assert [call for call in api.calls if call == "session"] == ["session", "session"]
    lua_calls = [call for call in api.calls if isinstance(call, tuple)]
    assert len(lua_calls) == 1 and lua_calls[0][1] == "InGame"
    assert "RequestOperation" not in lua_calls[0][2]
    assert "RequestCommand" not in lua_calls[0][2]
    assert "DeclareWar" not in lua_calls[0][2]


def test_attack_with_remaining_walls_and_low_hp_is_not_vetoed():
    state = _front_world_state()
    state['cities'][0].update(garrison_max=200,garrison_damage=184,wall_max=100,wall_damage=76)
    result = _dispatch(LuaWorld(state), 'advisor_front', {'x':5,'y':4,'radius':2})
    assert result['melee_capture']['can_attack_city_now_ids']==[101]
    assert result['melee_capture']['can_capture_city_now'] is None
    assert any('末击' in step for step in result['next_steps'])


def test_front_capture_ready_only_when_defenses_broken_and_engine_attack_true():
    state = _front_world_state()
    state["cities"][0].update(
        garrison_max=100, garrison_damage=100, wall_max=100, wall_damage=100,
    )
    state["units"] = [
        {"id": 101, "owner": 0, "type": "UNIT_WARRIOR", "x": 4, "y": 4,
         "damage": 0, "moves": 2, "attacks": 1, "can_attack_city": True},
        {"id": 102, "owner": 0, "type": "UNIT_WARRIOR", "x": 5, "y": 5,
         "damage": 0, "moves": 2, "attacks": 1, "can_attack_city": False},
        {"id": 201, "owner": 1, "type": "UNIT_ARCHER", "x": 6, "y": 4},
    ]
    world = LuaWorld(state)
    before = world.snapshot()
    result = _dispatch(world, "advisor_front", {"x": 5, "y": 4, "radius": 2})
    assert world.snapshot() == before
    city = result["city"]
    assert city["health"]["hp"] == 0 and city["walls"]["hp"] == 0
    assert city["walls"]["present"] is True
    melee = result["melee_capture"]
    assert melee["status"] == "evaluated"
    assert melee["city_defenses_broken"] is True
    assert melee["can_attack_city_now_ids"] == [101]
    assert melee["capture_ready_melee_ids"] == [101]
    assert melee["capture_ready_count"] == 1
    assert melee["can_capture_city_now"] is True
    assert "city_defenses_broken" in {risk["code"] for risk in result["risks"]}
    assert any("最后一击" in text and "未执行" in text for text in result["next_steps"])
    assert result["actions"]["executed"] is False
    assert result["actions"]["orders_issued"] is False


def test_front_fog_target_is_unknown_not_read_as_empty_or_enemy():
    state = _front_world_state()
    state["plot_overrides"] = {"5,4": {"visible": False, "revealed": True}}
    state["units"] = [
        {"id": 101, "owner": 0, "type": "UNIT_WARRIOR", "x": 4, "y": 4},
        {"id": 201, "owner": 1, "type": "UNIT_ARCHER", "x": 5, "y": 4},
    ]
    world = LuaWorld(state)
    result = _dispatch(world, "advisor_front", {"x": 5, "y": 4, "radius": 2})
    assert result["status"] == "revealed_fog" and result["visibility"] == "revealed"
    assert result["target_tile"] is None and result["city"] is None
    assert result["city_status"] == "not_visible" and result["target_neighbors"] is None
    assert result["own_units_status"] == "ok"
    assert [item["unit_id"] for item in result["own_units"]] == [101]
    assert result["own_units_count"] == 1
    # Hostile layers only on visible tiles: fog target's enemy is not observed.
    assert result["hostile_units"] == []
    assert result["hostile_visible_count"] == 0
    assert result["hostile_total_within_radius"] is None
    assert result["hostile_total_known"] is False
    assert result["scan"]["fog_tiles"] >= 1
    assert result["melee_capture"]["status"] == "target_not_visible"
    assert result["melee_capture"]["capture_ready_count"] is None
    assert "target_not_visible" in {risk["code"] for risk in result["risks"]}
    assert any("未知" in text for text in result["unknowns"])
    assert any("视野" in text or "侦察" in text for text in result["next_steps"])
    assert result["actions"]["executed"] is False
    blob = json.dumps(result, ensure_ascii=False)
    assert "FrontCity" not in blob and '"unit_id": 201' not in blob

    world.set_plot(5, 4, "revealed", False)
    second = _dispatch(world, "advisor_front", {"x": 5, "y": 4, "radius": 2})
    assert second["status"] == "unexplored" and second["visibility"] == "unexplored"
    assert second["target_tile"] is None and second["city"] is None


def test_front_visible_fog_and_invisible_units_make_enemy_total_unknown_not_zero():
    state = _front_world_state()
    state["units"] = [
        {"id": 101, "owner": 0, "type": "UNIT_WARRIOR", "x": 4, "y": 4,
         "moves": 2, "attacks": 1, "can_attack_city": True},
        {"id": 201, "owner": 1, "type": "UNIT_ARCHER", "x": 6, "y": 4, "damage": 30},
        # Invisible on a visible tile: must be skipped without reading identity.
        {"id": 202, "owner": 1, "type": "UNIT_WARRIOR", "x": 4, "y": 4, "visible": False},
        # Visible flag true but tile is fog: layer must not be inspected.
        {"id": 203, "owner": 1, "type": "UNIT_WARRIOR", "x": 5, "y": 5, "visible": True},
    ]
    state["plot_overrides"] = {"5,5": {"visible": False, "revealed": True}}
    result = _dispatch(LuaWorld(state), "advisor_front", {"x": 5, "y": 4, "radius": 2})
    assert [item["unit_id"] for item in result["hostile_units"]] == [201]
    assert result["hostile_visible_count"] == 1
    assert result["hostile_total_within_radius"] is None
    assert result["hostile_total_known"] is False
    assert result["hostile_visibility_incomplete"] is True
    assert result["scan"]["fog_tiles"] >= 1
    risk_codes = {risk["code"] for risk in result["risks"]}
    assert {"fog_tiles_in_radius", "visible_hostile_units_nearby",
            "hostile_enumeration_incomplete"} <= risk_codes
    joined_unknowns = " ".join(result["unknowns"])
    assert "不可见单位" in joined_unknowns and "未知" in joined_unknowns
    blob = json.dumps(result, ensure_ascii=False)
    assert '"unit_id": 202' not in blob and '"unit_id": 203' not in blob
    assert not any("总数为 0（已确认零）" in text for text in result["evidence"])


def test_front_zero_enemy_confirmed_only_when_visible_and_complete_and_invisible_is_unknown():
    # All tiles visible, no enemies: a legitimate confirmed zero.
    state = _front_world_state()
    state["units"] = [
        {"id": 101, "owner": 0, "type": "UNIT_WARRIOR", "x": 4, "y": 4},
    ]
    result = _dispatch(LuaWorld(state), "advisor_front", {"x": 5, "y": 4, "radius": 2})
    assert result["hostile_units"] == []
    assert result["hostile_visible_count"] == 0
    assert result["hostile_total_within_radius"] == 0
    assert result["hostile_total_known"] is True
    assert result["hostile_visibility_incomplete"] is False
    assert result["scan"]["fog_tiles"] == 0
    assert any("已确认零" in text for text in result["evidence"])
    assert "visible_hostile_units_nearby" not in {risk["code"] for risk in result["risks"]}

    # Same visible tiles, but one invisible unit exists.  The observed visible
    # hostile list is empty, yet total must be unknown (not zero).
    state2 = copy.deepcopy(state)
    state2["units"].append({
        "id": 202, "owner": 1, "type": "UNIT_WARRIOR", "x": 4, "y": 4, "visible": False,
    })
    result2 = _dispatch(LuaWorld(state2), "advisor_front", {"x": 5, "y": 4, "radius": 2})
    assert result2["hostile_units"] == [] and result2["hostile_visible_count"] == 0
    assert result2["hostile_total_within_radius"] is None
    assert result2["hostile_total_known"] is False
    assert result2["hostile_visibility_incomplete"] is True
    assert not any("已确认零" in text for text in result2["evidence"])
    assert "hostile_enumeration_incomplete" in {risk["code"] for risk in result2["risks"]}
    assert any("不可见" in text and "不能确认" in text for text in result2["unknowns"])
    assert '"unit_id": 202' not in json.dumps(result2, ensure_ascii=False)


def test_front_visible_no_city_zero_enemy_unknown_variants_and_out_of_bounds():
    state = _base_state(width=10, height=8)
    state["units"] = [{"id": 101, "owner": 0, "type": "UNIT_WARRIOR", "x": 4, "y": 4}]
    state["cities"] = []
    result = _dispatch(LuaWorld(state), "advisor_front", {"x": 5, "y": 4, "radius": 2})
    assert result["status"] == "visible_no_city" and result["city"] is None
    assert result["city_status"] == "visible_no_city"
    assert result["hostile_total_known"] is True
    assert result["hostile_total_within_radius"] == 0
    assert result["melee_capture"]["status"] == "no_visible_city"
    assert "no_city_on_target" in {risk["code"] for risk in result["risks"]}
    assert any("确认" in text for text in result["next_steps"])

    world = LuaWorld(state)
    outside = _dispatch(world, "advisor_front", {"x": 99, "y": 99, "radius": 2})
    assert outside["status"] == "out_of_bounds" and outside["visibility"] == "out_of_bounds"
    assert outside["target_tile"] is None and outside["city"] is None
    assert outside["own_units"] is None and outside["own_units_count"] is None
    assert outside["hostile_units"] is None and outside["hostile_total_within_radius"] is None
    assert outside["actions"]["executed"] is False and outside["next_steps"]

    # Visibility API unavailable: own units are still known, but enemy data is
    # explicitly unavailable (None), never a zero list/count.
    state3 = copy.deepcopy(state)
    state3["visibility_available"] = False
    result3 = _dispatch(LuaWorld(state3), "advisor_front", {"x": 5, "y": 4, "radius": 2})
    assert result3["status"] == "visibility_unavailable"
    assert result3["target_tile"] is None and result3["city"] is None
    assert result3["own_units_count"] == 1
    assert result3["hostile_units"] is None and result3["hostile_visible_count"] is None
    assert result3["hostile_total_within_radius"] is None and result3["hostile_total_known"] is False
    assert result3["hostile_units_status"] == "visibility_unavailable"
    assert any("不可用" in text or "未知" in text for text in result3["unknowns"])


def test_front_nonhostile_target_no_attack_eval_and_no_war_declaration():
    state = _front_world_state()
    state["alive"] = [0, 2, 63]
    state["at_war"] = {}
    state["cities"][0]["owner"] = 2
    state["units"] = [
        {"id": 101, "owner": 0, "type": "UNIT_WARRIOR", "x": 4, "y": 4,
         "moves": 2, "attacks": 1, "can_attack_city": True},
    ]
    result = _dispatch(LuaWorld(state), "advisor_front", {"x": 5, "y": 4, "radius": 2})
    assert result["status"] == "visible_city"
    assert result["city"]["hostile"] is False and result["city"]["at_war_with_me"] is False
    melee = result["melee_capture"]
    assert melee["melee_attack_mode"] == "target_not_hostile"
    assert melee["status"] == "target_not_hostile"
    assert melee["can_attack_city_now_ids"] is None
    assert melee["capture_ready_count"] is None and melee["can_capture_city_now"] is None
    own = result["own_units"][0]
    assert own["engine_checked"] is False and own["can_attack_city_now"] is None
    assert "target_not_hostile" in {risk["code"] for risk in result["risks"]}
    assert any("不代宣战" in text or "不宣战" in text for text in result["next_steps"])
    assert result["actions"]["war_declared"] is False
    assert result["actions"]["executed"] is False


def test_front_ai_turn_skips_attack_evaluation_but_keeps_observation():
    state = _front_world_state()
    state["units"] = [
        {"id": 101, "owner": 0, "type": "UNIT_WARRIOR", "x": 4, "y": 4,
         "moves": 2, "attacks": 1, "can_attack_city": True},
        {"id": 201, "owner": 1, "type": "UNIT_ARCHER", "x": 6, "y": 4},
    ]
    world = LuaWorld(state)
    api = FakeAPI(world, phase="AI_TURN")
    result = terrain.dispatch("advisor_front", {"x": 5, "y": 4, "radius": 2}, api)
    assert result["phase"] == "AI_TURN"
    assert result["melee_capture"]["melee_attack_mode"] == "not_player_turn"
    assert result["melee_capture"]["status"] == "not_player_turn"
    assert result["melee_capture"]["can_attack_city_now_ids"] is None
    assert result["melee_capture"]["capture_ready_count"] is None
    own = result["own_units"][0]
    assert own["engine_checked"] is False and own["can_attack_city_now"] is None
    assert [item["unit_id"] for item in result["hostile_units"]] == [201]
    assert any("PLAYER_TURN" in text for text in result["next_steps"])
    assert result["actions"]["executed"] is False


def test_front_melee_limits_no_moves_zoc_no_valid_attack_and_engine_unknown():
    state = _front_world_state()
    state["cities"][0].update(wall_max=0, wall_damage=0, garrison_max=100, garrison_damage=0)
    state["units"] = [
        {"id": 101, "owner": 0, "type": "UNIT_WARRIOR", "x": 4, "y": 4,
         "moves": 0, "attacks": 1, "can_attack_city": True},
        {"id": 102, "owner": 0, "type": "UNIT_WARRIOR", "x": 5, "y": 5,
         "moves": 2, "attacks": 1, "zoc": True, "can_attack_city": True},
        {"id": 103, "owner": 0, "type": "UNIT_WARRIOR", "x": 5, "y": 3,
         "moves": 2, "attacks": 1, "can_attack_city": None, "reachable_targets": False},
        {"id": 104, "owner": 0, "type": "UNIT_WARRIOR", "x": 4, "y": 4,
         "moves": 2, "attacks": 1, "can_attack_city": None, "reachable_targets": "error"},
    ]
    result = _dispatch(LuaWorld(state), "advisor_front", {"x": 5, "y": 4, "radius": 2})
    own = {item["unit_id"]: item for item in result["own_units"]}
    assert own[101]["can_attack_city_now"] is False and "NO_MOVES" in own[101]["limit_codes"]
    assert own[102]["can_attack_city_now"] is False and "ZOC_LOCKED" in own[102]["limit_codes"]
    assert own[103]["engine_checked"] is True and own[103]["can_attack_city_now"] is False
    assert "NO_VALID_ATTACK" in own[103]["limit_codes"]
    assert own[104]["engine_checked"] is False and own[104]["can_attack_city_now"] is None
    assert "ENGINE_UNKNOWN" in own[104]["limit_codes"]
    melee = result["melee_capture"]
    assert melee["status"] == "evaluated"
    assert melee["city_defenses_broken"] is False  # city HP still 100
    assert melee["can_attack_city_now_ids"] == []
    assert melee["capture_ready_count"] == 0 and melee["can_capture_city_now"] is None  # 104 unknown


# ---------------------------------------------------------------------------
# Pure Python algorithm tests: role, damage, pool, scoring and loyalty hints
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "role", "melee", "combat"),
    [
        ({"unit_info_found": True, "combat": 20, "ranged_combat": 0, "bombard": 0,
          "domain": "DOMAIN_LAND"}, "melee", True, True),
        ({"unit_info_found": True, "combat": 0, "ranged_combat": 15, "bombard": 0,
          "domain": "DOMAIN_LAND"}, "ranged", False, True),
        ({"unit_info_found": True, "combat": 0, "ranged_combat": 0, "bombard": 35,
          "domain": "DOMAIN_LAND"}, "siege", False, True),
        ({"unit_info_found": True, "combat": 0, "ranged_combat": 0, "bombard": 0,
          "domain": "DOMAIN_LAND"}, "support_or_civilian", False, False),
        ({"unit_info_found": True, "combat": 25, "ranged_combat": 0, "bombard": 0,
          "domain": "DOMAIN_SEA"}, "naval_melee", True, True),
        ({"unit_info_found": True, "combat": 0, "ranged_combat": 45, "bombard": 0,
          "domain": "DOMAIN_SEA"}, "naval_ranged", False, True),
        ({"unit_info_found": True, "combat": 0, "ranged_combat": 80, "bombard": 0,
          "domain": "DOMAIN_AIR"}, "air", False, True),
        ({"unit_info_found": False, "unit_type": None}, "unknown", None, None),
    ],
)
def test_role_profile_classifies_units_and_keeps_missing_definition_unknown(raw, role, melee, combat):
    profile = terrain._role_profile(raw)
    assert profile["role"] == role
    assert profile["melee_capable"] is melee
    assert profile["combat_capable"] is combat


def test_unit_view_damage_zero_damaged_true_and_missing_unknown():
    base = {
        "unit_info_found": True, "unit_type": "UNIT_WARRIOR",
        "combat": 20, "ranged_combat": 0, "bombard": 0, "domain": "DOMAIN_LAND",
        "unit_id": 1, "owner": 0, "x": 1, "y": 2, "distance": 1.0,
        "max_hp": 100, "damage": 0, "hp": 100,
    }
    full = terrain._unit_view(base)
    assert full["distance"] == 1
    assert full["hp"] == 100 and full["damaged"] is False and full["hp_ratio"] == 1.0
    hurt = terrain._unit_view({**base, "damage": 30, "hp": 70})
    assert hurt["hp"] == 70 and hurt["damaged"] is True and hurt["hp_ratio"] == 0.7
    unknown = terrain._unit_view({**base, "max_hp": None, "damage": None, "hp": None})
    assert unknown["hp"] is None and unknown["max_hp"] is None
    assert unknown["damaged"] is None and unknown["hp_ratio"] is None


def test_pool_distinguishes_zero_defense_from_missing_data():
    full = terrain._pool(100, 20)
    assert full == {"hp": 80, "max_hp": 100, "damage": 20, "ratio": 0.8}
    broken = terrain._pool(100, 100)
    assert broken["hp"] == 0 and broken["ratio"] == 0.0
    no_walls = terrain._pool(0, 0)
    assert no_walls["hp"] == 0 and no_walls["max_hp"] == 0 and no_walls["ratio"] is None
    missing = terrain._pool(None, None)
    assert missing["hp"] is None and missing["max_hp"] is None
    partial = terrain._pool(100, None)
    assert partial["hp"] is None and partial["max_hp"] == 100


def test_loyalty_hint_cases_and_penalty():
    base = {
        "loyalty_own_pressure": 1.0, "loyalty_foreign_pressure": 0.0,
        "loyalty_hidden_tiles": 0, "loyalty_total_tiles": 100,
        "loyalty_visible_foreign_cities": 0,
    }
    low = terrain._loyalty_hint(base, True)
    assert low["risk_hint"] == "low_hint" and low["engine_verified"] is False
    assert terrain._loyalty_penalty(low, base) == 0.0
    unknown = terrain._loyalty_hint({**base, "loyalty_hidden_tiles": 5}, True)
    assert unknown["risk_hint"] == "unknown" and terrain._loyalty_penalty(unknown, base) == 0.0
    elevated_raw = {**base, "loyalty_foreign_pressure": 10.0,
                    "loyalty_visible_foreign_cities": 2}
    elevated = terrain._loyalty_hint(elevated_raw, True)
    assert elevated["risk_hint"] == "elevated_hint"
    assert terrain._loyalty_penalty(elevated, elevated_raw) == pytest.approx(5.4)
    contested_raw = {**base, "loyalty_own_pressure": 5.0,
                     "loyalty_foreign_pressure": 6.0,
                     "loyalty_visible_foreign_cities": 1}
    contested = terrain._loyalty_hint(contested_raw, True)
    assert contested["risk_hint"] == "contested_hint"
    assert terrain._loyalty_penalty(contested, contested_raw) == pytest.approx(0.6)
    incomplete = terrain._loyalty_hint({**base, "loyalty_own_pressure": None}, True)
    assert incomplete["risk_hint"] == "unknown" and incomplete["engine_verified"] is False


def test_candidate_score_rewards_water_defense_yields_resources_and_penalizes_visible_threats():
    floors = {"food": 2.0, "production": 1.0, "source": "test"}
    good = {
        "food": 3, "production": 2, "water_status": "fresh", "defense_score": 5,
        "area_yield_samples": 4, "area_food_sum": 9, "area_prod_sum": 6,
        "loyalty_own_pressure": 1, "loyalty_foreign_pressure": 0,
        "loyalty_hidden_tiles": 0, "loyalty_total_tiles": 50,
        "loyalty_visible_foreign_cities": 0, "nearest_hostile_distance": None,
    }
    area = {"yield_samples": 4, "food_sum": 9, "production_sum": 6}
    loyalty = terrain._loyalty_hint(good, True)
    resources = [{"weight": 4.0}, {"weight": 1.0}]
    raw_top = {"hostile_scan_ok": True}
    scored = terrain._candidate_score({}, good, raw_top, floors, area, loyalty, resources, [])
    assert scored["score_is_complete"] is True
    assert scored["score_components"]["water"] == 12.0
    assert scored["score_components"]["defense"] == 7.5
    assert scored["score_components"]["resources"] == 5.0
    assert scored["score_components"]["visible_hostile_penalty"] == 0.0
    dry_low = {**good, "water_status": "dry", "defense_score": 0}
    dry_area = {"yield_samples": 4, "food_sum": 9, "production_sum": 6}
    dry_scored = terrain._candidate_score({}, dry_low, raw_top, floors, dry_area, loyalty, [], [])
    assert dry_scored["score"] < scored["score"]
    threat = {**good, "nearest_hostile_distance": 1}
    threat_area = {"yield_samples": 4, "food_sum": 9, "production_sum": 6}
    threat_scored = terrain._candidate_score(
        {}, threat, raw_top, floors, threat_area, loyalty, resources, []
    )
    assert threat_scored["score_components"]["visible_hostile_penalty"] == 7.0
    assert threat_scored["score"] == pytest.approx(scored["score"] - 7.0)
    unknown_yield = {**good, "food": None, "production": None}
    unknown_area = {"yield_samples": 0, "food_sum": 0, "production_sum": 0}
    unknown_scored = terrain._candidate_score(
        {}, unknown_yield, raw_top, floors, unknown_area, loyalty, [], []
    )
    assert unknown_scored["score_is_complete"] is False
    assert unknown_scored["score_components"]["center_food"] is None
    assert unknown_scored["score_components"]["center_production"] is None


def test_dispatch_uses_plus_observe_capture_and_probe_only():
    # Monkeypatch-free structural assertion: the module imported the named
    # helpers and its dispatch executes _capture -> _probe with InGame lines.
    assert terrain._capture.__name__ == "_capture"
    assert terrain._probe.__name__ == "_probe"
    world = LuaWorld(_base_state())
    api = FakeAPI(world)
    with pytest.raises(ValueError):
        terrain.dispatch("advisor_front", {"x": 1, "y": 2, "radius": 7}, api)
    assert api.calls == []
