"""Offline tests for civ_mcp.advisor.districts.

No game, HTTP, FireTuner or network is touched.

* Pure planner tests build synthetic observations directly.
* Lua dynamic tests execute the real generated query (concatenated with
  plus_observe._BASE) inside lupa.lua53 with a small deterministic Civ6-like
  fixture, covering positive and negative branches of the read-only query.
"""

from __future__ import annotations

import copy
import unittest
from pathlib import Path
from unittest.mock import Mock

from civ_mcp.advisor import districts

ROOT = Path(__file__).resolve().parents[2]
try:
    from civ_mcp.plus import luacheck_min

    from civ_mcp.plus.plus_observe import _BASE
except Exception:  # pragma: no cover - environment guard
    luacheck_min = None
    _BASE = ""
try:
    from lupa.lua53 import LuaRuntime
except Exception:  # pragma: no cover - environment guard
    LuaRuntime = None


FIXTURE_LUA = r'''
local S = SCENARIO or {}
CALLS = {adj = {}, tip = {}}
PRINTED = {}
function print(...)
    local parts = {}
    for i = 1, select("#", ...) do parts[#parts + 1] = tostring(select(i, ...)) end
    PRINTED[#PRINTED + 1] = table.concat(parts, "\t")
end

local function arr(v)
    if type(v) ~= "table" then return {} end
    return v
end

local function rowIterator(list)
    local index = 0
    return function()
        index = index + 1
        local row = list[index]
        if row ~= nil then return row end
    end
end

local function makeInfo(rows, keys)
    local list, by = {}, {}
    for _, row in ipairs(rows) do
        list[#list + 1] = row
        for _, k in ipairs(keys or {}) do
            local v = row[k]
            if v ~= nil then by[v] = row end
        end
    end
    return setmetatable({}, {
        __call = function() return rowIterator(list) end,
        __index = function(_, k) return by[k] end,
    })
end

GameInfo = {}

local yieldRows, yieldIdxByType = {}, {}
for _, r in ipairs(arr(S.yields)) do
    local row = {YieldType = r.type, Index = r.index, Name = r.type}
    yieldRows[#yieldRows + 1] = row
    yieldIdxByType[row.YieldType] = row.Index
end
GameInfo.Yields = makeInfo(yieldRows, {"YieldType", "Index"})

local districtRows, districtTypeByHash, districtTypeByIndex = {}, {}, {}
for _, r in ipairs(arr(S.districts)) do
    local row = {
        DistrictType = r.type,
        Index = r.index,
        Hash = r.hash,
        Cost = r.cost or 0,
        OnePerCity = (r.one_per_city ~= false),
        RequiresPlacement = (r.requires_placement ~= false),
        RequiresPopulation = r.requires_population or 0,
    }
    districtRows[#districtRows + 1] = row
    districtTypeByHash[row.Hash] = row.DistrictType
    districtTypeByIndex[row.Index] = row.DistrictType
end
GameInfo.Districts = makeInfo(districtRows, {"DistrictType", "Index", "Hash"})

local replaceRows = {}
for _, r in ipairs(arr(S.replaces)) do
    replaceRows[#replaceRows + 1] = {
        CivUniqueDistrictType = r.unique,
        ReplacesDistrictType = r.base,
    }
end
GameInfo.DistrictReplaces = makeInfo(replaceRows, {"CivUniqueDistrictType"})

local daRows = {}
for _, r in ipairs(arr(S.district_adjacencies)) do
    daRows[#daRows + 1] = {
        DistrictType = r.district,
        YieldChangeId = r.yield_change_id,
    }
end
GameInfo.District_Adjacencies = makeInfo(daRows, {})

local ycRows = {}
for _, r in ipairs(arr(S.yield_changes)) do
    ycRows[#ycRows + 1] = {
        ID = r.id,
        YieldType = r.yield_type,
        YieldChange = r.yield_change,
        TilesRequired = r.tiles_required or 1,
        OtherDistrictAdjacent = (r.other_district_adjacent and 1 or 0),
        AdjacentDistrict = r.adjacent_district,
        PrereqTech = r.prereq_tech,
        PrereqCivic = r.prereq_civic,
        ObsoleteTech = r.obsolete_tech,
        ObsoleteCivic = r.obsolete_civic,
        Self = (r.self and 1 or 0),
    }
end
GameInfo.Adjacency_YieldChanges = makeInfo(ycRows, {"ID"})

local techRows, techResearched = {}, {}
for i, r in ipairs(arr(S.techs)) do
    local idx = r.index or i
    techRows[#techRows + 1] = {TechnologyType = r.name, Index = idx}
    if r.researched then techResearched[idx] = true end
end
GameInfo.Technologies = makeInfo(techRows, {"TechnologyType", "Index"})

local civicRows, civicResearched = {}, {}
for i, r in ipairs(arr(S.civics)) do
    local idx = r.index or i
    civicRows[#civicRows + 1] = {CivicType = r.name, Index = idx}
    if r.researched then civicResearched[idx] = true end
end
GameInfo.Civics = makeInfo(civicRows, {"CivicType", "Index"})

local function simpleRows(names, field)
    local out = {}
    for i, n in ipairs(arr(names)) do
        local row = {Index = i - 1}
        row[field] = n
        out[#out + 1] = row
    end
    return out
end
GameInfo.Terrains = makeInfo(simpleRows(S.terrains, "TerrainType"), {"Index", "TerrainType"})
GameInfo.Features = makeInfo(simpleRows(S.features, "FeatureType"), {"Index", "FeatureType"})
GameInfo.Improvements = makeInfo(simpleRows(S.improvements, "ImprovementType"), {"Index", "ImprovementType"})

local resRows, resVisible, resourceHashByIndex = {}, {}, {}
for i, r in ipairs(arr(S.resources)) do
    local hash = r.hash or i
    local row = {Index = i - 1, ResourceType = r.name, Hash = hash}
    resRows[#resRows + 1] = row
    resVisible[hash] = (r.visible ~= false)
    resourceHashByIndex[row.Index] = hash
end
GameInfo.Resources = makeInfo(resRows, {"Index", "ResourceType", "Hash"})

local plotsByIndex, plotList = {}, {}
for _, pr in ipairs(arr(S.plots)) do
    local p = {data = pr}
    function p:GetIndex() return pr.id end
    function p:GetX() return pr.x end
    function p:GetY() return pr.y end
    function p:GetOwner()
        if pr.owner == nil then return 0 end
        return pr.owner
    end
    function p:IsWater() return pr.water == true end
    function p:IsLake() return pr.lake == true end
    function p:IsRiver() return pr.river == true end
    function p:IsCoastalLand() return pr.coastal_land == true end
    function p:IsHills() return pr.hills == true end
    function p:GetTerrainType()
        if pr.terrain_idx == nil then return 0 end
        return pr.terrain_idx
    end
    function p:GetFeatureType()
        if pr.feature_idx == nil then return -1 end
        return pr.feature_idx
    end
    function p:GetResourceType()
        if pr.resource_idx == nil then return -1 end
        return pr.resource_idx
    end
    function p:GetImprovementType()
        if pr.improvement_idx == nil then return -1 end
        return pr.improvement_idx
    end
    function p:GetDistrictType()
        if pr.district_idx == nil then return -1 end
        return pr.district_idx
    end
    function p:GetYield(yid)
        local t = pr.tile_yields
        if type(t) ~= "table" then return 0 end
        local v = t[tostring(yid)]
        if v == nil then v = t[yid] end
        if v == nil then return 0 end
        return v
    end
    function p:GetAdjacencyYield(playerId, cityId, distIdx, yIdx)
        local key = tostring(distIdx) .. ":" .. tostring(yIdx)
        CALLS.adj[key] = (CALLS.adj[key] or 0) + 1
        if S.adjacency_error == true then error("adjacency error") end
        local nilSet = S.adjacency_nil
        if type(nilSet) == "table" and nilSet[tostring(yIdx)] == true then return nil end
        local a = S.adjacency
        if type(a) ~= "table" then return 0 end
        local byDist = a[tostring(distIdx)]
        if type(byDist) ~= "table" then return 0 end
        local v = byDist[tostring(yIdx)]
        if v == nil then return 0 end
        if v == "nil" then return nil end
        return v
    end
    function p:GetAdjacencyBonusTooltip(playerId, cityId, distIdx, yIdx)
        local key = tostring(distIdx) .. ":" .. tostring(yIdx)
        CALLS.tip[key] = (CALLS.tip[key] or 0) + 1
        if S.tooltip_error == true then error("tooltip error") end
        local t = nil
        if type(S.tooltips) == "table" and type(S.tooltips[tostring(distIdx)]) == "table" then
            t = S.tooltips[tostring(distIdx)][tostring(yIdx)]
        end
        if t == nil then return "", nil end
        if t == "nil" then return nil, nil end
        return t.text or "", t.required
    end
    function p:CanHaveDistrict(distIdx, owner, cityId)
        if pr.can_have_district ~= nil then return pr.can_have_district == true end
        return true
    end
    plotsByIndex[pr.id] = p
    plotList[#plotList + 1] = p
end

local function plotAt(x, y)
    for _, p in ipairs(plotList) do
        if p.data.x == x and p.data.y == y then return p end
    end
    return nil
end

Map = {}
function Map.GetPlotByIndex(id) return plotsByIndex[id] end
function Map.GetPlot(x, y) return plotAt(x, y) end
function Map.GetAdjacentPlot(x, y, dir)
    if S.map_adjacency_error == true then error("map adjacency error") end
    local p = plotAt(x, y)
    if p == nil then return nil end
    local ids = p.data.adjacent_ids
    if type(ids) ~= "table" then return nil end
    local id = ids[dir + 1]
    if id == nil then return nil end
    return plotsByIndex[id]
end

local cities = {}
for _, cr in ipairs(arr(S.cities)) do
    local city = {data = cr}
    function city:GetID() return cr.id end
    function city:GetName() return cr.name or tostring(cr.id) end
    function city:GetX() return cr.x or 0 end
    function city:GetY() return cr.y or 0 end
    function city:GetOwner() return cr.owner or S.player or 0 end
    function city:GetBuildQueue()
        return {
            CanProduce = function(self, hash, flag)
                if S.can_produce_unknown == true then return nil end
                local dtype = districtTypeByHash[hash]
                if dtype == nil then return false end
                if cr.producible == nil then return true end
                local v = cr.producible[dtype]
                if v == nil then return true end
                return v == true
            end,
            GetProductionCost = function(self, hash)
                local dtype = districtTypeByHash[hash]
                if type(cr.production_cost) ~= "table" then return nil end
                return cr.production_cost[dtype]
            end,
        }
    end
    function city:GetGold()
        return {
            GetPurchaseCost = function(self, yieldIdx, hash)
                local dtype = districtTypeByHash[hash]
                if yieldIdx == yieldIdxByType["YIELD_GOLD"] then
                    if type(cr.gold_purchase) ~= "table" then return nil end
                    return cr.gold_purchase[dtype]
                end
                if yieldIdx == yieldIdxByType["YIELD_FAITH"] then
                    if type(cr.faith_purchase) ~= "table" then return nil end
                    return cr.faith_purchase[dtype]
                end
                return nil
            end,
            GetPlotPurchaseCost = function(self, plotId)
                local p = plotsByIndex[plotId]
                if p == nil then return nil end
                return p.data.purchase_cost
            end,
        }
    end
    cities[#cities + 1] = city
end

local me = S.player or 0
local player = {
    GetID = function() return me end,
    GetCities = function()
        return {Members = function() return ipairs(cities) end}
    end,
    GetTechs = function()
        return {HasTech = function(self, idx) return techResearched[idx] == true end}
    end,
    GetCulture = function()
        return {HasCivic = function(self, idx) return civicResearched[idx] == true end}
    end,
    GetResources = function()
        return {IsResourceVisible = function(self, hash) return resVisible[hash] ~= false end}
    end,
}
Players = {[me] = player}

local vis = nil
if S.visibility_nil ~= true then
    vis = {
        IsVisible = function(self, x, y)
            if S.visibility_error == true then error("visibility error") end
            local key = tostring(x) .. "," .. tostring(y)
            local v = nil
            if type(S.visibility) == "table" then v = S.visibility[key] end
            if v == nil then v = (S.visibility_default ~= false) end
            return v == true
        end,
    }
end
PlayersVisibility = {[me] = vis}

Game = {
    GetLocalPlayer = function() return me end,
    GetCurrentGameTurn = function() return S.turn or 42 end,
}
Locale = {
    Lookup = function(s)
        if type(S.locale) == "table" and S.locale[s] ~= nil then return S.locale[s] end
        return s
    end,
}

CityOperationTypes = {BUILD = 10, PARAM_DISTRICT_TYPE = "district_type"}
CityOperationResults = {PLOTS = "plots"}
CityCommandTypes = {PURCHASE = 20, PARAM_PLOT_PURCHASE = "plot_purchase"}
CityCommandResults = {PLOTS = "plots"}

CityManager = {
    GetOperationTargets = function(city, op, params)
        if op ~= CityOperationTypes.BUILD then return {} end
        local dtype = nil
        if type(params) == "table" then
            dtype = districtTypeByHash[params[CityOperationTypes.PARAM_DISTRICT_TYPE]]
        end
        local list = {}
        if dtype ~= nil and city.data.targets ~= nil and city.data.targets[dtype] ~= nil then
            for _, id in ipairs(city.data.targets[dtype]) do list[#list + 1] = id end
        end
        return {[CityOperationResults.PLOTS] = list}
    end,
    GetCommandTargets = function(city, cmd, params)
        if cmd ~= CityCommandTypes.PURCHASE then return {} end
        local list = {}
        if city.data.purchase_targets ~= nil then
            for _, id in ipairs(city.data.purchase_targets) do list[#list + 1] = id end
        end
        return {[CityCommandResults.PLOTS] = list}
    end,
}
'''


def base_scenario() -> dict:
    return {
        "turn": 42,
        "player": 0,
        "locale": {"LOC_CITY_NAME_ROME": "Rome"},
        "yields": [
            {"type": "YIELD_FOOD", "index": 0},
            {"type": "YIELD_PRODUCTION", "index": 1},
            {"type": "YIELD_GOLD", "index": 2},
            {"type": "YIELD_SCIENCE", "index": 3},
            {"type": "YIELD_CULTURE", "index": 4},
            {"type": "YIELD_FAITH", "index": 5},
        ],
        "districts": [
            {"type": "DISTRICT_CAMPUS", "index": 5, "hash": 105, "cost": 54},
            {"type": "DISTRICT_HARBOR", "index": 6, "hash": 106, "cost": 54},
            {"type": "DISTRICT_COMMERCIAL_HUB", "index": 7, "hash": 107, "cost": 54},
            {"type": "DISTRICT_NEIGHBORHOOD", "index": 8, "hash": 108, "cost": 54, "one_per_city": False},
            {"type": "DISTRICT_INDUSTRIAL_ZONE", "index": 9, "hash": 109, "cost": 54},
            {"type": "DISTRICT_HANSA", "index": 10, "hash": 110, "cost": 27},
            {"type": "DISTRICT_CITY_CENTER", "index": 1, "hash": 101, "cost": 0, "requires_placement": False},
        ],
        "replaces": [{"unique": "DISTRICT_HANSA", "base": "DISTRICT_INDUSTRIAL_ZONE"}],
        "techs": [],
        "civics": [],
        "district_adjacencies": [],
        "yield_changes": [],
        "terrains": ["TERRAIN_GRASS", "TERRAIN_COAST", "TERRAIN_DESERT"],
        "features": ["FEATURE_FOREST", "FEATURE_REEF"],
        "improvements": ["IMPROVEMENT_MINE", "IMPROVEMENT_FARM"],
        "resources": [
            {"name": "RESOURCE_IRON", "hash": 301, "visible": True},
            {"name": "RESOURCE_FISH", "hash": 302, "visible": False},
        ],
        "cities": [
            {
                "id": 1,
                "name": "LOC_CITY_NAME_ROME",
                "x": 5,
                "y": 5,
                "owner": 0,
                "producible": {},
                "targets": {},
                "purchase_targets": [],
                "production_cost": {},
                "gold_purchase": {},
                "faith_purchase": {},
            }
        ],
        "plots": [],
        "adjacency": {},
        "tooltips": {},
        "visibility": {},
    }


def make_plot(plot_id: int, x: int, y: int, **extra) -> dict:
    plot = {
        "id": plot_id,
        "x": x,
        "y": y,
        "owner": 0,
        "water": False,
        "lake": False,
        "river": False,
        "coastal_land": False,
        "hills": False,
        "terrain_idx": 0,
        "feature_idx": -1,
        "resource_idx": -1,
        "improvement_idx": -1,
        "district_idx": -1,
        "tile_yields": {"0": 2, "1": 1, "2": 0, "3": 0, "4": 0, "5": 0},
        "adjacent_ids": [],
        "purchase_cost": 0,
    }
    plot.update(extra)
    return plot


class LuaFixtureApi:
    """Fake resident API whose lua() executes the real query in lupa.lua53."""

    def __init__(self, scenario: dict):
        if LuaRuntime is None:
            raise RuntimeError("lupa.lua53 not available")
        self.scenario = scenario
        self.runtime = LuaRuntime(unpack_returned_tuples=True)
        self.runtime.globals().SCENARIO = self.runtime.table_from(scenario, recursive=True)
        self.runtime.execute(FIXTURE_LUA)
        self.calls: list[str] = []
        self.state = {
            "phase": "PLAYER_TURN",
            "turn": scenario.get("turn", 42),
            "player": scenario.get("player", 0),
            "boot": "fixture-boot",
            "run": None,
            "gameSeed": 123,
            "mapSeed": 456,
            "leader": "LEADER_TRAJAN",
            "ruleset": "RULESET_STANDARD",
        }

    def session(self) -> dict:
        return dict(self.state)

    def lua(self, code: str, state: str = "InGame") -> list[str]:
        assert state == "InGame"
        self.calls.append(code)
        globals_ = self.runtime.globals()
        globals_.PRINTED = self.runtime.table()
        self.runtime.execute(code)
        return [str(v) for v in globals_.PRINTED.values()]

    def counter(self, kind: str, key: str) -> int:
        table = self.runtime.globals().CALLS[kind]
        value = table[key]
        return int(value) if value is not None else 0


def run_plan(scenario: dict, requests: list[dict], reserved=None):
    api = LuaFixtureApi(scenario)
    result = districts.district_plan(api, requests, reserved)
    return api, result


# ---------------------------------------------------------------------------
# Pure synthetic observation helpers (no Lua needed)
# ---------------------------------------------------------------------------

def make_candidate(x: int, y: int, total: int, *, plot_index: int = None, **extra) -> dict:
    current = {key: 0 for key in districts.YIELD_KEYS}
    # put the whole total onto the first yield for simple arithmetic; tests
    # that care about specific yields override current_yields explicitly.
    if total:
        current["science"] = total
    candidate = {
        "x": x,
        "y": y,
        "plot_index": plot_index if plot_index is not None else x * 1000 + y,
        "source": "engine_placeable",
        "visible": True,
        "owner": 0,
        "is_water": False,
        "is_lake": False,
        "is_river": False,
        "is_coastal_land": False,
        "is_hills": False,
        "terrain": "TERRAIN_GRASS",
        "feature": None,
        "resource": None,
        "resource_visible": None,
        "improvement": None,
        "district": None,
        "tile_yields": {key: 0 for key in districts.YIELD_KEYS},
        "tile_purchase_cost": 0,
        "current_yields": current,
        "current_total_yield": total,
        "current_total_complete": True,
        "adjacency_mode": "yield_loop",
        "tooltips": {},
        "special_tooltip": None,
        "neighbors": [],
        "neighbors_complete": True,
        "adjacent_districts": [],
        "adjacent_district_count": 0,
        "unknowns": [],
    }
    candidate.update(extra)
    return candidate


def make_observation(
    index: int,
    city_id: int,
    district_type: str,
    candidates: list[dict],
    *,
    rules: list[dict] = None,
    **extra,
) -> dict:
    observation = {
        "request_index": index,
        "city_id": city_id,
        "city_name": f"City{city_id}",
        "city_x": 0,
        "city_y": 0,
        "requested_district_type": district_type,
        "district_type": district_type,
        "district_index": 1,
        "resolved_unique": False,
        "replaces": None,
        "one_per_city": True,
        "requires_placement": True,
        "can_produce": True,
        "production_cost": 54,
        "gold_purchase_cost": 270,
        "faith_purchase_cost": None,
        "status": "ok",
        "targets_total": len(candidates),
        "hidden_targets_excluded": 0,
        "candidates": candidates,
        "candidates_before_reserved": len(candidates),
        "rules": rules or [],
        "rules_total": len(rules or []),
        "rules_considered": len(rules or []),
        "unknowns": [],
    }
    observation.update(extra)
    return observation


def make_plan_from_observations(observations: list[dict], reserved=None) -> dict:
    normalized = districts._validate_requests(
        [{"city_id": o["city_id"], "district_type": o["requested_district_type"]} for o in observations]
    )
    reserved_norm = districts._validate_reserved(reserved)
    captured = {
        "game": {"player": 0},
        "turn": 42,
        "phase": "PLAYER_TURN",
        "turn_check": "session_and_probe",
        "requests": [dict(o) for o in observations],
    }
    return districts._assemble_result(captured, normalized, reserved_norm)


class ValidationTests(unittest.TestCase):
    def test_invalid_requests_rejected_before_api(self):
        api = Mock()
        bad_requests = [
            None,
            {},
            [],
            "DISTRICT_CAMPUS",
            tuple({"city_id": i, "district_type": "DISTRICT_CAMPUS"} for i in range(7)),
            [None],
            [{"city_id": 1}],
            [{"city_id": 1, "district_type": "DISTRICT_CAMPUS", "extra": 1}],
            [{"city_id": True, "district_type": "DISTRICT_CAMPUS"}],
            [{"city_id": 1.0, "district_type": "DISTRICT_CAMPUS"}],
            [{"city_id": "1", "district_type": "DISTRICT_CAMPUS"}],
            [{"city_id": -1, "district_type": "DISTRICT_CAMPUS"}],
            [{"city_id": 2 ** 31, "district_type": "DISTRICT_CAMPUS"}],
            [{"city_id": 1, "district_type": "district_campus"}],
            [{"city_id": 1, "district_type": "DISTRICT CAMPUS"}],
            [{"city_id": 1, "district_type": 'DISTRICT_CAMPUS"; os.execute("x")'}],
            [{"city_id": 1, "district_type": ""}],
            [{"city_id": 1, "district_type": 123}],
        ]
        for bad in bad_requests:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    districts.district_plan(api, bad)
        self.assertEqual(api.mock_calls, [])

    def test_invalid_reserved_rejected_before_api(self):
        api = Mock()
        good_request = [{"city_id": 1, "district_type": "DISTRICT_CAMPUS"}]
        bad_reserved = [
            "x",
            [None],
            [{"x": 1}],
            [{"x": 1, "y": 2, "z": 3}],
            [{"x": True, "y": 2}],
            [{"x": 1.0, "y": 2}],
            [{"x": -1, "y": 2}],
            [{"x": 1, "y": "2"}],
            [{"x": 2 ** 31, "y": 2}],
        ]
        for bad in bad_reserved:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    districts.district_plan(api, good_request, bad)
        self.assertEqual(api.mock_calls, [])

    def test_accepts_boundaries_and_deduplicates_reserved(self):
        obs = make_observation(0, 0, "DISTRICT_CAMPUS", [make_candidate(1, 2, 3)])
        result = make_plan_from_observations(
            [obs], reserved=[{"x": 9, "y": 9}, {"x": 9, "y": 9}]
        )
        self.assertEqual(len(result["reserved"]), 1)
        self.assertTrue(result["feasible"])


class LuaContractTests(unittest.TestCase):
    def test_query_static_tokens_and_no_write_tokens(self):
        query = districts._build_query(123, "DISTRICT_ACROPOLIS")
        self.assertIn("local __cityId = 123", query)
        self.assertIn('local __wantType = "DISTRICT_ACROPOLIS"', query)
        for token in (
            "GameInfo.Districts()",
            "GameInfo.DistrictReplaces()",
            "CityManager.GetOperationTargets",
            "CityOperationResults.PLOTS",
            "CanHaveDistrict",
            "PlayersVisibility[me]",
            "IsVisible",
            "GetAdjacencyYield",
            "GetAdjacencyBonusTooltip",
            "OnePerCity",
            "YIELD_FOOD",
            "YIELD_FAITH",
            "GetProductionCost",
            "GetPlotPurchaseCost",
            "GetPurchaseCost",
            "District_Adjacencies",
            "Adjacency_YieldChanges",
            "HasTech",
            "HasCivic",
        ):
            self.assertIn(token, query)
        # no write/command/escalation primitives in our query
        for forbidden in (
            "RequestOperation",
            "RequestCommand",
            "FinishMoves",
            "RemoveAt",
            "SetDamage",
            "GameCore_Tuner",
            "GameConfiguration",
            "loadstring",
            "dofile",
            "require(",
            "io.",
            "os.",
        ):
            self.assertNotIn(forbidden, query)
        self.assertNotRegex(query, r"Players\s*\[\s*[^m]")
        # It reads IsWater for information but never filters on it.
        self.assertRegex(query, r"put\([^\n]*IsWater\(\)")
        self.assertNotIn("if __plot:IsWater", query)
        self.assertIn("__CITY_ID__", districts._QUERY_TEMPLATE)
        self.assertIn("__DISTRICT_TYPE__", districts._QUERY_TEMPLATE)

    def test_query_passes_luacheck(self):
        if luacheck_min is None:
            self.skipTest("luacheck_min unavailable")
        code = _BASE + districts._build_query(1, "DISTRICT_CAMPUS")
        report = luacheck_min.check(Mock(read_text=Mock(return_value=code)))
        self.assertEqual(report, [])


@unittest.skipUnless(LuaRuntime is not None, "lupa.lua53 unavailable")
class LuaDynamicTests(unittest.TestCase):
    def test_campus_positive_reads_adjacency_and_tooltip(self):
        scenario = base_scenario()
        scenario["districts"][0]["one_per_city"] = True
        scenario["adjacency"] = {
            "5": {"0": 0, "1": 0, "2": 0, "3": 2, "4": 0, "5": 0},
        }
        scenario["tooltips"] = {
            "5": {
                "3": {
                    "text": "+2 Science from adjacent Mountains.",
                    "required": "Requires adjacent Mountains",
                }
            }
        }
        scenario["cities"][0].update(
            {
                "targets": {"DISTRICT_CAMPUS": [101, 102]},
                "production_cost": {"DISTRICT_CAMPUS": 54},
                "gold_purchase": {"DISTRICT_CAMPUS": 270},
            }
        )
        scenario["plots"] = [
            make_plot(
                101,
                6,
                5,
                hills=True,
                river=True,
                adjacent_ids=[102],
                tile_yields={"0": 1, "1": 3, "2": 0, "3": 0, "4": 0, "5": 0},
                feature_idx=0,
            ),
            make_plot(102, 7, 5, owner=-1, purchase_cost=60, adjacent_ids=[101]),
        ]
        scenario["features"] = ["FEATURE_FOREST"]
        api, result = run_plan(scenario, [{"city_id": 1, "district_type": "DISTRICT_CAMPUS"}])

        self.assertTrue(result["ok"])
        self.assertTrue(result["feasible"])
        self.assertEqual(result["source"], "InGame")
        self.assertTrue(result["read_only"])
        self.assertEqual(result["turn_check"], "session_and_probe")
        self.assertEqual(result["turn"], 42)
        request = result["requests"][0]
        self.assertEqual(request["status"], "ok")
        self.assertEqual(request["district_type"], "DISTRICT_CAMPUS")
        self.assertEqual(request["production_cost"], 54)
        self.assertEqual(request["gold_purchase_cost"], 270)
        self.assertEqual(request["candidate_count"], 2)
        self.assertEqual(request["hidden_targets_excluded"], 0)

        first = request["candidates"][0]
        self.assertEqual((first["x"], first["y"]), (6, 5))
        self.assertEqual(first["current_total_yield"], 2)
        self.assertEqual(first["current_yields"]["science"], 2)
        self.assertEqual(first["current_yields"]["food"], 0)
        self.assertTrue(first["current_total_complete"])
        self.assertEqual(first["tooltips"]["science"]["text"], "+2 Science from adjacent Mountains.")
        self.assertEqual(first["tooltips"]["science"]["required"], "Requires adjacent Mountains")
        self.assertEqual(first["tile_yields"]["food"], 1)
        self.assertEqual(first["tile_yields"]["production"], 3)
        self.assertTrue(first["is_hills"])
        self.assertTrue(first["is_river"])
        self.assertEqual(first["feature"], "FEATURE_FOREST")
        self.assertEqual(first["terrain"], "TERRAIN_GRASS")
        self.assertEqual(first["tile_purchase_cost"], 0)
        # second candidate is unowned and requires purchase
        second = request["candidates"][1]
        self.assertEqual(second["source"], "engine_placeable")
        self.assertEqual(second["owner"], -1)
        self.assertEqual(second["tile_purchase_cost"], 60)

        # The query did call GetAdjacencyYield for yields 0..5 and tooltip only for positive yield 3
        for yi in range(6):
            self.assertEqual(api.counter("adj", f"5:{yi}"), 2)
        self.assertEqual(api.counter("tip", "5:3"), 2)
        for yi in (0, 1, 2, 4, 5):
            self.assertEqual(api.counter("tip", f"5:{yi}"), 0)

        plan = result["plans"][0]
        self.assertEqual(plan["measured_current"]["total"], 2)
        self.assertEqual(plan["measured_current"]["by_yield"]["science"], 2)
        self.assertEqual(plan["development_cost"]["production_total"], 54)
        self.assertEqual(plan["hypothetical_future_mutual"]["total"], 0)
        self.assertFalse(plan["hypothetical_future_mutual"]["measured"])
        self.assertTrue(plan["hypothetical_future_mutual"]["hypothesis"])

    def test_water_targets_and_purchase_targets_visibility_and_reserved(self):
        scenario = base_scenario()
        scenario["districts"][1].update({"type": "DISTRICT_HARBOR", "index": 6, "hash": 106})
        scenario["cities"][0].update(
            {
                "producible": {"DISTRICT_HARBOR": True},
                "targets": {"DISTRICT_HARBOR": [201, 202]},
                "purchase_targets": [203, 204],
                "production_cost": {"DISTRICT_HARBOR": 54},
                "gold_purchase": {"DISTRICT_HARBOR": 270},
            }
        )
        scenario["plots"] = [
            make_plot(201, 6, 5, water=True, terrain_idx=1, coastal_land=True, adjacent_ids=[203]),
            make_plot(202, 7, 5, owner=0),  # hidden by visibility below
            make_plot(203, 8, 5, owner=-1, water=True, terrain_idx=1, purchase_cost=75, adjacent_ids=[201]),
            make_plot(204, 9, 5, owner=-1, can_have_district=False, purchase_cost=90),
        ]
        scenario["visibility"] = {"7,5": False}
        scenario["adjacency"] = {"6": {"0": 0, "1": 0, "2": 1, "3": 0, "4": 0, "5": 0}}
        scenario["tooltips"] = {"6": {"2": {"text": "+1 Gold from adjacent City Center.", "required": ""}}}
        api, result = run_plan(
            scenario,
            [{"city_id": 1, "district_type": "DISTRICT_HARBOR"}],
            reserved=[{"x": 6, "y": 5}],
        )
        request = result["requests"][0]
        self.assertEqual(request["status"], "ok")
        self.assertEqual(request["hidden_targets_excluded"], 1)
        self.assertEqual(request["reserved_candidates_excluded"], 1)
        self.assertEqual(request["candidate_count"], 1)
        cand = request["candidates"][0]
        self.assertEqual((cand["x"], cand["y"]), (8, 5))
        self.assertEqual(cand["source"], "purchasable")
        self.assertTrue(cand["is_water"])
        self.assertEqual(cand["tile_purchase_cost"], 75)
        self.assertEqual(cand["owner"], -1)
        self.assertEqual(cand["current_yields"]["gold"], 1)
        # The hidden target must not have its adjacency data returned.
        self.assertEqual(request["candidates_total"], 1)
        # reserved removed the first, hidden removed second, invalid purchase filtered, one remains
        self.assertFalse(any(c["x"] == 9 and c["y"] == 5 for c in request["candidates"]))

    def test_special_one_per_city_false_uses_tooltip_zero_only(self):
        scenario = base_scenario()
        scenario["cities"][0]["targets"] = {"DISTRICT_NEIGHBORHOOD": [301]}
        scenario["plots"] = [make_plot(301, 6, 5)]
        scenario["tooltips"] = {"8": {"0": {"text": "Housing +4", "required": "Needs Appeal"}}}
        api, result = run_plan(scenario, [{"city_id": 1, "district_type": "DISTRICT_NEIGHBORHOOD"}])
        cand = result["requests"][0]["candidates"][0]
        self.assertEqual(cand["adjacency_mode"], "tooltip_zero")
        self.assertEqual(cand["special_tooltip"]["text"], "Housing +4")
        self.assertEqual(cand["special_tooltip"]["required"], "Needs Appeal")
        self.assertEqual(cand["current_total_yield"], 0)
        self.assertTrue(cand["current_total_complete"])
        self.assertEqual(api.counter("tip", "8:0"), 1)
        # yield_loop yields 1..5 were not read for this special district
        for yi in range(1, 6):
            self.assertEqual(api.counter("adj", f"8:{yi}"), 0)
            self.assertEqual(api.counter("tip", f"8:{yi}"), 0)

    def test_unique_replacement_fallback_and_direct_unique(self):
        scenario = base_scenario()
        scenario["cities"][0].update(
            {
                "producible": {
                    "DISTRICT_INDUSTRIAL_ZONE": False,
                    "DISTRICT_HANSA": True,
                },
                "targets": {"DISTRICT_HANSA": [401]},
                "production_cost": {"DISTRICT_HANSA": 27},
            }
        )
        scenario["plots"] = [make_plot(401, 6, 5)]
        scenario["adjacency"] = {"10": {"0": 0, "1": 0, "2": 0, "3": 0, "4": 0, "5": 0}}
        api, result = run_plan(scenario, [{"city_id": 1, "district_type": "DISTRICT_INDUSTRIAL_ZONE"}])
        request = result["requests"][0]
        self.assertEqual(request["status"], "ok")
        self.assertEqual(request["requested_district_type"], "DISTRICT_INDUSTRIAL_ZONE")
        self.assertEqual(request["district_type"], "DISTRICT_HANSA")
        self.assertTrue(request["resolved_unique"])
        self.assertEqual(request["replaces"], "DISTRICT_INDUSTRIAL_ZONE")
        self.assertEqual(request["district_index"], 10)
        self.assertEqual(request["production_cost"], 27)
        self.assertEqual(request["candidate_count"], 1)
        self.assertEqual(api.counter("adj", "10:0"), 1)

        api2, result2 = run_plan(
            scenario, [{"city_id": 1, "district_type": "DISTRICT_HANSA"}]
        )
        req2 = result2["requests"][0]
        self.assertEqual(req2["district_type"], "DISTRICT_HANSA")
        self.assertFalse(req2["resolved_unique"])
        self.assertEqual(req2["replaces"], "DISTRICT_INDUSTRIAL_ZONE")

    def test_statuses_city_district_not_producible_no_targets_requires_placement(self):
        scenario = base_scenario()
        scenario["cities"][0].update(
            {
                "producible": {"DISTRICT_HARBOR": False},
                "targets": {},
            }
        )
        scenario["plots"] = [make_plot(501, 6, 5)]
        # city not found
        _, res = run_plan(scenario, [{"city_id": 999, "district_type": "DISTRICT_CAMPUS"}])
        self.assertEqual(res["requests"][0]["status"], "city_not_found")
        self.assertFalse(res["feasible"])
        self.assertFalse(res["ok"])
        # district not found
        _, res = run_plan(scenario, [{"city_id": 1, "district_type": "DISTRICT_NOPE"}])
        self.assertEqual(res["requests"][0]["status"], "district_not_found")
        # not producible (and no unique replacement)
        scenario["cities"][0]["producible"]["DISTRICT_INDUSTRIAL_ZONE"] = False
        _, res = run_plan(scenario, [{"city_id": 1, "district_type": "DISTRICT_INDUSTRIAL_ZONE"}])
        self.assertEqual(res["requests"][0]["status"], "not_producible")
        self.assertIs(res["requests"][0]["can_produce"], False)
        # no engine targets
        _, res = run_plan(scenario, [{"city_id": 1, "district_type": "DISTRICT_CAMPUS"}])
        self.assertEqual(res["requests"][0]["status"], "no_engine_targets")
        # district requiring no placement
        _, res = run_plan(scenario, [{"city_id": 1, "district_type": "DISTRICT_CITY_CENTER"}])
        self.assertEqual(res["requests"][0]["status"], "requires_no_placement")
        # all targets hidden
        scenario["cities"][0]["targets"] = {"DISTRICT_CAMPUS": [501]}
        scenario["visibility"] = {"6,5": False}
        _, res = run_plan(scenario, [{"city_id": 1, "district_type": "DISTRICT_CAMPUS"}])
        self.assertEqual(res["requests"][0]["status"], "no_visible_candidates")
        self.assertEqual(res["requests"][0]["hidden_targets_excluded"], 1)

    def test_rule_preconditions_and_zero_negative_values(self):
        scenario = base_scenario()
        scenario["cities"][0]["targets"] = {"DISTRICT_CAMPUS": [601]}
        scenario["plots"] = [make_plot(601, 6, 5)]
        scenario["techs"] = [
            {"name": "TECH_WRITING", "index": 11, "researched": True},
            {"name": "TECH_SCIENTIFIC_THEORY", "index": 12, "researched": False},
        ]
        scenario["civics"] = [
            {"name": "CIVIC_EXPLORATION", "index": 21, "researched": True},
        ]
        scenario["district_adjacencies"] = [
            {"district": "DISTRICT_CAMPUS", "yield_change_id": "RuleTechOk"},
            {"district": "DISTRICT_CAMPUS", "yield_change_id": "RuleTechMissing"},
            {"district": "DISTRICT_CAMPUS", "yield_change_id": "RuleObsolete"},
            {"district": "DISTRICT_CAMPUS", "yield_change_id": "RuleUnknown"},
            {"district": "DISTRICT_CAMPUS", "yield_change_id": "RuleSelf"},
            {"district": "DISTRICT_CAMPUS", "yield_change_id": "RuleOther"},
        ]
        scenario["yield_changes"] = [
            {
                "id": "RuleTechOk", "yield_type": "YIELD_SCIENCE", "yield_change": 1,
                "tiles_required": 1, "adjacent_district": "DISTRICT_MOUNTAIN",
                "prereq_tech": "TECH_WRITING",
            },
            {
                "id": "RuleTechMissing", "yield_type": "YIELD_SCIENCE", "yield_change": 1,
                "tiles_required": 1, "adjacent_district": "DISTRICT_MOUNTAIN",
                "prereq_tech": "TECH_SCIENTIFIC_THEORY",
            },
            {
                "id": "RuleObsolete", "yield_type": "YIELD_SCIENCE", "yield_change": 1,
                "tiles_required": 1, "adjacent_district": "DISTRICT_MOUNTAIN",
                "obsolete_civic": "CIVIC_EXPLORATION",
            },
            {
                "id": "RuleUnknown", "yield_type": "YIELD_SCIENCE", "yield_change": 1,
                "tiles_required": 1, "adjacent_district": "DISTRICT_MOUNTAIN",
                "prereq_tech": "TECH_NOT_IN_GAMEINFO",
            },
            {
                "id": "RuleSelf", "yield_type": "YIELD_SCIENCE", "yield_change": 4,
                "tiles_required": 1, "self": True,
            },
            {
                "id": "RuleOther", "yield_type": "YIELD_SCIENCE", "yield_change": 1,
                "tiles_required": 2, "other_district_adjacent": True,
            },
        ]
        _, result = run_plan(scenario, [{"city_id": 1, "district_type": "DISTRICT_CAMPUS"}])
        req = result["requests"][0]
        rules = {r["id"]: r for r in req["rules"]}
        self.assertTrue(rules["RuleTechOk"]["active"])
        self.assertTrue(rules["RuleTechOk"]["known"])
        self.assertFalse(rules["RuleTechMissing"]["active"])
        self.assertTrue(rules["RuleTechMissing"]["known"])
        self.assertFalse(rules["RuleObsolete"]["active"])
        self.assertTrue(rules["RuleUnknown"]["known"] is False)
        self.assertTrue(rules["RuleUnknown"]["active"])  # active stays unknown, known=false
        self.assertNotIn("RuleSelf", rules)  # self-only rule is not a neighbour rule
        self.assertTrue(rules["RuleOther"]["other_district_adjacent"])
        self.assertEqual(req["rules_total"], 6)

    def test_adjacency_and_tooltip_errors_become_unknown_not_crash(self):
        scenario = base_scenario()
        scenario["cities"][0]["targets"] = {"DISTRICT_CAMPUS": [701]}
        scenario["plots"] = [make_plot(701, 6, 5)]
        scenario["adjacency"] = {"5": {"3": 2}}
        scenario["tooltip_error"] = True
        _, result = run_plan(scenario, [{"city_id": 1, "district_type": "DISTRICT_CAMPUS"}])
        cand = result["requests"][0]["candidates"][0]
        self.assertEqual(cand["current_yields"]["science"], 2)
        self.assertEqual(cand["current_total_yield"], 2)
        self.assertIn("adjacency_tooltip_unavailable:science", cand["unknowns"])
        self.assertTrue(cand["current_total_complete"])
        # adjacency nil for one yield -> unknown amount, incomplete current total
        scenario2 = base_scenario()
        scenario2["cities"][0]["targets"] = {"DISTRICT_CAMPUS": [702]}
        scenario2["plots"] = [make_plot(702, 6, 5)]
        scenario2["adjacency"] = {"5": {"3": 2}}
        scenario2["adjacency_nil"] = {"3": True}
        _, result2 = run_plan(scenario2, [{"city_id": 1, "district_type": "DISTRICT_CAMPUS"}])
        cand2 = result2["requests"][0]["candidates"][0]
        self.assertIsNone(cand2["current_yields"]["science"])
        self.assertFalse(cand2["current_total_complete"])
        self.assertIn("adjacency_yield_unavailable:science", cand2["unknowns"])
        self.assertIn("measured_current_incomplete", result2["plans"][0]["unknowns"])


class PurePlannerTests(unittest.TestCase):
    def test_combination_excludes_tile_conflicts_and_reserved(self):
        req0 = make_observation(
            0,
            1,
            "DISTRICT_CAMPUS",
            [make_candidate(1, 1, 4, plot_index=11), make_candidate(2, 2, 3, plot_index=12)],
        )
        req1 = make_observation(
            1,
            2,
            "DISTRICT_HARBOR",
            [make_candidate(1, 1, 4, plot_index=21), make_candidate(1, 2, 2, plot_index=22)],
        )
        result = make_plan_from_observations([req0, req1])
        self.assertTrue(result["feasible"])
        best = result["plans"][0]
        # B(2,2)=3 + C(1,1)=4 = 7 is optimal; A+C conflicts
        self.assertEqual(best["measured_current"]["total"], 7)
        self.assertEqual(
            [(a["x"], a["y"]) for a in best["assignments"]], [(2, 2), (1, 1)]
        )
        self.assertEqual(len({(a["x"], a["y"]) for a in best["assignments"]}), 2)

        # Reserve C: now best is B+D = 3+2 = 5 (A is reserved too)
        reserved = [{"x": 1, "y": 1}]
        result2 = make_plan_from_observations([req0, req1], reserved=reserved)
        best2 = result2["plans"][0]
        self.assertEqual(best2["measured_current"]["total"], 5)
        self.assertEqual(
            [(a["x"], a["y"]) for a in best2["assignments"]], [(2, 2), (1, 2)]
        )
        self.assertEqual(result2["requests"][0]["reserved_candidates_excluded"], 1)
        self.assertEqual(result2["requests"][1]["reserved_candidates_excluded"], 1)

    def test_can_produce_unknown_is_not_actionable(self):
        scenario = base_scenario()
        scenario["cities"][0]["targets"] = {"DISTRICT_CAMPUS": [801]}
        scenario["plots"] = [make_plot(801, 6, 5)]
        scenario["can_produce_unknown"] = True
        _, result = run_plan(scenario, [{"city_id": 1, "district_type": "DISTRICT_CAMPUS"}])
        request = result["requests"][0]
        self.assertEqual(request["status"], "can_produce_unknown")
        self.assertIsNone(request["can_produce"])
        self.assertEqual(request["candidates"], [])
        self.assertFalse(result["feasible"])
        self.assertFalse(result["ok"])
        self.assertEqual(result["search"]["strategy"], "infeasible")
        self.assertEqual(result["search"]["infeasible_requests"], [0])

    def test_resource_visibility_and_hidden_neighbour_are_not_leaked(self):
        scenario = base_scenario()
        scenario["cities"][0]["targets"] = {"DISTRICT_CAMPUS": [811, 812]}
        scenario["plots"] = [
            make_plot(811, 6, 5, resource_idx=0, adjacent_ids=[812]),
            make_plot(812, 7, 5, adjacent_ids=[811]),
        ]
        # resource 1 (FISH) is hidden; plot 811 has resource_idx 0 (IRON, visible)
        scenario["resources"][0]["visible"] = True
        scenario["resources"][1]["visible"] = False
        scenario["visibility"] = {"7,5": False}
        _, result = run_plan(scenario, [{"city_id": 1, "district_type": "DISTRICT_CAMPUS"}])
        request = result["requests"][0]
        # 812 hidden -> only 811 candidate
        self.assertEqual(request["candidate_count"], 1)
        cand = request["candidates"][0]
        self.assertEqual(cand["resource"], "RESOURCE_IRON")
        self.assertTrue(cand["resource_visible"])
        # 811's neighbour 812 is hidden -> live district baseline unknown
        self.assertFalse(cand["neighbors_complete"])
        self.assertIsNone(cand["adjacent_district_count"])
        self.assertIn("neighbors_unavailable", cand["unknowns"])
        # hidden candidate 812 itself never appears
        self.assertTrue(all(c["x"] != 7 for c in request["candidates"]))

    def test_all_candidates_reserved_status(self):
        req0 = make_observation(0, 1, "DISTRICT_CAMPUS", [make_candidate(1, 1, 4)])
        result = make_plan_from_observations([req0], reserved=[{"x": 1, "y": 1}])
        self.assertEqual(result["requests"][0]["status"], "all_candidates_reserved")
        self.assertFalse(result["feasible"])
        self.assertFalse(result["ok"])

    def test_candidate_trimming_and_summary(self):
        candidates = [make_candidate(i, 1, 100 - i, plot_index=i) for i in range(30)]
        req0 = make_observation(0, 1, "DISTRICT_CAMPUS", candidates)
        result = make_plan_from_observations([req0])
        req = result["requests"][0]
        self.assertEqual(req["candidates_total"], 30)
        self.assertEqual(req["candidate_count"], districts.MAX_CANDIDATES_PER_REQUEST)
        self.assertEqual(req["candidates_omitted"], 30 - districts.MAX_CANDIDATES_PER_REQUEST)
        self.assertEqual([c["x"] for c in req["candidates"]], list(range(30))[:20])
        self.assertEqual(result["search"]["candidates_used_per_request"], [10])

    def test_future_mutual_adjacency_explicit_and_other_rules(self):
        # Commercial Hub (req 0) gets +2 Gold from adjacent Harbor; Harbor
        # (req 1) gets +1 Gold per 2 adjacent districts; it already has one
        # adjacent district (City Center), so adding the Commercial Hub yields
        # floor((1+1)/2) - floor(1/2) = +1 Gold.
        req0 = make_observation(
            0,
            1,
            "DISTRICT_COMMERCIAL_HUB",
            [
                make_candidate(
                    2,
                    2,
                    3,
                    neighbors=[{"x": 1, "y": 1}],
                    adjacent_district_count=1,
                    adjacent_districts=[{"x": 1, "y": 1, "type": "DISTRICT_CITY_CENTER", "replaces": None}],
                )
            ],
            rules=[
                {
                    "id": "Harbor_Gold", "yield": "gold", "yield_change": 2,
                    "tiles_required": 1, "adjacent_district": "DISTRICT_HARBOR",
                    "other_district_adjacent": False, "self": False,
                    "active": True, "known": True,
                }
            ],
        )
        req1 = make_observation(
            1,
            2,
            "DISTRICT_HARBOR",
            [
                make_candidate(
                    1,
                    1,
                    1,
                    neighbors=[{"x": 2, "y": 2}],
                    adjacent_district_count=1,
                    adjacent_districts=[{"x": 0, "y": 1, "type": "DISTRICT_CITY_CENTER", "replaces": None}],
                )
            ],
            rules=[
                {
                    "id": "District_Gold", "yield": "gold", "yield_change": 1,
                    "tiles_required": 2, "adjacent_district": None,
                    "other_district_adjacent": True, "self": False,
                    "active": True, "known": True,
                }
            ],
        )
        result = make_plan_from_observations([req0, req1])
        plan = result["plans"][0]
        future = plan["hypothetical_future_mutual"]
        self.assertFalse(future["measured"])
        self.assertTrue(future["hypothesis"])
        self.assertEqual(future["by_yield"]["gold"], 3)
        self.assertEqual(future["total"], 3)
        self.assertEqual(plan["measured_current"]["total"], 4)
        # separate measurements: per-target increments are 2 and 1
        assignments = plan["assignments"]
        self.assertEqual(assignments[0]["hypothetical_mutual_increment"]["gold"], 2)
        self.assertEqual(assignments[1]["hypothetical_mutual_increment"]["gold"], 1)
        self.assertEqual(assignments[1]["hypothetical_mutual_sources"][0]["basis"], "OtherDistrictAdjacent")
        self.assertEqual(assignments[1]["hypothetical_mutual_sources"][0]["from_request_indices"], [0])

    def test_future_uses_replacements_and_parity_and_ignores_inactive_unknown(self):
        # Req 0 is Germany's Hansa (replaces Industrial Zone); req 1 is a
        # Commercial Hub whose explicit rule names DISTRICT_COMMERCIAL_HUB.
        # Req 0 has TilesRequired=2 OtherDistrictAdjacent with existing 0 ->
        # adding 1 yields floor(1/2)=0.  Inactive and unknown rules do not
        # contribute and unknown is listed as unmodeled.
        req0 = make_observation(
            0,
            1,
            "DISTRICT_HANSA",
            [make_candidate(2, 2, 0, neighbors=[{"x": 1, "y": 1}], adjacent_district_count=0)],
            rules=[
                {
                    "id": "HansaOther", "yield": "production", "yield_change": 1,
                    "tiles_required": 2, "adjacent_district": None,
                    "other_district_adjacent": True, "self": False,
                    "active": True, "known": True,
                },
                {
                    "id": "InactiveRule", "yield": "production", "yield_change": 5,
                    "tiles_required": 1, "adjacent_district": "DISTRICT_COMMERCIAL_HUB",
                    "other_district_adjacent": False, "self": False,
                    "active": False, "known": True,
                },
                {
                    "id": "UnknownRule", "yield": "production", "yield_change": 5,
                    "tiles_required": 1, "adjacent_district": "DISTRICT_COMMERCIAL_HUB",
                    "other_district_adjacent": False, "self": False,
                    "active": True, "known": False,
                },
            ],
            replaces="DISTRICT_INDUSTRIAL_ZONE",
        )
        req1 = make_observation(
            1,
            2,
            "DISTRICT_COMMERCIAL_HUB",
            [make_candidate(1, 1, 2, neighbors=[{"x": 2, "y": 2}], adjacent_district_count=2)],
            rules=[
                {
                    "id": "HansaProd", "yield": "production", "yield_change": 2,
                    "tiles_required": 1, "adjacent_district": "DISTRICT_INDUSTRIAL_ZONE",
                    "other_district_adjacent": False, "self": False,
                    "active": True, "known": True,
                }
            ],
        )
        result = make_plan_from_observations([req0, req1])
        plan = result["plans"][0]
        future = plan["hypothetical_future_mutual"]
        self.assertEqual(future["total"], 2)
        self.assertEqual(future["by_yield"]["production"], 2)
        self.assertEqual(plan["assignments"][0]["hypothetical_mutual_total"], 0)
        self.assertEqual(plan["assignments"][1]["hypothetical_mutual_total"], 2)
        unmodeled = future["unmodeled"]
        self.assertEqual([u["rule_id"] for u in unmodeled], ["UnknownRule"])
        self.assertIn("future_mutual_unmodeled_rules", plan["unknowns"])

    def test_negative_rule_yield_is_reported(self):
        req0 = make_observation(
            0,
            1,
            "DISTRICT_SEOWON",
            [make_candidate(2, 2, 0, neighbors=[{"x": 1, "y": 1}], adjacent_district_count=0)],
            rules=[
                {
                    "id": "NegativeDistrict_Science", "yield": "science", "yield_change": -1,
                    "tiles_required": 1, "adjacent_district": None,
                    "other_district_adjacent": True, "self": False,
                    "active": True, "known": True,
                }
            ],
        )
        req1 = make_observation(1, 2, "DISTRICT_CAMPUS", [make_candidate(1, 1, 0)])
        result = make_plan_from_observations([req0, req1])
        plan = result["plans"][0]
        self.assertEqual(plan["hypothetical_future_mutual"]["by_yield"]["science"], -1)
        self.assertEqual(plan["hypothetical_future_mutual"]["total"], -1)
        self.assertEqual(plan["assignments"][0]["hypothetical_mutual_increment"]["science"], -1)

    def test_development_cost_and_future_measurement_are_separate(self):
        cand = make_candidate(
            1,
            1,
            2,
            tile_purchase_cost=60,
            tile_yields={"food": 1, "production": 2, "gold": 0, "science": 0, "culture": 0, "faith": 0},
        )
        req0 = make_observation(
            0, 1, "DISTRICT_CAMPUS", [cand], production_cost=54, gold_purchase_cost=270, faith_purchase_cost=None
        )
        result = make_plan_from_observations([req0])
        plan = result["plans"][0]
        cost = plan["development_cost"]
        self.assertEqual(cost["production_total"], 54)
        self.assertEqual(cost["tile_purchase_gold_total"], 60)
        self.assertEqual(cost["gold_purchase_total"], 270)
        self.assertIs(cost["gold_purchase_complete"], True)
        self.assertIs(cost["faith_purchase_complete"], False)
        self.assertEqual(cost["forgone_tile_yields_total"]["food"], 1)
        self.assertEqual(cost["forgone_tile_yields_total"]["production"], 2)
        self.assertTrue(cost["complete"])
        self.assertEqual(plan["measured_current"]["total"], 2)
        self.assertEqual(plan["hypothetical_future_mutual"]["total"], 0)

    def test_search_exhaustive_vs_beam_and_bounded(self):
        # 2 requests x 2 candidates = 4 combinations: exhaustive.
        def two_by_two():
            obs = []
            for req_index in range(2):
                cands = [
                    make_candidate(10 + req_index, 10 + c, 5 - c, plot_index=req_index * 10 + c)
                    for c in range(2)
                ]
                obs.append(make_observation(req_index, req_index + 1, "DISTRICT_CAMPUS", cands))
            return obs

        result = make_plan_from_observations(two_by_two())
        self.assertEqual(result["search"]["strategy"], "exhaustive")
        self.assertTrue(result["search"]["exhaustive"])
        self.assertFalse(result["search"]["truncated"])
        self.assertEqual(result["search"]["combinations_evaluated"], 4)

        # 6 requests x 20 candidates (10 used by search) = 10^6 > cap -> beam.
        obs = []
        for req_index in range(6):
            cands = []
            for c in range(24):
                x = c
                y = req_index
                cands.append(make_candidate(x, y, 100 - c, plot_index=req_index * 100 + c))
            obs.append(make_observation(req_index, req_index + 1, "DISTRICT_CAMPUS", cands))
        result = make_plan_from_observations(obs)
        search = result["search"]
        self.assertEqual(search["strategy"], "beam")
        self.assertFalse(search["exhaustive"])
        self.assertTrue(search["truncated"])
        self.assertTrue(search["bounded"])
        self.assertLessEqual(search["combinations_evaluated"], districts.MAX_SEARCH_COMBINATIONS)
        self.assertEqual(search["candidates_used_per_request"], [10, 10, 10, 10, 10, 10])
        self.assertEqual(search["raw_combinations_estimate"], 10 ** 6)
        self.assertLessEqual(len(result["plans"]), districts.MAX_PLANS)
        # candidate cap still applies to each request
        self.assertEqual(result["requests"][0]["candidate_count"], districts.MAX_CANDIDATES_PER_REQUEST)
        self.assertEqual(result["requests"][0]["candidates_total"], 24)


if __name__ == "__main__":
    unittest.main()
