"""Offline tests for ``advisor.production`` (MCP tool ``advisor_city``).

Only a local Lua 5.3 fixture (lupa.lua53, memory) is used: no real game, MCP
server, resident API, HTTP, config, ledger or desktop input is touched.
The fake api exposes only ``session`` and ``lua``; fixture globals refuse reads
of other players so the "local city / visible plots only" contract is exercised
by the real ``_BASE + _QUERY`` Lua text.
"""
import json
from unittest.mock import Mock

import pytest
from lupa.lua53 import LuaRuntime

from civ_mcp.advisor import production

GAME = {
    "phase": "PLAYER_TURN", "player": 0, "turn": 55, "boot": "fixture-boot",
    "run": None, "gameSeed": None, "mapSeed": None,
    "leader": "LEADER_TEST", "ruleset": "RULESET_EXPANSION2",
}


_FIXTURE = r'''
-- Offline Lua 5.3 fixture for advisor_city. Memory only.
state = {
  turn = 55,
  calls = { units_at = {}, targets = {} },
  fog = {}, produce = {}, placed = {}, unit_ok = {}, building_ok = {},
  district_repair_ok = {}, targets = {}, turns = {}, units_at = {},
  at_war = { [2] = true },
  trader_cap = 2,
  vis_error = false, diplo_error = false, targets_error = false,
  queue_error = false, can_start_error = false, can_produce_error = false,
}
state.city = {
  id = 7, name = 'LOC_CITY_CHANGAN', x = 10, y = 10, pop = 4, capital = true,
  yields = { FOOD = 9, PRODUCTION = 7, GOLD = 4, SCIENCE = 5, CULTURE = 3, FAITH = 2 },
  food = 10, surplus = 4, threshold = 24, turns_growth = 5,
  housing = 7, h_water = 3, h_buildings = 1, h_improvements = 2, h_districts = 1, h_civics = 0,
  amenities = 3, amenities_needed = 2, a_luxuries = 2, a_entertainment = 1, a_religion = 0,
  a_civics = 0, a_districts = 0, a_improvements = 0,
  loyalty = 100, loyalty_max = 100, loyalty_pt = 2, loyalty_turns = -1,
  power_required = 4, power_free = 4, power_temp = 0, fully_powered = true,
  growth_error = false, loyalty_error = false, power_error = false,
  queue_unavailable = false,
}
state.queue = {
  entries = { { UnitType = 'UNIT_SCOUT' }, { BuildingType = 'BUILDING_MONUMENT' } },
  current_hash = 1102, turns_left = 3,
}
state.built_districts = {
  { type = 301, x = 10, y = 10, pillaged = false },
  { type = 306, x = 11, y = 11, pillaged = true },
}
state.built_buildings = { [206] = { pillaged = true } }
state.player_units = { { type = 104 }, { type = 104 }, { type = 101 } }

function set_idle_queue()
  state.queue.entries = {}
  state.queue.current_hash = 0
  state.queue.turns_left = 0
end

local names = {
  LOC_CITY_CHANGAN = '长安',
  LOC_UNIT_WARRIOR = '勇士', LOC_UNIT_SCOUT = '侦察兵', LOC_UNIT_BUILDER = '建造者',
  LOC_UNIT_TRADER = '商人', LOC_UNIT_SETTLER = '开拓者', LOC_UNIT_MISSIONARY = '传教士',
  LOC_UNIT_SPEARMAN = '长矛兵', LOC_UNIT_HOPLITE = '重装步兵',
  LOC_UNIT_ENEMY_WARRIOR = '敌军勇士', LOC_UNIT_ENEMY_WORKER = '敌军工人',
  LOC_BUILDING_MONUMENT = '纪念碑', LOC_BUILDING_GRANARY = '粮仓', LOC_BUILDING_WALLS = '古代城墙',
  LOC_BUILDING_ARENA = '竞技场', LOC_BUILDING_LIBRARY = '图书馆', LOC_BUILDING_WATER_MILL = '水车',
  LOC_BUILDING_PYRAMIDS = '金字塔', LOC_BUILDING_UNIQUE_GRANARY = '皇家粮仓',
  LOC_DISTRICT_CITY_CENTER = '市中心', LOC_DISTRICT_CAMPUS = '学院',
  LOC_DISTRICT_ENTERTAINMENT_COMPLEX = '娱乐中心', LOC_DISTRICT_THEATER = '剧院广场',
  LOC_DISTRICT_ACROPOLIS = '卫城', LOC_DISTRICT_HOLY_SITE = '圣地',
  LOC_DISTRICT_COMMERCIAL_HUB = '商业中心', LOC_DISTRICT_DIPLOMATIC_QUARTER = '外交区',
  LOC_DISTRICT_ENCAMPMENT = '军营', LOC_DISTRICT_INDUSTRIAL_ZONE = '工业区',
  LOC_DISTRICT_AQUEDUCT = '水渠',
  LOC_PROJECT_LAUNCH_EARTH_SATELLITE = '发射地球卫星', LOC_PROJECT_MANHATTAN_PROJECT = '曼哈顿计划',
}
Locale = { Lookup = function(v)
  if type(v) == 'string' then return names[v] or v end
  return tostring(v)
end }

local function api(rows)
  local lookup = {}
  for _, r in ipairs(rows) do
    if r.Hash ~= nil then lookup[r.Hash] = r end
    if r.Index ~= nil then lookup[r.Index] = r end
    local name = r.UnitType or r.BuildingType or r.DistrictType or r.ProjectType or r.YieldType
    if name ~= nil then lookup[name] = r end
  end
  return setmetatable({}, {
    __index = function(_, k) return lookup[k] end,
    __call = function() local i = 0; return function() i = i + 1; return rows[i] end end,
  })
end

local yield_rows = {
  { Index = 0, YieldType = 'YIELD_FOOD' }, { Index = 1, YieldType = 'YIELD_PRODUCTION' },
  { Index = 2, YieldType = 'YIELD_GOLD' }, { Index = 3, YieldType = 'YIELD_SCIENCE' },
  { Index = 4, YieldType = 'YIELD_CULTURE' }, { Index = 5, YieldType = 'YIELD_FAITH' },
}
local unit_rows = {
  { Hash = 1101, Index = 101, UnitType = 'UNIT_WARRIOR', Name = 'LOC_UNIT_WARRIOR', Cost = 40, Turns = 4, FormationClass = 'FORMATION_CLASS_LAND_COMBAT' },
  { Hash = 1102, Index = 102, UnitType = 'UNIT_SCOUT', Name = 'LOC_UNIT_SCOUT', Cost = 30, Turns = 3, FormationClass = 'FORMATION_CLASS_LAND_COMBAT' },
  { Hash = 1103, Index = 103, UnitType = 'UNIT_BUILDER', Name = 'LOC_UNIT_BUILDER', Cost = 50, Turns = 5, FormationClass = 'FORMATION_CLASS_CIVILIAN' },
  { Hash = 1104, Index = 104, UnitType = 'UNIT_TRADER', Name = 'LOC_UNIT_TRADER', Cost = 40, Turns = 4, FormationClass = 'FORMATION_CLASS_CIVILIAN' },
  { Hash = 1105, Index = 105, UnitType = 'UNIT_SETTLER', Name = 'LOC_UNIT_SETTLER', Cost = 80, Turns = 8, FormationClass = 'FORMATION_CLASS_CIVILIAN' },
  { Hash = 1106, Index = 106, UnitType = 'UNIT_MISSIONARY', Name = 'LOC_UNIT_MISSIONARY', Cost = 50, Turns = 5, FormationClass = 'FORMATION_CLASS_CIVILIAN', ReligiousStrength = 75 },
  { Hash = 1107, Index = 107, UnitType = 'UNIT_SPEARMAN', Name = 'LOC_UNIT_SPEARMAN', Cost = 65, Turns = 6, FormationClass = 'FORMATION_CLASS_LAND_COMBAT' },
  { Hash = 1108, Index = 108, UnitType = 'UNIT_HOPLITE', Name = 'LOC_UNIT_HOPLITE', Cost = 65, Turns = 6, FormationClass = 'FORMATION_CLASS_LAND_COMBAT' },
  { Hash = 1151, Index = 151, UnitType = 'UNIT_ENEMY_WARRIOR', Name = 'LOC_UNIT_ENEMY_WARRIOR', Cost = 40, Turns = 4, FormationClass = 'FORMATION_CLASS_LAND_COMBAT' },
  { Hash = 1152, Index = 152, UnitType = 'UNIT_ENEMY_WORKER', Name = 'LOC_UNIT_ENEMY_WORKER', Cost = 40, Turns = 4, FormationClass = 'FORMATION_CLASS_CIVILIAN' },
}
local building_rows = {
  { Hash = 2101, Index = 201, BuildingType = 'BUILDING_MONUMENT', Name = 'LOC_BUILDING_MONUMENT', Cost = 60, Turns = 5, IsWonder = false },
  { Hash = 2102, Index = 202, BuildingType = 'BUILDING_GRANARY', Name = 'LOC_BUILDING_GRANARY', Cost = 65, Turns = 4, IsWonder = false },
  { Hash = 2103, Index = 203, BuildingType = 'BUILDING_WALLS', Name = 'LOC_BUILDING_WALLS', Cost = 80, Turns = 5, IsWonder = false },
  { Hash = 2104, Index = 204, BuildingType = 'BUILDING_ARENA', Name = 'LOC_BUILDING_ARENA', Cost = 75, Turns = 5, IsWonder = false, PrereqDistrict = 'DISTRICT_ENTERTAINMENT_COMPLEX' },
  { Hash = 2105, Index = 205, BuildingType = 'BUILDING_LIBRARY', Name = 'LOC_BUILDING_LIBRARY', Cost = 90, Turns = 6, IsWonder = false, PrereqDistrict = 'DISTRICT_CAMPUS' },
  { Hash = 2106, Index = 206, BuildingType = 'BUILDING_WATER_MILL', Name = 'LOC_BUILDING_WATER_MILL', Cost = 80, Turns = 5, IsWonder = false },
  { Hash = 2107, Index = 207, BuildingType = 'BUILDING_PYRAMIDS', Name = 'LOC_BUILDING_PYRAMIDS', Cost = 220, Turns = 12, IsWonder = true },
  { Hash = 2108, Index = 208, BuildingType = 'BUILDING_UNIQUE_GRANARY', Name = 'LOC_BUILDING_UNIQUE_GRANARY', Cost = 65, Turns = 4, IsWonder = false },
}
local district_rows = {
  { Hash = 3101, Index = 301, DistrictType = 'DISTRICT_CITY_CENTER', Name = 'LOC_DISTRICT_CITY_CENTER', Cost = 0, Turns = 0, RequiresPlacement = false },
  { Hash = 3102, Index = 302, DistrictType = 'DISTRICT_CAMPUS', Name = 'LOC_DISTRICT_CAMPUS', Cost = 54, Turns = 7, RequiresPlacement = true },
  { Hash = 3103, Index = 303, DistrictType = 'DISTRICT_ENTERTAINMENT_COMPLEX', Name = 'LOC_DISTRICT_ENTERTAINMENT_COMPLEX', Cost = 54, Turns = 8, RequiresPlacement = true },
  { Hash = 3104, Index = 304, DistrictType = 'DISTRICT_THEATER', Name = 'LOC_DISTRICT_THEATER', Cost = 54, Turns = 7, RequiresPlacement = true },
  { Hash = 3105, Index = 305, DistrictType = 'DISTRICT_ACROPOLIS', Name = 'LOC_DISTRICT_ACROPOLIS', Cost = 54, Turns = 7, RequiresPlacement = true },
  { Hash = 3106, Index = 306, DistrictType = 'DISTRICT_HOLY_SITE', Name = 'LOC_DISTRICT_HOLY_SITE', Cost = 54, Turns = 7, RequiresPlacement = true },
  { Hash = 3107, Index = 307, DistrictType = 'DISTRICT_COMMERCIAL_HUB', Name = 'LOC_DISTRICT_COMMERCIAL_HUB', Cost = 54, Turns = 7, RequiresPlacement = true },
  { Hash = 3108, Index = 308, DistrictType = 'DISTRICT_DIPLOMATIC_QUARTER', Name = 'LOC_DISTRICT_DIPLOMATIC_QUARTER', Cost = 54, Turns = 9, RequiresPlacement = true },
  { Hash = 3109, Index = 309, DistrictType = 'DISTRICT_ENCAMPMENT', Name = 'LOC_DISTRICT_ENCAMPMENT', Cost = 54, Turns = 8, RequiresPlacement = true },
  { Hash = 3110, Index = 310, DistrictType = 'DISTRICT_INDUSTRIAL_ZONE', Name = 'LOC_DISTRICT_INDUSTRIAL_ZONE', Cost = 54, Turns = 9, RequiresPlacement = true },
  { Hash = 3111, Index = 311, DistrictType = 'DISTRICT_AQUEDUCT', Name = 'LOC_DISTRICT_AQUEDUCT', Cost = 36, Turns = 6, RequiresPlacement = true },
}
local project_rows = {
  { Hash = 4101, Index = 401, ProjectType = 'PROJECT_LAUNCH_EARTH_SATELLITE', Name = 'LOC_PROJECT_LAUNCH_EARTH_SATELLITE', Cost = 1000, Turns = 20 },
  { Hash = 4102, Index = 402, ProjectType = 'PROJECT_MANHATTAN_PROJECT', Name = 'LOC_PROJECT_MANHATTAN_PROJECT', Cost = 800, Turns = 15 },
}
GameInfo = {
  Yields = api(yield_rows), Units = api(unit_rows), Buildings = api(building_rows),
  Districts = api(district_rows), Projects = api(project_rows),
  -- 真实表字段：CivUnique*Type（官方 schema / 本项目 advisor.districts 同源）
  UnitReplaces = api({ { CivUniqueUnitType = 'UNIT_HOPLITE', ReplacesUnitType = 'UNIT_SPEARMAN' } }),
  BuildingReplaces = api({ { CivUniqueBuildingType = 'BUILDING_UNIQUE_GRANARY', ReplacesBuildingType = 'BUILDING_GRANARY' } }),
  DistrictReplaces = api({ { CivUniqueDistrictType = 'DISTRICT_ACROPOLIS', ReplacesDistrictType = 'DISTRICT_THEATER' } }),
}

state.rows_by_hash = {}
for _, list in ipairs({ unit_rows, building_rows, district_rows, project_rows }) do
  for _, r in ipairs(list) do state.rows_by_hash[r.Hash] = r end
end
for _, h in ipairs({ 1101, 1102, 1103, 1104, 1105, 1106, 1108, 2101, 2102, 2103, 2104, 2107, 3102, 3105, 3107, 3108, 3109, 3110, 3111 }) do
  state.produce[h] = true
end
for _, h in ipairs({ 1101, 1102, 1103, 1104, 1105, 1106, 1108 }) do state.unit_ok[h] = true end
for _, h in ipairs({ 2101, 2102, 2103, 2104, 2105, 2106, 2107, 2108 }) do state.building_ok[h] = true end
state.district_repair_ok[3106] = true
for _, r in pairs(state.rows_by_hash) do
  if r.Turns ~= nil then state.turns[r.Hash] = r.Turns end
end
state.rows_by_index = {}
for _, r in pairs(state.rows_by_hash) do
  if r.Index ~= nil then state.rows_by_index[r.Index] = r end
end
state.targets = { [3102] = 4, [3105] = 3, [3107] = 2, [3108] = 2, [3109] = 0, [3110] = 1, [3111] = 3, [2107] = 2 }

CityOperationTypes = { BUILD = 1, PARAM_UNIT_TYPE = 2, PARAM_BUILDING_TYPE = 3, PARAM_DISTRICT_TYPE = 4, PARAM_PROJECT_TYPE = 5, PARAM_X = 6, PARAM_Y = 7 }
CityOperationResults = { PLOTS = 1 }

local function growth_obj()
  local c = state.city
  local o = {}
  o.GetFood = function() return c.food end
  o.GetFoodSurplus = function() return c.surplus end
  o.GetGrowthThreshold = function() return c.threshold end
  o.GetTurnsUntilGrowth = function() return c.turns_growth end
  o.GetHousing = function() return c.housing end
  o.GetHousingFromWater = function() return c.h_water end
  o.GetHousingFromBuildings = function() return c.h_buildings end
  o.GetHousingFromImprovements = function() return c.h_improvements end
  o.GetHousingFromDistricts = function() return c.h_districts end
  o.GetHousingFromCivics = function() return c.h_civics end
  o.GetAmenities = function() return c.amenities end
  o.GetAmenitiesNeeded = function() return c.amenities_needed end
  o.GetAmenitiesFromLuxuries = function() return c.a_luxuries end
  o.GetAmenitiesFromEntertainment = function() return c.a_entertainment end
  o.GetAmenitiesFromReligion = function() return c.a_religion end
  o.GetAmenitiesFromCivics = function() return c.a_civics end
  o.GetAmenitiesFromDistricts = function() return c.a_districts end
  o.GetAmenitiesFromImprovements = function() return c.a_improvements end
  return o
end

local function loyalty_obj()
  local c = state.city
  return {
    GetLoyalty = function() return c.loyalty end,
    GetMaxLoyalty = function() return c.loyalty_max end,
    GetLoyaltyPerTurn = function() return c.loyalty_pt end,
    GetTurnsToConversion = function() return c.loyalty_turns end,
  }
end

local function power_obj()
  local c = state.city
  return {
    GetRequiredPower = function() return c.power_required end,
    GetFreePower = function() return c.power_free end,
    GetTemporaryPower = function() return c.power_temp end,
    IsFullyPowered = function() return c.fully_powered end,
  }
end

local function queue_obj()
  local q = {}
  function q:GetSize()
    if state.queue.size_error then error('queue size unavailable') end
    if state.queue.size ~= nil then return state.queue.size end
    return #state.queue.entries
  end
  function q:GetCurrentProductionTypeHash()
    if state.queue.hash_error then error('hash unavailable') end
    return state.queue.current_hash
  end
  function q:GetAt(i) return state.queue.entries[i + 1] end
  function q:GetTurnsLeft(h)
    if h == nil then return state.queue.turns_left end
    if state.turns_error then error('turns unavailable') end
    return state.turns[h]
  end
  function q:CanProduce(h, flag)
    state.calls.can_produce = (state.calls.can_produce or 0) + 1
    if state.can_produce_error then error('CanProduce unavailable') end
    return state.produce[h] == true
  end
  function q:GetProductionCost(h)
    if state.cost_error then error('cost unavailable') end
    local row = state.rows_by_hash[h]
    return row and row.Cost or nil
  end
  function q:HasBeenPlaced(h)
    if state.placed_error then error('placed unavailable') end
    return state.placed[h] == true
  end
  return q
end

local function districts_obj()
  local list = {}
  for _, d in ipairs(state.built_districts) do
    table.insert(list, {
      IsPillaged = function() return d.pillaged == true end,
      GetType = function() return d.type end,
      GetX = function() return d.x end,
      GetY = function() return d.y end,
    })
  end
  return { Members = function() return ipairs(list) end }
end

local function buildings_obj()
  return {
    HasBuilding = function(self, idx) return state.built_buildings[idx] ~= nil end,
    IsPillaged = function(self, idx) return state.built_buildings[idx] ~= nil and state.built_buildings[idx].pillaged == true end,
  }
end

local c = state.city
city_obj = {
  GetID = function() return c.id end,
  GetOwner = function() return 0 end,
  GetName = function() return c.name end,
  GetPopulation = function() return c.pop end,
  GetX = function() return c.x end,
  GetY = function() return c.y end,
  IsCapital = function() return c.capital end,
  GetYield = function(self, id) return c.yields[(function() local keys = { 'FOOD', 'PRODUCTION', 'GOLD', 'SCIENCE', 'CULTURE', 'FAITH' }; return keys[id + 1] end)()] end,
  GetGrowth = function() if c.growth_error then error('growth unavailable') end return growth_obj() end,
  GetCulturalIdentity = function() if c.loyalty_error then error('loyalty unavailable') end return loyalty_obj() end,
  GetPower = function() if c.power_error then error('power unavailable') end return power_obj() end,
  GetBuildQueue = function() if c.queue_unavailable then error('queue unavailable') end return queue_obj() end,
  GetDistricts = function() return districts_obj() end,
  GetBuildings = function() return buildings_obj() end,
}

player_obj = {
  GetCities = function() return { Members = function() return ipairs({ city_obj }) end } end,
  GetDiplomacy = function()
    if state.diplo_error then error('diplomacy unavailable') end
    return { IsAtWarWith = function(self, owner) return state.at_war[owner] == true end }
  end,
  GetTrade = function()
    return { GetOutgoingRouteCapacity = function() return state.trader_cap end }
  end,
  GetUnits = function()
    local list = {}
    for _, u in ipairs(state.player_units) do
      local t = u.type
      table.insert(list, { GetType = function() return t end })
    end
    return { Members = function() return ipairs(list) end }
  end,
}
-- Refuse any read of a non-local player: the probe must never touch opponents.
Players = setmetatable({ [0] = player_obj }, { __index = function(_, k) error('forbidden: other player ' .. tostring(k)) end })

local vis = {
  IsVisible = function(self, x, y)
    if state.vis_error then error('visibility unavailable') end
    if state.fog[x .. ',' .. y] then return false end
    return true
  end,
  IsUnitVisible = function(self, u)
    if state.unit_vis_nil then return nil end
    if u ~= nil and u.hidden == true then return false end
    return true
  end,
}
PlayersVisibility = { [0] = vis }

Map = {
  GetPlotDistance = function(x1, y1, x2, y2) return math.max(math.abs(x1 - x2), math.abs(y1 - y2)) end,
  GetPlot = function(x, y)
    if x < 0 or y < 0 or x > 40 or y > 40 then return nil end
    return { x = x, y = y }
  end,
  GetPlotByIndex = function(pid)
    local i = pid - 1000
    if i < 1 then return nil end
    return { GetX = function() return 10 + i end, GetY = function() return 10 end }
  end,
}

MapLayers = { ANY = 0 }
Units = {
  GetUnitsInPlotLayerID = function(x, y, layer)
    table.insert(state.calls.units_at, x .. ',' .. y)
    if state.units_layer_error then error('units layer unavailable') end
    return state.units_at[x .. ',' .. y]
  end,
}

CityManager = {
  CanStartOperation = function(city, op, chk, test)
    if state.can_start_error then error('CanStartOperation unavailable') end
    if type(chk) ~= 'table' then return nil end
    local h = chk[CityOperationTypes.PARAM_UNIT_TYPE]
    if h ~= nil then return state.unit_ok[h] == true end
    h = chk[CityOperationTypes.PARAM_BUILDING_TYPE]
    if h ~= nil then return state.building_ok[h] == true end
    h = chk[CityOperationTypes.PARAM_DISTRICT_TYPE]
    if h ~= nil then
      if chk[CityOperationTypes.PARAM_X] ~= nil or chk[CityOperationTypes.PARAM_Y] ~= nil then
        local ok = false
        for _, d in ipairs(state.built_districts) do
          local row = state.rows_by_index[d.type]
          if row ~= nil and row.Hash == h and d.pillaged and d.x == chk[CityOperationTypes.PARAM_X] and d.y == chk[CityOperationTypes.PARAM_Y] then
            ok = state.district_repair_ok[h] == true
          end
        end
        return ok
      end
      return false
    end
    return nil
  end,
  GetOperationTargets = function(city, op, chk)
    table.insert(state.calls.targets, chk)
    if state.targets_error then error('GetOperationTargets unavailable') end
    local h = chk[CityOperationTypes.PARAM_DISTRICT_TYPE] or chk[CityOperationTypes.PARAM_BUILDING_TYPE]
    local n = state.targets[h]
    if n == nil then return nil end
    local t = {}
    for i = 1, n do t[i] = 1000 + i end
    return { [CityOperationResults.PLOTS] = t }
  end,
}

Game = {
  GetLocalPlayer = function() return 0 end,
  GetCurrentGameTurn = function() return state.turn end,
}

function add_unit(owner, type_index, x, y, opts)
  opts = opts or {}
  local hp = opts.hp or 100
  local max_hp = opts.max_hp or 100
  local u = {
    GetOwner = function()
      if opts.hidden then state.calls.hidden_probe = (state.calls.hidden_probe or 0) + 1 end
      return owner
    end,
    GetType = function()
      if opts.hidden then state.calls.hidden_probe = (state.calls.hidden_probe or 0) + 1 end
      return type_index
    end,
    GetX = function() return x end,
    GetY = function() return y end,
    GetDamage = function() return max_hp - hp end,
    GetMaxDamage = function() return max_hp end,
    hidden = opts.hidden == true,
  }
  local key = x .. ',' .. y
  state.units_at[key] = state.units_at[key] or {}
  table.insert(state.units_at[key], u)
  return u
end
'''


class Scene:
    """Fake resident API backed by the Lua fixture (only .session and .lua exist)."""

    def __init__(self):
        self.vm = LuaRuntime()
        self.vm.execute(_FIXTURE)
        self.session_calls = 0
        self.lua_calls = []

    def session(self):
        self.session_calls += 1
        return dict(GAME)

    def lua(self, code, state="InGame"):
        assert state == "InGame"
        self.lua_calls.append(code)
        lines = []
        self.vm.globals().print = lambda s: lines.append(s)
        self.vm.execute(code)
        return lines

    def set(self, code):
        self.vm.execute(code)

    def eval(self, expr):
        return self.vm.eval(expr)

    def call(self, **args):
        result = production.dispatch("advisor_city", args, self)
        json.dumps(result, allow_nan=False)
        return result


def _by_item(result):
    return {c["item"]: c for c in result["candidates"]}


# ---------------------------------------------------------------------------
# Contract: schema, validation, read-only Lua
# ---------------------------------------------------------------------------

def test_exports_and_schema():
    public = {k for k in vars(production) if not k.startswith("_")}
    assert public == {"TOOLS", "dispatch"}
    assert isinstance(production.TOOLS, list) and len(production.TOOLS) == 1
    spec = production.TOOLS[0]
    assert spec["name"] == "advisor_city"
    schema = spec["inputSchema"]
    assert schema["type"] == "object"
    assert schema["required"] == ["city_id"]
    assert set(schema["properties"]) == {"city_id", "focus", "danger"}
    assert schema["additionalProperties"] is False
    assert schema["properties"]["city_id"]["type"] == "integer"
    assert schema["properties"]["city_id"]["minimum"] == 0
    assert schema["properties"]["city_id"]["maximum"] == 2147483647
    assert schema["properties"]["focus"]["enum"] == [
        "auto", "science", "culture", "domination", "religion", "diplomacy", "score"]
    assert schema["properties"]["danger"]["type"] == "boolean"
    assert "建议" in spec["description"] and "只读" in spec["description"]


def test_invalid_arguments_never_touch_api():
    api = Mock()
    bad = [
        ("advisor_other", {"city_id": 7}),
        ("advisor_city", None),
        ("advisor_city", {}),
        ("advisor_city", {"city_id": 7, "extra": 1}),
        ("advisor_city", {"city_id": True}),
        ("advisor_city", {"city_id": 7.0}),
        ("advisor_city", {"city_id": "7"}),
        ("advisor_city", {"city_id": -1}),
        ("advisor_city", {"city_id": 2147483648}),
        ("advisor_city", {"city_id": 7, "focus": "food"}),
        ("advisor_city", {"city_id": 7, "focus": 1}),
        ("advisor_city", {"city_id": 7, "danger": "yes"}),
        ("advisor_city", {"city_id": 7, "danger": 1}),
        ("advisor_city", {"city_id": 7, "danger": None}),
    ]
    for name, args in bad:
        with pytest.raises(ValueError):
            production.dispatch(name, args, api)
    assert not api.mock_calls


def test_static_lua_is_read_only():
    code = production._QUERY
    for forbidden in ("RequestOperation", "RequestCommand", "RequestPlayerOperation", "RequestAction",
                      "RequestCommand", "FinishMoves", "RemoveAt", "SetGoldBalance", "ChangeGoldBalance",
                      "SetResearch", "SetProduction", "CityManager.Request", "PlayerOperations",
                      "---END---", "/api/", "Players[other", "GetOtherPlayer", "Map.GetUnitsAt",
                      "Units.GetUnitsInPlotLayerID(pCity", "GetReachableTargets"):
        assert forbidden not in code
    # only self-local city + own visible plots are enumerated
    assert "player:GetCities():Members()" in code
    assert "player:GetDiplomacy()" in code
    assert "player:GetTrade()" in code
    assert "IsAtWarWith" in code
    assert "PlayersVisibility[me]" in code
    assert "vis:IsVisible(px,py)" in code
    assert "Units.GetUnitsInPlotLayerID(px,py,MapLayers.ANY)" in code
    assert "vis:IsUnitVisible(other)" in code
    assert "CityOperationResults.PLOTS" in code
    assert "Map.GetPlotByIndex(pid)" in code
    assert "Players[" not in code.replace("PlayersVisibility", "")
    for token in ("CanProduce", "CanStartOperation", "GetOperationTargets", "IsPillaged",
                  "UnitReplaces", "BuildingReplaces", "DistrictReplaces",
                  "CivUniqueUnitType", "ReplacesUnitType", "CivUniqueBuildingType", "ReplacesBuildingType",
                  "CivUniqueDistrictType", "ReplacesDistrictType",
                  "FoodSurplus", "Housing", "AmenitiesNeeded", "GetLoyaltyPerTurn",
                  "IsFullyPowered", "GetCurrentProductionTypeHash"):
        assert token in code


def test_probe_turn_mismatch_is_discarded():
    api = Mock()
    api.session.return_value = dict(GAME)
    api.lua.return_value = ["OBS|turn|number|56", "OBS|player|number|0"]
    with pytest.raises(ValueError):
        production.dispatch("advisor_city", {"city_id": 7}, api)
    assert api.lua.call_count == 2


def test_unknown_city_is_rejected_without_touching_other_players():
    scene = Scene()
    with pytest.raises(ValueError, match="未找到"):
        production.dispatch("advisor_city", {"city_id": 999}, scene)
    # only the local city list was enumerated; no candidate enumeration ran
    assert len(scene.lua_calls) == 1
    assert scene.eval("state.calls.can_produce") is None
    assert scene.eval("#state.calls.targets") == 0
    assert scene.eval("state.calls.units_at[1]") is None


# ---------------------------------------------------------------------------
# Baseline full read
# ---------------------------------------------------------------------------

def test_full_read_baseline():
    scene = Scene()
    r = scene.call(city_id=7)
    assert r["tool"] == "advisor_city"
    assert r["source"] == "InGame"
    assert r["read_only"] is True and r["recommendation_only"] is True and r["is_operation"] is False
    assert r["turn"] == 55 and r["phase"] == "PLAYER_TURN"
    assert r["turn_check"] == "session_and_probe"
    assert r["probe_turn_available"] == {"InGame": True}
    assert r["game"]["player"] == 0 and r["game"]["boot"] == "fixture-boot"
    assert r["city_id"] == 7
    city = r["city"]
    assert city["name"] == "长安" and city["population"] == 4 and city["is_capital"] is True
    assert city["yields"] == {"food": 9, "production": 7, "gold": 4, "science": 5, "culture": 3, "faith": 2}
    assert city["food"] == {"surplus": 4, "stored": 10, "growth_threshold": 24, "turns_until_growth": 5}
    assert city["housing"]["value"] == 7 and city["housing"]["gap_to_population"] == 3
    assert city["housing"]["level"] == "充足"
    assert city["housing"]["from_water"] == 3 and city["housing"]["from_buildings"] == 1
    assert city["amenities"]["value"] == 3 and city["amenities"]["needed"] == 2
    assert city["amenities"]["balance"] == 1 and city["amenities"]["level"] == "有余"
    assert city["loyalty"] == {"available": True, "value": 100, "max": 100, "per_turn": 2, "turns_to_conversion": None}
    assert city["power"] == {"available": True, "required": 4, "free": 4, "temporary": 0, "fully_powered": True}
    q = city["queue"]
    assert q["status"] == "producing" and q["size"] == 2 and q["current"] == "UNIT_SCOUT"
    assert q["current_kind"] == "unit" and q["turns_left"] == 3
    assert q["items"] == [
        {"index": 0, "kind": "unit", "item": "UNIT_SCOUT", "known": True},
        {"index": 1, "kind": "building", "item": "BUILDING_MONUMENT", "known": True},
    ]
    assert r["danger"]["state"] is False and r["danger"]["source"] == "observed"
    assert r["danger"]["visible_enemies"] == []
    assert r["danger"]["checked_radius"] == 3 and r["danger"]["checked_visible_plots"] == 49
    assert r["focus"] == {"requested": "auto", "profile": "balanced",
                          "profile_label": production._PROFILE_LABELS["balanced"],
                          "reason": r["focus"]["reason"]}
    assert r["risks"] == []
    assert r["unknowns"] == []
    # in-queue items are not recommended again
    assert {c["item"] for c in r["candidates"]}.isdisjoint({"UNIT_SCOUT", "BUILDING_MONUMENT"})
    assert r["not_candidates"]["in_queue"] == [{"kind": "unit", "item": "UNIT_SCOUT"},
                                               {"kind": "building", "item": "BUILDING_MONUMENT"}]
    # sorted descending by score then turns
    keys = [(-c["score"], c["turns"] if c["turns"] is not None else 10**9, c["kind"], c["item"]) for c in r["candidates"]]
    assert keys == sorted(keys)
    assert r["candidate_count"] == len(r["candidates"]) or r["candidate_count"] >= len(r["candidates"])
    assert r["candidates"][0]["category"] == "growth"  # pillaged water mill repair (6 + 3)
    for c in r["candidates"]:
        assert c["reasons"], c["item"]
        assert c["tradeoff"] and c["exit"], c["item"]
        assert isinstance(c["score"], int) and c["score"] == c["score"]
        assert c["turns"] is None or (isinstance(c["turns"], (int, float)) and c["turns"] >= 0)
        assert c["status"] in {"ready", "needs_placement", "repair"}
        json.dumps(c, allow_nan=False)
    # session called at least twice per capture; every lua call is InGame-only by Scene.lua
    assert scene.session_calls >= 2
    assert len(scene.lua_calls) == 1


def test_unique_replacements_are_included_and_bases_excluded():
    scene = Scene()
    r = scene.call(city_id=7)
    cands = _by_item(r)
    hop = cands["UNIT_HOPLITE"]
    assert hop["replaces"] == "UNIT_SPEARMAN" and hop["unique_replacement"] is True
    assert hop["category"] == "military" and hop["status"] == "ready"
    assert any("特色替换" in x and "UNIT_SPEARMAN" in x for x in hop["reasons"])
    acro = cands["DISTRICT_ACROPOLIS"]
    assert acro["replaces"] == "DISTRICT_THEATER"
    assert acro["category"] == "culture" and acro["status"] == "needs_placement"
    assert acro["available_tiles"] == 3
    assert "UNIT_SPEARMAN" not in cands and "DISTRICT_THEATER" not in cands


def test_unique_building_replacement_comes_from_building_replaces_table():
    scene = Scene()
    assert "BUILDING_UNIQUE_GRANARY" not in _by_item(scene.call(city_id=7))
    # 该文明不能再造基础粮仓，只能造替代它的特色建筑（由 BuildingReplaces 的 CivUniqueBuildingType 指向）
    scene.set("state.produce[2108] = true; state.produce[2102] = false")
    r = scene.call(city_id=7)
    cands = _by_item(r)
    ub = cands["BUILDING_UNIQUE_GRANARY"]
    assert ub["replaces"] == "BUILDING_GRANARY" and ub["unique_replacement"] is True
    assert ub["category"] == "growth" and ub["status"] == "ready" and ub["name"] == "皇家粮仓"
    assert any("特色替换" in x and "BUILDING_GRANARY" in x for x in ub["reasons"])
    assert "替代 BUILDING_GRANARY" in ub["tradeoff"]
    assert "BUILDING_GRANARY" not in cands


def test_statuses_distinguish_ready_placement_and_repair():
    scene = Scene()
    r = scene.call(city_id=7)
    cands = _by_item(r)
    # ready: units / non-wonder buildings
    assert cands["BUILDING_GRANARY"]["status"] == "ready" and cands["BUILDING_GRANARY"]["status_label"] == "能造"
    assert cands["BUILDING_GRANARY"]["category"] == "growth" and cands["BUILDING_GRANARY"]["turns"] == 4
    assert cands["BUILDING_GRANARY"]["cost"] == 65 and cands["BUILDING_GRANARY"]["horizon"] == "短期"
    assert cands["UNIT_WARRIOR"]["category"] == "military" and cands["UNIT_WARRIOR"]["status"] == "ready"
    assert cands["UNIT_BUILDER"]["category"] == "infra"
    assert cands["UNIT_SETTLER"]["category"] == "expansion"
    assert cands["UNIT_MISSIONARY"]["category"] == "faith"
    assert cands["BUILDING_WALLS"]["category"] == "defense"
    assert cands["BUILDING_ARENA"]["category"] == "amenity" and cands["BUILDING_ARENA"]["status"] == "ready"
    # needs placement: districts and wonders with engine-reported legal plot counts
    campus = cands["DISTRICT_CAMPUS"]
    assert campus["status"] == "needs_placement" and campus["status_label"] == "待选址"
    assert campus["category"] == "science" and campus["available_tiles"] == 4 and campus["turns"] == 7
    assert any("待选址" in x and "4 个合法可放置地块" in x for x in campus["reasons"])
    pyr = cands["BUILDING_PYRAMIDS"]
    assert pyr["status"] == "needs_placement" and pyr["category"] == "wonder" and pyr["available_tiles"] == 2
    assert pyr["turns"] == 12 and pyr["horizon"] == "中长期"
    # repairs: pillaged district uses its coordinates; pillaged building uses its hash
    mill = cands["BUILDING_WATER_MILL"]
    assert mill["status"] == "repair" and mill["status_label"] == "可修复" and mill["category"] == "growth"
    holy = cands["DISTRICT_HOLY_SITE"]
    assert holy["status"] == "repair" and holy["category"] == "faith" and holy["turns"] == 7
    assert any("IsPillaged" in x for x in mill["reasons"]) and any("IsPillaged" in x for x in holy["reasons"])
    # score math: water mill = balanced growth 6 + repair 3
    assert mill["score"] == 9
    assert holy["score"] == 3 + 3


def test_blocked_items_are_listed_not_recommended():
    scene = Scene()
    r = scene.call(city_id=7)
    cands = _by_item(r)
    blocked = {b["item"]: b for b in r["not_candidates"]["blocked"]}
    assert "UNIT_TRADER" not in cands
    assert "商队" in blocked["UNIT_TRADER"]["reason"] and "2" in blocked["UNIT_TRADER"]["reason"]
    assert "DISTRICT_ENCAMPMENT" not in cands
    assert blocked["DISTRICT_ENCAMPMENT"]["status"] == "no_site"
    assert "可放置地块 0" in blocked["DISTRICT_ENCAMPMENT"]["reason"]
    # restoring route capacity makes the trader a normal candidate
    scene.set("state.trader_cap = 3")
    r2 = scene.call(city_id=7)
    trader = _by_item(r2)["UNIT_TRADER"]
    assert trader["category"] == "gold" and trader["status"] == "ready"


def test_projects_follow_engine_can_produce():
    scene = Scene()
    r = scene.call(city_id=7)
    assert "PROJECT_LAUNCH_EARTH_SATELLITE" not in _by_item(r)
    scene.set("state.produce[4101] = true")
    r2 = scene.call(city_id=7, focus="science")
    sat = _by_item(r2)["PROJECT_LAUNCH_EARTH_SATELLITE"]
    assert sat["kind"] == "project" and sat["status"] == "ready" and sat["category"] == "science"
    assert sat["turns"] == 20 and sat["horizon"] == "中长期"
    assert any("CanProduce 通过" in x for x in sat["reasons"])


# ---------------------------------------------------------------------------
# Focus profiles
# ---------------------------------------------------------------------------

def test_focus_science_top_is_campus_and_library_toggle_changes_top():
    scene = Scene()
    r = scene.call(city_id=7, focus="science")
    assert r["focus"]["profile"] == "science" and r["focus"]["requested"] == "science"
    top = r["candidates"][0]
    assert top["item"] == "DISTRICT_CAMPUS" and top["category"] == "science"
    assert top["score"] == production._WEIGHTS["science"]["science"]
    # once built, an unlocked campus building becomes the ready science pick
    scene.set("state.produce[2105] = true; state.produce[3102] = false")
    r2 = scene.call(city_id=7, focus="science")
    top2 = r2["candidates"][0]
    assert top2["item"] == "BUILDING_LIBRARY" and top2["category"] == "science" and top2["status"] == "ready"
    # explicit focus changes ordering relative to culture
    r3 = Scene().call(city_id=7, focus="culture")
    assert _by_item(r3)["DISTRICT_CAMPUS"]["score"] < top["score"]


def test_focus_culture_religion_diplomacy_domination():
    scene = Scene()
    culture = scene.call(city_id=7, focus="culture")
    assert culture["focus"]["profile"] == "culture"
    assert culture["candidates"][0]["item"] == "DISTRICT_ACROPOLIS"
    religion = scene.call(city_id=7, focus="religion")
    assert religion["focus"]["profile"] == "religion"
    assert religion["candidates"][0]["item"] == "DISTRICT_HOLY_SITE"
    assert religion["candidates"][0]["status"] == "repair"
    diplomacy = scene.call(city_id=7, focus="diplomacy")
    assert diplomacy["focus"]["profile"] == "diplomacy"
    assert diplomacy["candidates"][0]["item"] == "DISTRICT_DIPLOMATIC_QUARTER"
    domination = scene.call(city_id=7, focus="domination")
    assert domination["focus"]["profile"] == "domination"
    assert domination["candidates"][0]["category"] == "military"
    assert domination["candidates"][0]["item"] in {"UNIT_HOPLITE", "UNIT_WARRIOR"}


def test_focus_score_and_auto():
    scene = Scene()
    score = scene.call(city_id=7, focus="score")
    assert score["focus"]["profile"] == "score"
    top = score["candidates"][0]
    assert top["category"] in {"growth", "science", "culture", "faith"}  # weight-7 directions
    auto = scene.call(city_id=7)
    assert auto["focus"]["requested"] == "auto" and auto["focus"]["profile"] == "balanced"
    assert "auto" in auto["focus"]["reason"]


# ---------------------------------------------------------------------------
# Danger: explicit input or self-read visible enemies; never fog / other players
# ---------------------------------------------------------------------------

def test_explicit_danger_overrides_and_boosts_defense():
    scene = Scene()
    base = scene.call(city_id=7, focus="science")
    base_walls = _by_item(base)["BUILDING_WALLS"]["score"]
    r = scene.call(city_id=7, focus="science", danger=True)
    assert r["danger"]["state"] is True and r["danger"]["source"] == "explicit"
    assert r["candidates"][0]["category"] == "defense"
    assert r["candidates"][0]["item"] == "BUILDING_WALLS"
    walls = _by_item(r)["BUILDING_WALLS"]
    assert walls["score"] == base_walls + 24
    assert any("危险状态" in x for x in walls["reasons"])
    assert any(rk["code"] == "danger" for rk in r["risks"])
    assert any("危险" in x for x in r["exit_conditions"])
    assert "危险" in r["summary"]


def test_visible_enemy_triggers_observed_danger_and_auto_defense():
    scene = Scene()
    scene.set("add_unit(2, 151, 12, 10)")  # enemy combat unit 2 tiles away, visible
    r = scene.call(city_id=7)
    d = r["danger"]
    assert d["state"] is True and d["source"] == "observed"
    assert len(d["visible_enemies"]) == 1
    enemy = d["visible_enemies"][0]
    assert enemy["type"] == "UNIT_ENEMY_WARRIOR" and enemy["name"] == "敌军勇士"
    assert enemy["owner"] == 2 and enemy["distance"] == 2 and enemy["combat"] is True
    assert enemy["hp"] == 100 and enemy["max_hp"] == 100
    assert "最近 2 格" in d["reason"]
    # auto resolution switches to the defense profile
    assert r["focus"]["profile"] == "defense"
    assert r["candidates"][0]["category"] == "defense"
    # explicit danger=false is authoritative, but visible enemies are still reported
    r2 = scene.call(city_id=7, danger=False)
    assert r2["danger"]["state"] is False and r2["danger"]["source"] == "explicit"
    assert len(r2["danger"]["visible_enemies"]) == 1
    assert "显式" in r2["danger"]["reason"]


def test_danger_ignores_fog_and_never_queries_hidden_plots():
    scene = Scene()
    scene.set("state.fog['13,10'] = true; add_unit(2, 151, 13, 10)")
    r = scene.call(city_id=7)
    assert r["danger"]["state"] is False and r["danger"]["source"] == "observed"
    assert r["danger"]["visible_enemies"] == []
    requested = list(scene.eval("state.calls.units_at").values())
    assert "13,10" not in requested
    assert "12,10" in requested  # neighbouring visible plot was checked
    assert any("不读取迷雾" in x for x in [r["danger"]["reason"]])


def test_danger_ignores_peaceful_foreigners_and_hidden_units():
    scene = Scene()
    scene.set("state.at_war[2] = false; add_unit(2, 151, 11, 10); add_unit(3, 151, 10, 11)")
    r = scene.call(city_id=7)
    assert r["danger"]["state"] is False and r["danger"]["visible_enemies"] == []
    scene2 = Scene()
    scene2.set("add_unit(2, 151, 11, 10, {hidden = true})")
    r2 = scene2.call(city_id=7)
    # 隐藏单位：不计数、不读取其字段；且"看不到"不等于安全 → 未知
    d2 = r2["danger"]
    assert d2["state"] is None and d2["source"] == "unknown"
    assert d2["visible_enemies"] == [] and d2["scan_complete"] is False
    assert (scene2.eval("state.calls.hidden_probe") or 0) == 0
    assert any("敌情" in x for x in r2["unknowns"])
    assert r2["focus"]["profile"] == "balanced"


def test_danger_unknown_when_unit_visibility_api_missing_or_unconfirmed():
    # IsUnitVisible 不存在：不得默认 true
    scene = Scene()
    scene.set("PlayersVisibility[0].IsUnitVisible = nil")
    r = scene.call(city_id=7)
    assert r["danger"]["state"] is None and r["danger"]["source"] == "unknown"
    assert r["danger"]["scan_complete"] is None
    # Units.GetUnitsInPlotLayerID 不存在
    scene2 = Scene()
    scene2.set("Units = nil")
    r2 = scene2.call(city_id=7)
    assert r2["danger"]["state"] is None and r2["danger"]["source"] == "unknown"
    # 单位枚举存在但每个单位无法确认可见性（返回 nil）：不能当作安全
    scene3 = Scene()
    scene3.set("add_unit(2, 151, 12, 10); state.unit_vis_nil = true")
    r3 = scene3.call(city_id=7)
    assert r3["danger"]["state"] is None and r3["danger"]["source"] == "unknown"
    assert r3["danger"]["visible_enemies"] == [] and r3["danger"]["scan_complete"] is False
    assert r3["focus"]["profile"] == "balanced"
    # 可见地块的单位枚举报错：扫描不完整 → 未知
    scene4 = Scene()
    scene4.set("state.units_layer_error = true")
    r4 = scene4.call(city_id=7)
    assert r4["danger"]["state"] is None and r4["danger"]["source"] == "unknown"
    assert r4["danger"]["scan_complete"] is False
    # 邻近有单位但 IsUnitVisible 返回 nil：不计数、不算安全 → 未知
    scene5 = Scene()
    scene5.set("add_unit(2, 151, 11, 10); state.unit_vis_nil = true")
    r5 = scene5.call(city_id=7)
    assert r5["danger"]["state"] is None and r5["danger"]["visible_enemies"] == []


def test_danger_unknown_when_visibility_unavailable():
    scene = Scene()
    scene.set("state.vis_error = true")
    r = scene.call(city_id=7)
    assert r["danger"]["state"] is None and r["danger"]["source"] == "unknown"
    assert r["danger"]["visible_enemies"] == []
    assert any("敌情" in x for x in r["unknowns"])
    assert r["focus"]["profile"] == "balanced"  # unknown danger does not fabricate defense priority
    assert not any(rk["code"] == "danger" for rk in r["risks"])
    assert r["candidates"]


def test_enemy_civilian_adjacent_triggers_and_three_combat_units_far_trigger():
    scene = Scene()
    scene.set("add_unit(2, 152, 11, 10)")  # enemy worker adjacent
    r = scene.call(city_id=7)
    assert r["danger"]["state"] is True
    assert r["danger"]["visible_enemies"][0]["combat"] is False
    scene3 = Scene()
    scene3.set("add_unit(2, 151, 13, 10); add_unit(2, 151, 13, 9); add_unit(2, 151, 13, 11)")
    r3 = scene3.call(city_id=7)
    assert r3["danger"]["state"] is True and len(r3["danger"]["visible_enemies"]) == 3


# ---------------------------------------------------------------------------
# Situational evidence and scoring
# ---------------------------------------------------------------------------

def test_food_and_housing_crisis_boosts_growth_with_evidence():
    scene = Scene()
    base = _by_item(scene.call(city_id=7))
    scene.set("state.city.surplus = -2; state.city.housing = 4")
    r = scene.call(city_id=7)
    cands = _by_item(r)
    assert r["candidates"][0]["category"] == "growth"
    granary = cands["BUILDING_GRANARY"]
    assert granary["score"] == base["BUILDING_GRANARY"]["score"] + 14 + 12
    assert any("粮食盈余为负" in x for x in granary["reasons"])
    assert any("住房 4 ≤ 人口 4" in x for x in granary["reasons"])
    codes = {rk["code"] for rk in r["risks"]}
    assert {"food_deficit", "housing_full"} <= codes
    assert any("粮食" in x for x in r["exit_conditions"])
    assert any("住房" in x for x in r["exit_conditions"])
    assert r["city"]["food"]["surplus"] == -2 and r["city"]["housing"]["gap_to_population"] == 0
    assert r["city"]["housing"]["level"] == "受限"


def test_housing_tight_and_food_zero_are_medium():
    scene = Scene()
    scene.set("state.city.surplus = 0; state.city.housing = 5")
    r = scene.call(city_id=7)
    granary = _by_item(r)["BUILDING_GRANARY"]
    assert granary["score"] == 6 + 8 + 6
    assert any("粮食盈余为 0" in x for x in granary["reasons"])
    assert any("住房余量仅 1" in x for x in granary["reasons"])
    sev = {rk["code"]: rk["severity"] for rk in r["risks"]}
    assert sev["food_stagnant"] == "medium" and sev["housing_tight"] == "medium"


def test_amenity_and_loyalty_crisis_boosts_amenity():
    scene = Scene()
    base = _by_item(scene.call(city_id=7))
    scene.set("state.city.amenities = 1; state.city.loyalty = 30; state.city.loyalty_pt = -6")
    r = scene.call(city_id=7)
    cands = _by_item(r)
    assert r["candidates"][0]["category"] == "amenity"
    assert r["candidates"][0]["item"] == "BUILDING_ARENA"
    arena = cands["BUILDING_ARENA"]
    assert arena["score"] == base["BUILDING_ARENA"]["score"] + 14 + 6 + 8
    assert any("宜居度不足" in x for x in arena["reasons"])
    assert any("忠诚" in x for x in arena["reasons"])
    codes = {rk["code"] for rk in r["risks"]}
    assert {"amenity_shortage", "loyalty_falling"} <= codes
    assert any("宜居" in x for x in r["exit_conditions"])
    assert any("忠诚" in x for x in r["exit_conditions"])
    assert r["city"]["amenities"]["balance"] == -1 and r["city"]["amenities"]["level"] == "不足"


def test_power_shortage_is_reported():
    scene = Scene()
    scene.set("state.city.fully_powered = false; state.city.power_free = 1")
    r = scene.call(city_id=7)
    assert r["city"]["power"]["fully_powered"] is False
    assert any(rk["code"] == "power_shortage" for rk in r["risks"])
    assert "未满供" in r["summary"]
    assert any("供电未满" in x for x in r["exit_conditions"]) is False  # exit conditions stay concise


# ---------------------------------------------------------------------------
# Unknown / degraded data
# ---------------------------------------------------------------------------

def test_growth_api_unavailable_degrades_and_does_not_crash():
    scene = Scene()
    scene.set("state.city.growth_error = true")
    r = scene.call(city_id=7)
    city = r["city"]
    assert city["food"]["surplus"] is None and city["housing"]["value"] is None
    assert city["amenities"]["balance"] is None
    assert any("GetGrowth" in x for x in r["unknowns"])
    assert r["candidates"] and r["summary"]
    granary = _by_item(r)["BUILDING_GRANARY"]
    assert granary["score"] == 6  # no boosts fabricated from missing readings
    assert "未知" in r["summary"]


def test_missing_amenity_fields_are_marked_unknown():
    scene = Scene()
    scene.set("state.city.amenities = nil; state.city.amenities_needed = nil")
    r = scene.call(city_id=7)
    assert r["city"]["amenities"]["value"] is None and r["city"]["amenities"]["balance"] is None
    assert r["city"]["amenities"]["level"] == "未知"
    assert any("宜居度数据不完整" in x for x in r["unknowns"])
    assert _by_item(r)["BUILDING_ARENA"]["score"] == 5
    assert not any(rk["code"] in {"amenity_shortage", "amenity_tight"} for rk in r["risks"])


def test_power_api_unavailable_is_unknown_not_shortage():
    scene = Scene()
    scene.set("state.city.power_error = true")
    r = scene.call(city_id=7)
    assert r["city"]["power"]["available"] is False and r["city"]["power"]["fully_powered"] is None
    assert any("供电未知" in x for x in r["unknowns"])
    assert not any(rk["code"] == "power_shortage" for rk in r["risks"])


def test_loyalty_api_unavailable_and_conversion_soon():
    scene = Scene()
    scene.set("state.city.loyalty_error = true")
    r = scene.call(city_id=7)
    assert r["city"]["loyalty"]["available"] is False and r["city"]["loyalty"]["value"] is None
    assert any("忠诚度未知" in x for x in r["unknowns"])
    scene2 = Scene()
    scene2.set("state.city.loyalty = 60; state.city.loyalty_pt = -3; state.city.loyalty_turns = 6")
    r2 = scene2.call(city_id=7)
    codes = {rk["code"] for rk in r2["risks"]}
    assert {"loyalty_falling", "loyalty_conversion_soon"} <= codes
    assert r2["city"]["loyalty"]["turns_to_conversion"] == 6


def test_queue_size_error_is_unknown_not_idle():
    scene = Scene()
    scene.set("state.queue.size_error = true")
    r = scene.call(city_id=7)
    q = r["city"]["queue"]
    assert q["status"] == "unknown" and q["current"] is None and q["size"] is None
    assert any("队列" in x for x in r["unknowns"])
    assert "未知" in r["summary"]
    assert r["candidates"]  # production list still works


def test_ghost_queue_is_unknown_not_idle():
    scene = Scene()
    scene.set("state.queue.entries = { {}, {} }; state.queue.current_hash = 1102")
    r = scene.call(city_id=7)
    assert r["city"]["queue"]["status"] == "unknown"
    assert any("头项" in x for x in r["unknowns"])
    scene2 = Scene()
    scene2.set("state.queue.entries = {}; state.queue.current_hash = 1102")
    r2 = scene2.call(city_id=7)
    assert r2["city"]["queue"]["status"] == "unknown"
    assert any("不一致" in x for x in r2["unknowns"])
    scene3 = Scene()
    scene3.set("state.queue.entries = {}; state.queue.current_hash = nil")
    r3 = scene3.call(city_id=7)
    assert r3["city"]["queue"]["status"] == "unknown"
    assert any("哈希未知" in x for x in r3["unknowns"])


def test_idle_queue_allows_former_queue_items_as_candidates():
    scene = Scene()
    scene.set("set_idle_queue()")
    r = scene.call(city_id=7)
    q = r["city"]["queue"]
    assert q["status"] == "idle" and q["size"] == 0 and q["current"] is None and q["items"] == []
    cands = _by_item(r)
    assert "UNIT_SCOUT" in cands and "BUILDING_MONUMENT" in cands
    assert r["not_candidates"]["in_queue"] == []
    scout = cands["UNIT_SCOUT"]
    assert scout["score"] == 4 + 2  # balanced military 4 + fast (<=3 turns) bonus
    assert any("短期" in x for x in scout["reasons"])
    assert any("队列空闲" in x for x in r["tradeoffs"])
    assert "空闲" in r["summary"]


def test_placement_target_query_unavailable_degrades():
    scene = Scene()
    scene.set("state.targets_error = true")
    r = scene.call(city_id=7)
    cands = _by_item(r)
    campus = cands["DISTRICT_CAMPUS"]
    assert campus["status"] == "needs_placement" and campus["available_tiles"] is None
    assert any("合法地块数未知" in x for x in campus["reasons"])
    assert any("选址目标查询不可用" in x for x in r["unknowns"])
    # without target info nothing is silently dropped as "no site"
    assert "DISTRICT_ENCAMPMENT" in cands
    # 选址未知不产生 no_site 排除（商队容量上限仍照常列出）
    assert not any(b.get("status") == "no_site" for b in r["not_candidates"]["blocked"])


def test_placement_tiles_only_from_city_operation_results_plots_and_visible():
    scene = Scene()
    assert _by_item(scene.call(city_id=7))["DISTRICT_CAMPUS"]["available_tiles"] == 4
    # 引擎返回的 4 个地块 id 1001..1004 对应 (11..14,10)；其中 (11,10) 处于迷雾 → 不计入合法可见地块
    scene2 = Scene()
    scene2.set("state.fog['11,10'] = true")
    r2 = scene2.call(city_id=7)
    assert _by_item(r2)["DISTRICT_CAMPUS"]["available_tiles"] == 3
    # 金字塔的 2 个引擎地块 id 1001..1002 → (11,10),(12,10)；迷雾遮住其一后只剩 1 个可见合法地块
    assert _by_item(r2)["BUILDING_PYRAMIDS"]["available_tiles"] == 1
    # 返回结构不是 {[CityOperationResults.PLOTS]=...} 时不得把裸数字当合法地块
    scene3 = Scene()
    scene3.set("CityManager.GetOperationTargets = function() return { 1001, 1002 } end")
    r3 = scene3.call(city_id=7)
    c3 = _by_item(r3)["DISTRICT_CAMPUS"]
    assert c3["status"] == "needs_placement" and c3["available_tiles"] is None
    assert any("选址目标查询不可用" in x for x in r3["unknowns"])
    assert "DISTRICT_ENCAMPMENT" in _by_item(r3)  # 不会因读不到 PLOTS 被误判为 0 地块而丢掉


def test_queue_api_unavailable_yields_no_candidates_and_unknown():
    scene = Scene()
    scene.set("state.city.queue_unavailable = true")
    r = scene.call(city_id=7)
    assert r["city"]["queue"]["status"] == "unknown"
    # 无法枚举可生产项目：只剩不依赖 CanProduce 的受损修复项（CanStartOperation 仍通过）
    assert {c["item"] for c in r["candidates"]} <= {"BUILDING_WATER_MILL", "DISTRICT_HOLY_SITE"}
    assert all(c["status"] == "repair" for c in r["candidates"])
    assert any("生产队列不可用" in x for x in r["unknowns"])
    assert "未知" in r["summary"]


def test_danger_missing_visibility_key_does_not_raise():
    scene = Scene()
    scene.set("PlayersVisibility = {}")
    r = scene.call(city_id=7)
    assert r["danger"]["state"] is None and r["danger"]["source"] == "unknown"
    assert any("敌情" in x for x in r["unknowns"])


# ---------------------------------------------------------------------------
# Summary / determinism
# ---------------------------------------------------------------------------

def test_summary_is_concise_chinese_advice_not_operation():
    scene = Scene()
    r = scene.call(city_id=7, focus="science")
    s = r["summary"]
    assert isinstance(s, str) and "长安" in s
    assert "未修改生产队列" in s and "未发送任何游戏指令" in s and "仅为建议" in s
    assert "焦点" in s and "候选" in s and "取舍" in s and "退出条件" in s
    assert "DISTRICT_CAMPUS" in s and "学院" in s
    assert "已在队列" in s and "UNIT_SCOUT" in s
    assert "不可用/被排除" in s and "UNIT_TRADER" in s
    assert len(s.splitlines()) <= 40
    assert r["tradeoffs"] and r["exit_conditions"]
    assert any("不执行操作" in x or "只给建议" in x for x in r["exit_conditions"])


def test_deterministic_candidates_across_calls():
    scene = Scene()
    a = scene.call(city_id=7, focus="culture")
    b = scene.call(city_id=7, focus="culture")
    assert a["candidates"] == b["candidates"]
    assert a["summary"] == b["summary"]
    assert a["city"] == b["city"]
    assert a["turn"] == b["turn"] == 55


def test_all_focus_values_run():
    scene = Scene()
    for focus in production._FOCUS:
        r = scene.call(city_id=7, focus=focus)
        assert r["focus"]["requested"] == focus
        assert r["focus"]["profile"] in production._WEIGHTS
        assert isinstance(r["summary"], str) and r["summary"]
