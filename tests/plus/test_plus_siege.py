"""Offline contract tests for plus_siege.get_siege_panel.

No game, HTTP or Tuner is touched. The dynamic class runs the real Lua query
under a local Lua 5.3 fixture (lupa); the rest only needs the Python modules.
"""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
from civ_mcp.plus import luacheck_min, plus_siege
from civ_mcp.plus.plus_observe import _BASE
from lupa.lua53 import LuaRuntime

GAME = dict(phase="PLAYER_TURN", player=0, turn=80, boot="fixture-boot")


class Contract(unittest.TestCase):
    def test_tool_schema(self):
        self.assertEqual([t["name"] for t in plus_siege.TOOLS], ["get_siege_panel"])
        schema = plus_siege.TOOLS[0]["inputSchema"]
        self.assertEqual(schema["type"], "object")
        self.assertFalse(schema["additionalProperties"])
        self.assertEqual(schema["required"], ["x", "y"])
        self.assertEqual(set(schema["properties"]), {"x", "y"})
        for key in ("x", "y"):
            self.assertEqual(schema["properties"][key]["type"], "integer")
            self.assertEqual(schema["properties"][key]["minimum"], 0)
            self.assertEqual(schema["properties"][key]["maximum"], 2147483647)
        self.assertIn("只读", plus_siege.TOOLS[0]["description"])
        self.assertIn("siege_tower", plus_siege.TOOLS[0]["description"])
        self.assertIn("battering_ram", plus_siege.TOOLS[0]["description"])

    def test_invalid_inputs_never_touch_api(self):
        api = Mock()
        bad = [
            ("get_siege_panel", {}),
            ("get_siege_panel", {"x": 0}),
            ("get_siege_panel", {"x": 0, "y": 1, "z": 2}),
            ("get_siege_panel", {"x": True, "y": 0}),
            ("get_siege_panel", {"x": 1.0, "y": 0}),
            ("get_siege_panel", {"x": -1, "y": 0}),
            ("get_siege_panel", {"x": 2 ** 31, "y": 0}),
            ("get_siege_panel", {"x": "1", "y": 0}),
            ("get_siege_panel", {"x": 0, "y": None}),
            ("get_other", {"x": 0, "y": 0}),
            ("get_siege_panel", None),
        ]
        for name, args in bad:
            with self.subTest(name=name, args=args), self.assertRaises(ValueError):
                plus_siege.dispatch(name, args, api)
        self.assertFalse(api.mock_calls)

    def test_static_lua_contract(self):
        code = _BASE + plus_siege._QUERY
        self.assertEqual(luacheck_min.check(Mock(read_text=Mock(return_value=code))), [])
        self.assertNotRegex(code, r"Request|FinishMoves|RemoveAt|SetDamage|---END---|/api/")
        self.assertNotRegex(code, r"Players\s*\[\s*i\s*\]|for\s+i\s*=\s*0\s*,\s*63")
        for token in (
            "PlayersVisibility[me]",
            "vis:IsVisible(tx, ty)",
            "vis:IsUnitVisible(u)",
            "Cities.GetCityInPlot(tx, ty)",
            "GetDistricts():GetDistrict(centerIdx)",
            "DISTRICT_CITY_CENTER.Index",
            "DefenseTypes.DISTRICT_GARRISON",
            "DefenseTypes.DISTRICT_OUTER",
            "GetDefenseStrength()",
            "IsRiverCrossingToPlot(cityPlot)",
            "GetReachableTargets",
            "GetOperationTargets",
            "CanStartOperation",
            "UNIT_SIEGE_TOWER",
            "UNIT_BATTERING_RAM",
        ):
            self.assertIn(token, code)
        self.assertIn("__X__", plus_siege._QUERY)
        self.assertIn("__Y__", plus_siege._QUERY)
        self.assertIn("__PLAYER_TURN__", plus_siege._QUERY)
        self.assertIn("wall_buildings", plus_siege._QUERY)

    def test_shape_rejects_partial_records(self):
        api = Mock()
        api.session.return_value = GAME
        base = ["OBS|turn|number|80", "OBS|player|number|0"]
        api.lua.return_value = base + [
            "OBS|status|string|visible_city",
            "OBS|visibility|string|visible",
            "OBS|neighbor_count|number|2",
            "OBS|neighbors.1.direction|string|EAST",
        ]
        with self.assertRaises(ValueError):
            plus_siege.dispatch("get_siege_panel", {"x": 1, "y": 2}, api)
        api.lua.return_value = base + ["OBS|status|string|visible_city", "OBS|visibility|string|visible"]
        with self.assertRaises(ValueError):
            plus_siege.dispatch("get_siege_panel", {"x": 1, "y": 2}, api)

    def test_probe_turn_mismatch_is_discarded(self):
        api = Mock()
        api.session.return_value = GAME
        api.lua.return_value = [
            "OBS|turn|number|81", "OBS|player|number|0",
            "OBS|status|string|out_of_bounds",
        ]
        with self.assertRaises(ValueError):
            plus_siege.dispatch("get_siege_panel", {"x": 1, "y": 2}, api)
        self.assertEqual(api.lua.call_count, 2)

    def test_out_of_bounds_record_shapes_without_city(self):
        api = Mock()
        api.session.return_value = GAME
        api.lua.return_value = [
            "OBS|turn|number|80", "OBS|player|number|0",
            "OBS|status|string|out_of_bounds",
            "OBS|visibility|string|out_of_bounds",
        ]
        result = plus_siege.dispatch("get_siege_panel", {"x": 30, "y": 40}, api)
        json.dumps(result, allow_nan=False)
        self.assertEqual(result["status"], "out_of_bounds")
        self.assertEqual(result["visibility"], "out_of_bounds")
        self.assertEqual(result["x"], 30)
        self.assertEqual(result["y"], 40)
        self.assertIsNone(result["city"])
        self.assertIsNone(result["our_units"])
        self.assertEqual(api.lua.call_args.kwargs, {"state": "InGame"})


_FIXTURE = r'''
state = {
    turn = 80, me = 0,
    hidden_units = {}, hidden = {}, unrevealed = {},
    river_fail = {}, river_to_city = {},
}
counters = { city = 0, units = 0, can_start = 0, ops = 0, reach = 0 }

Game = {
    GetLocalPlayer = function() return state.me end,
    GetCurrentGameTurn = function() return state.turn end,
}

local function listOf(arr)
    return { Members = function() return ipairs(arr) end }
end

diplomacy = {}
diplomacy.atWar = { [1] = true }
function diplomacy:IsAtWarWith(pid) return self.atWar[pid] == true end

ourUnits = {}
local player0 = {}
function player0:GetDiplomacy() return diplomacy end
function player0:GetUnits() return listOf(ourUnits) end
Players = { [0] = player0 }

Map = {}
local W, H = 20, 20
function Map.GetGridSize() return W, H end
local plots = {}
local function getPlot(x, y)
    local key = x .. ',' .. y
    if plots[key] then return plots[key] end
    local p = { x = x, y = y }
    function p:GetX() return self.x end
    function p:GetY() return self.y end
    function p:GetIndex() return self.y * 20 + self.x end
    function p:IsRiverCrossingToPlot(other)
        if state.river_fail[self.x .. ',' .. self.y] then error('river unavailable') end
        if other and other:GetX() == 10 and other:GetY() == 10 then
            return state.river_to_city[self.x .. ',' .. self.y] == true
        end
        return false
    end
    plots[key] = p
    return p
end
function Map.GetPlot(x, y)
    if x < 0 or y < 0 or x >= W or y >= H then return nil end
    return getPlot(x, y)
end
function Map.GetPlotDistance(x1, y1, x2, y2)
    return math.max(math.abs(x1 - x2), math.abs(y1 - y2))
end
DirectionTypes = {
    DIRECTION_NORTHEAST = 1, DIRECTION_EAST = 2, DIRECTION_SOUTHEAST = 3,
    DIRECTION_SOUTHWEST = 4, DIRECTION_WEST = 5, DIRECTION_NORTHWEST = 6,
    NO_DIRECTION = 0, NUM_DIRECTION_TYPES = 7,
}
-- Odd-r offset layout (odd rows shifted right), matching the real map.
local EVEN = { [1] = {0, -1}, [2] = {1, 0}, [3] = {0, 1}, [4] = {-1, 1}, [5] = {-1, 0}, [6] = {-1, -1} }
local ODD = { [1] = {1, -1}, [2] = {1, 0}, [3] = {1, 1}, [4] = {0, 1}, [5] = {-1, 0}, [6] = {0, -1} }
function Map.GetAdjacentPlot(x, y, dir)
    local o = nil
    if y % 2 == 0 then o = EVEN[dir] else o = ODD[dir] end
    if not o then return nil end
    local nx, ny = x + o[1], y + o[2]
    if nx < 0 or ny < 0 or nx >= W or ny >= H then return nil end
    return getPlot(nx, ny)
end

vis = {}
function vis:IsVisible(x, y)
    local key = x .. ',' .. y
    if state.hidden[key] or state.unrevealed[key] then return false end
    return true
end
function vis:IsRevealed(x, y)
    return not state.unrevealed[x .. ',' .. y]
end
function vis:IsUnitVisible(u)
    if state.hidden_units[u:GetID()] then return false end
    return self:IsVisible(u:GetX(), u:GetY())
end
PlayersVisibility = { [0] = vis }

local buildingRows = {
    { Index = 10, BuildingType = 'BUILDING_WALLS', OuterDefenseHitPoints = 100, OuterDefenseStrength = 3 },
    { Index = 11, BuildingType = 'BUILDING_CASTLE', OuterDefenseHitPoints = 100, OuterDefenseStrength = 3 },
    { Index = 12, BuildingType = 'BUILDING_STAR_FORT', OuterDefenseHitPoints = 100, OuterDefenseStrength = 3 },
    { Index = 13, BuildingType = 'BUILDING_TSIKHE', OuterDefenseHitPoints = 200, OuterDefenseStrength = 3 },
}
GameInfo = {
    Districts = { DISTRICT_CITY_CENTER = { Index = 5 } },
    Buildings = function()
        local i = 0
        return function()
            i = i + 1
            return buildingRows[i]
        end
    end,
    Units = {
        [1] = { UnitType = 'UNIT_WARRIOR', Combat = 20, RangedCombat = 0, Bombard = 0, Range = 0, Domain = 'DOMAIN_LAND', PromotionClass = 'PROMOTION_CLASS_MELEE' },
        [2] = { UnitType = 'UNIT_ARCHER', Combat = 15, RangedCombat = 25, Bombard = 0, Range = 2, Domain = 'DOMAIN_LAND', PromotionClass = 'PROMOTION_CLASS_RANGED' },
        [3] = { UnitType = 'UNIT_BUILDER', Combat = 0, RangedCombat = 0, Bombard = 0, Range = 0, Domain = 'DOMAIN_LAND' },
        [4] = { UnitType = 'UNIT_SIEGE_TOWER', Combat = 0, RangedCombat = 0, Bombard = 0, Range = 0, Domain = 'DOMAIN_LAND' },
        [5] = { UnitType = 'UNIT_BATTERING_RAM', Combat = 0, RangedCombat = 0, Bombard = 0, Range = 0, Domain = 'DOMAIN_LAND' },
        [6] = { UnitType = 'UNIT_CATAPULT', Combat = 25, RangedCombat = 0, Bombard = 35, Range = 2, Domain = 'DOMAIN_LAND', PromotionClass = 'PROMOTION_CLASS_SIEGE' },
        [7] = { UnitType = 'UNIT_BOMBER', Combat = 85, RangedCombat = 0, Bombard = 110, Range = 10, Domain = 'DOMAIN_AIR', PromotionClass = 'PROMOTION_CLASS_AIR_BOMBER' },
    },
}
DefenseTypes = { DISTRICT_GARRISON = 1, DISTRICT_OUTER = 2 }
Locale = { Lookup = function(s) return s end }
MapLayers = { ANY = 0 }

local function makeUnit(spec)
    local u = spec
    function u:GetID() return self.id end
    function u:GetOwner() return self.owner end
    function u:GetType() return self.typeId end
    function u:GetUnitType() return self.typeId end
    function u:GetX() return self.x end
    function u:GetY() return self.y end
    function u:GetName() return self.display_name or self.typeId end
    function u:GetMaxDamage() return 100 end
    function u:GetDamage() return 100 - self.hp end
    function u:GetMovesRemaining() return self.moves end
    function u:GetMaxMoves() return self.maxMoves or 2 end
    function u:GetAttacksRemaining() return self.attacks end
    function u:HasMovedIntoZOC() return self.zoc == true end
    function u:IsDelayedDeath() return self.delayed == true end
    return u
end

ourUnits[1] = makeUnit({ id = 101, owner = 0, typeId = 1, x = 11, y = 10, moves = 2, attacks = 1, hp = 100, melee_confirm = true, reachable = { 210 } })
ourUnits[2] = makeUnit({ id = 102, owner = 0, typeId = 2, x = 8, y = 10, moves = 2, attacks = 1, hp = 100, ranged_confirm = true, ranged_listed = true })
ourUnits[3] = makeUnit({ id = 103, owner = 0, typeId = 1, x = 6, y = 10, moves = 0, attacks = 1, hp = 100 })
ourUnits[4] = makeUnit({ id = 104, owner = 0, typeId = 1, x = 9, y = 11, moves = 2, attacks = 1, hp = 100, zoc = true, melee_confirm = true, reachable = { 210 } })
ourUnits[5] = makeUnit({ id = 105, owner = 0, typeId = 3, x = 12, y = 10, moves = 2, attacks = 1, hp = 100 })
ourUnits[6] = makeUnit({ id = 106, owner = 0, typeId = 2, x = 13, y = 10, moves = 2, attacks = 0, hp = 100, ranged_confirm = true, ranged_listed = true })
ourUnits[7] = makeUnit({ id = 107, owner = 0, typeId = 1, x = 12, y = 12, moves = 2, attacks = 1, hp = 100 })
ourUnits[8] = makeUnit({ id = 108, owner = 0, typeId = 7, x = 10, y = 16, moves = 2, attacks = 1, hp = 100, air_confirm = true, air_listed = true })
ourUnits[9] = makeUnit({ id = 109, owner = 0, typeId = 6, x = 8, y = 8, moves = 2, attacks = 1, hp = 100, fail_ranged = true, fail_op = true })
ourUnits[10] = makeUnit({ id = 301, owner = 0, typeId = 4, x = 9, y = 10, moves = 2, attacks = 0, hp = 100 })

enemy201 = makeUnit({ id = 201, owner = 1, typeId = 2, x = 10, y = 10, moves = 2, attacks = 1, hp = 65, display_name = 'Greek Archer' })
enemy202 = makeUnit({ id = 202, owner = 1, typeId = 1, x = 10, y = 9, moves = 2, attacks = 1, hp = 80 })
enemy302 = makeUnit({ id = 302, owner = 1, typeId = 5, x = 10, y = 11, moves = 2, attacks = 0, hp = 100 })
enemy303 = makeUnit({ id = 303, owner = 1, typeId = 1, x = 9, y = 9, moves = 2, attacks = 1, hp = 90 })
hidden304 = makeUnit({ id = 304, owner = 1, typeId = 1, x = 9, y = 11, moves = 2, attacks = 1, hp = 90 })

local plotUnits = {}
plotUnits['10,10'] = { enemy201 }
plotUnits['10,9'] = { enemy202 }
plotUnits['11,10'] = { ourUnits[1] }
plotUnits['10,11'] = { enemy302 }
plotUnits['9,11'] = { ourUnits[4], hidden304 }
plotUnits['9,10'] = { ourUnits[10] }
plotUnits['9,9'] = { enemy303 }
Units = {}
function Units.GetUnitsInPlotLayerID(x, y, layer)
    counters.units = counters.units + 1
    return plotUnits[x .. ',' .. y] or {}
end

center = {}
function center:GetDefenseStrength() return 45.5 end
function center:GetAttackStrength() return 50 end
function center:GetMaxDamage(dt)
    if dt == DefenseTypes.DISTRICT_GARRISON then return 200 end
    if dt == DefenseTypes.DISTRICT_OUTER then return 100 end
    return 0
end
function center:GetDamage(dt)
    if dt == DefenseTypes.DISTRICT_GARRISON then return 24 end
    if dt == DefenseTypes.DISTRICT_OUTER then return 20 end
    return 0
end
buildingSet = { [10] = true }
buildings = {}
function buildings:HasBuilding(idx) return buildingSet[idx] == true end
districts = {
    GetDistrict = function(self, idx)
        if idx == GameInfo.Districts.DISTRICT_CITY_CENTER.Index then return center end
        return nil
    end,
}
city = {}
function city:GetID() return 65536 end
function city:GetName() return 'Athens' end
function city:GetOwner() return 1 end
function city:GetPopulation() return 7 end
function city:GetDistricts() return districts end
function city:GetBuildings() return buildings end
Cities = {}
function Cities.GetCityInPlot(x, y)
    counters.city = counters.city + 1
    if x == 10 and y == 10 then return city end
    return nil
end

UnitOperationTypes = { PARAM_X = 1, PARAM_Y = 2, PARAM_MODIFIERS = 3, MOVE_TO = 10, RANGE_ATTACK = 11, AIR_ATTACK = 12 }
UnitOperationMoveModifiers = { ATTACK = 99 }
UnitOperationResults = { PLOTS = 21, MODIFIERS = 22, MODIFIER_IS_TARGET = 7 }
UnitManager = {}
function UnitManager.GetReachableTargets(u)
    counters.reach = counters.reach + 1
    if u.fail_reach then error('reach fail') end
    return u.reachable or {}
end
function UnitManager.GetOperationTargets(u, op)
    counters.ops = counters.ops + 1
    if u.fail_op then error('op fail') end
    local listed = false
    if op == UnitOperationTypes.RANGE_ATTACK then listed = u.ranged_listed == true
    elseif op == UnitOperationTypes.AIR_ATTACK then listed = u.air_listed == true end
    if listed then
        return {
            [UnitOperationResults.PLOTS] = { 210 },
            [UnitOperationResults.MODIFIERS] = { UnitOperationResults.MODIFIER_IS_TARGET },
        }
    end
    return { [UnitOperationResults.PLOTS] = {}, [UnitOperationResults.MODIFIERS] = {} }
end
function UnitManager.CanStartOperation(u, op, a, params)
    counters.can_start = counters.can_start + 1
    if op == UnitOperationTypes.MOVE_TO then
        if u.fail_melee then error('melee fail') end
        return params ~= nil and params[UnitOperationTypes.PARAM_MODIFIERS] == UnitOperationMoveModifiers.ATTACK and u.melee_confirm == true
    elseif op == UnitOperationTypes.RANGE_ATTACK then
        if u.fail_ranged then error('range fail') end
        return u.ranged_confirm == true
    elseif op == UnitOperationTypes.AIR_ATTACK then
        if u.fail_air then error('air fail') end
        return u.air_confirm == true
    end
    return false
end

state.hidden_units[304] = true
state.hidden['9,9'] = true
state.river_to_city['10,9'] = true
state.river_to_city['11,10'] = true
state.river_to_city['10,11'] = true
state.river_to_city['9,11'] = false
state.river_to_city['9,10'] = false
state.river_to_city['9,9'] = true
'''


@unittest.skipIf(LuaRuntime is None, "optional lupa.lua53 not installed")
class Dynamic(unittest.TestCase):
    def setUp(self):
        self.vm = LuaRuntime()
        self.vm.execute(_FIXTURE)
        self.api = Mock()
        self.api.session.return_value = GAME
        self.api.lua.side_effect = self.lua

    def lua(self, code, state="InGame"):
        self.assertEqual(state, "InGame")
        lines = []
        self.vm.globals().print = lines.append
        self.vm.execute(code)
        return lines

    def call(self, x=10, y=10):
        result = plus_siege.dispatch("get_siege_panel", {"x": x, "y": y}, self.api)
        json.dumps(result, allow_nan=False)
        return result

    def unit(self, result, uid):
        rows = [u for u in result["our_units"] if u["unit_id"] == uid]
        self.assertEqual(len(rows), 1)
        return rows[0]

    def test_visible_city_full_panel(self):
        result = self.call()
        self.assertEqual(result["status"], "visible_city")
        self.assertEqual(result["visibility"], "visible")
        self.assertEqual(result["source"], "InGame")
        self.assertEqual(result["perspective"], "player")
        self.assertEqual(result["player_id"], 0)
        self.assertEqual(result["boot"], "fixture-boot")
        self.assertEqual(result["turn"], 80)
        self.assertEqual(result["game"]["boot"], "fixture-boot")
        self.assertEqual(self.api.lua.call_count, 1)
        self.assertEqual(self.api.lua.call_args.kwargs, {"state": "InGame"})
        self.assertNotIn("get", self.api.mock_calls[0]._mock_name or "")
        self.api.get.assert_not_called()
        self.api.request.assert_not_called()

        city = result["city"]
        self.assertEqual(city["city_id"], 65536)
        self.assertEqual(city["name"], "Athens")
        self.assertEqual(city["owner"], 1)
        self.assertIs(city["owner_is_me"], False)
        self.assertIs(city["barbarian"], False)
        self.assertIs(city["at_war_with_me"], True)
        self.assertIs(city["hostile"], True)
        self.assertEqual(city["population"], 7)
        self.assertIs(city["center_district_found"], True)
        self.assertEqual(city["defense_strength"], 45.5)
        self.assertEqual(city["defense_strength_display"], 46)
        self.assertEqual(city["ranged_strength"], 50)
        self.assertEqual(city["health"], {"hp": 176, "max": 200, "damage": 24, "ratio": 176 / 200})
        self.assertEqual(city["walls"], {
            "hp": 80, "max": 100, "damage": 20, "ratio": 0.8,
            "present": True, "building": "BUILDING_WALLS",
            "buildings": ["BUILDING_WALLS"], "tier": "ancient",
        })
        self.assertIs(city["has_walls"], True)

        self.assertEqual([u["unit_id"] for u in result["city_tile_units"]], [201])
        garrison = result["city_tile_units"][0]
        self.assertEqual(garrison["unit_type"], "UNIT_ARCHER")
        self.assertEqual(garrison["relation"], "hostile")
        self.assertEqual((garrison["hp"], garrison["max_hp"]), (65, 100))
        self.assertIsNone(garrison["siege_role"])

        neighbors = result["neighbors"]
        self.assertEqual([n["direction"] for n in neighbors], [
            "NORTHEAST", "EAST", "SOUTHEAST", "SOUTHWEST", "WEST", "NORTHWEST"])
        self.assertEqual([(n["x"], n["y"]) for n in neighbors], [
            (10, 9), (11, 10), (10, 11), (9, 11), (9, 10), (9, 9)])
        self.assertEqual([n["visibility"] for n in neighbors], [
            "visible", "visible", "visible", "visible", "visible", "revealed"])
        self.assertEqual([n["river_crossing"] for n in neighbors],
                         [True, True, True, False, False, True])
        self.assertEqual([n["river_status"] for n in neighbors], ["observed"] * 6)
        self.assertEqual([n["units_status"] for n in neighbors],
                         ["visible", "visible", "visible", "visible", "visible", "not_visible"])
        self.assertEqual([n["unit_count"] for n in neighbors], [1, 1, 1, 1, 1, None])
        self.assertIsNone(neighbors[5]["units"])
        self.assertEqual([u["unit_id"] for u in neighbors[0]["units"]], [202])
        self.assertEqual([u["unit_id"] for u in neighbors[1]["units"]], [101])
        self.assertEqual([u["unit_id"] for u in neighbors[2]["units"]], [302])
        self.assertEqual([u["unit_id"] for u in neighbors[3]["units"]], [104])
        self.assertEqual([u["unit_id"] for u in neighbors[4]["units"]], [301])
        ram = neighbors[2]["units"][0]
        self.assertEqual((ram["siege_role"], ram["relation"], ram["unit_type"]),
                         ("battering_ram", "hostile", "UNIT_BATTERING_RAM"))
        tower = neighbors[4]["units"][0]
        self.assertEqual((tower["siege_role"], tower["relation"], tower["unit_type"]),
                         ("siege_tower", "own", "UNIT_SIEGE_TOWER"))
        # Enemy 304 sits on a visible tile but IsUnitVisible is false; it must not leak.
        ids = [u["unit_id"] for n in neighbors for u in (n["units"] or [])]
        self.assertNotIn(304, ids)
        self.assertNotIn(303, ids)

        support = result["siege_support"]
        self.assertIs(support["our_siege_tower_adjacent"], True)
        self.assertIs(support["our_battering_ram_adjacent"], False)
        self.assertIs(support["hostile_siege_tower_adjacent"], False)
        self.assertIs(support["hostile_battering_ram_adjacent"], True)
        self.assertEqual({(a["unit_id"], a["role"], a["relation"]) for a in support["adjacent"]},
                         {(301, "siege_tower", "own"), (302, "battering_ram", "hostile")})

        self.assertEqual(result["attack_status"], "evaluated")
        self.assertEqual(result["attack_candidates"], [101, 102, 108])
        self.assertEqual(result["attack_summary"], {
            "units_total": 10, "candidate_count": 3,
            "by_mode": {"melee": 1, "ranged": 1, "air": 1},
        })
        self.assertIn("ZOC_LOCKED", result["limit_legend"])
        self.assertEqual([u["unit_id"] for u in result["our_units"]],
                         [101, 102, 103, 104, 105, 106, 107, 108, 109, 301])

        u101 = self.unit(result, 101)
        self.assertIs(u101["can_attack_now"], True)
        self.assertEqual(u101["candidate_modes"], ["melee"])
        self.assertEqual(u101["limits"], [])
        self.assertIs(u101["engine_checked"], True)
        self.assertIs(u101["attack_capable"], True)
        self.assertEqual(u101["distance"], 1)
        self.assertIs(u101["river_crossing_to_city"], True)
        self.assertEqual((u101["x"], u101["y"], u101["zoc_locked"]), (11, 10, False))
        self.assertEqual((u101["hp"], u101["max_hp"], u101["moves"], u101["attacks_remaining"]),
                         (100, 100, 2, 1))
        self.assertEqual((u101["unit_type"], u101["relation"], u101["owner"]),
                         ("UNIT_WARRIOR", "own", 0))
        self.assertEqual((u101["combat"], u101["ranged_combat"], u101["bombard"], u101["base_range"]),
                         (20, 0, 0, 0))
        self.assertEqual(u101["domain"], "DOMAIN_LAND")

        u102 = self.unit(result, 102)
        self.assertIs(u102["can_attack_now"], True)
        self.assertEqual(u102["candidate_modes"], ["ranged"])
        self.assertEqual(u102["limits"], [])
        self.assertIs(u102["engine_checked"], True)
        self.assertEqual(u102["distance"], 2)
        self.assertIsNone(u102["river_crossing_to_city"])

        u103 = self.unit(result, 103)
        self.assertIs(u103["can_attack_now"], False)
        self.assertEqual(u103["candidate_modes"], [])
        self.assertEqual(u103["limits"], ["NO_MOVES"])
        self.assertIs(u103["engine_checked"], False)

        u104 = self.unit(result, 104)
        self.assertIs(u104["can_attack_now"], False)
        self.assertEqual(u104["candidate_modes"], [])
        self.assertEqual(u104["limits"], ["ZOC_LOCKED"])
        self.assertIs(u104["zoc_locked"], True)
        self.assertIs(u104["river_crossing_to_city"], False)

        u105 = self.unit(result, 105)
        self.assertIs(u105["can_attack_now"], False)
        self.assertIs(u105["attack_capable"], False)
        self.assertEqual(u105["limits"], ["NO_ATTACK_STAT"])
        self.assertIs(u105["engine_checked"], False)

        u106 = self.unit(result, 106)
        self.assertIs(u106["can_attack_now"], False)
        self.assertEqual(u106["limits"], ["NO_ATTACKS"])
        self.assertIs(u106["engine_checked"], False)

        u107 = self.unit(result, 107)
        self.assertIs(u107["can_attack_now"], False)
        self.assertEqual(u107["candidate_modes"], [])
        self.assertEqual(u107["limits"], ["NOT_ADJACENT"])
        self.assertIs(u107["engine_checked"], True)
        self.assertEqual(u107["distance"], 2)

        u108 = self.unit(result, 108)
        self.assertIs(u108["can_attack_now"], True)
        self.assertEqual(u108["candidate_modes"], ["air"])
        self.assertEqual(u108["limits"], [])
        self.assertEqual((u108["domain"], u108["distance"]), ("DOMAIN_AIR", 6))

        u109 = self.unit(result, 109)
        self.assertIsNone(u109["can_attack_now"])
        self.assertEqual(u109["candidate_modes"], [])
        self.assertEqual(u109["limits"], ["ENGINE_UNKNOWN"])
        self.assertIs(u109["engine_checked"], True)

        u301 = self.unit(result, 301)
        self.assertEqual(u301["limits"], ["NO_ATTACK_STAT"])
        self.assertIs(u301["river_crossing_to_city"], False)

    def test_fog_and_unexplored_return_explicit_unknowns(self):
        self.vm.execute("counters.city = 0")
        self.vm.execute("state.hidden['10,10'] = true")
        result = self.call()
        self.assertEqual(result["status"], "revealed_fog")
        self.assertEqual(result["visibility"], "revealed")
        self.assertIsNone(result["city"])
        self.assertIsNone(result["neighbors"])
        self.assertIsNone(result["our_units"])
        self.assertIsNone(result["attack_status"])
        self.assertEqual(self.vm.globals().counters.city, 0)

        self.vm.execute("state.unrevealed['10,10'] = true")
        result = self.call()
        self.assertEqual(result["status"], "unexplored")
        self.assertEqual(result["visibility"], "unexplored")
        self.assertIsNone(result["city"])
        self.assertEqual(self.vm.globals().counters.city, 0)

    def test_out_of_bounds_does_not_lookup_city(self):
        result = self.call(x=25, y=10)
        self.assertEqual(result["status"], "out_of_bounds")
        self.assertEqual(result["visibility"], "out_of_bounds")
        self.assertIsNone(result["city"])
        self.assertEqual(self.vm.globals().counters.city, 0)
        self.assertEqual(self.vm.globals().counters.units, 0)

    def test_visible_without_city(self):
        self.vm.execute("Cities.GetCityInPlot = function() return nil end")
        result = self.call()
        self.assertEqual(result["status"], "visible_no_city")
        self.assertEqual(result["visibility"], "visible")
        self.assertIsNone(result["city"])
        self.assertIsNone(result["neighbors"])
        self.assertIsNone(result["our_units"])
        self.assertEqual(result["attack_status"], None)

    def test_unknown_defense_api_is_null_not_zero(self):
        self.vm.execute("center.GetDefenseStrength = function() error('defense unavailable') end")
        self.vm.execute("center.GetAttackStrength = function() error('attack unavailable') end")
        result = self.call()
        city = result["city"]
        self.assertIsNone(city["defense_strength"])
        self.assertIsNone(city["defense_strength_display"])
        self.assertIsNone(city["ranged_strength"])
        self.assertIs(city["center_district_found"], True)
        self.assertEqual(city["health"]["hp"], 176)
        self.assertEqual(city["walls"]["hp"], 80)

    def test_missing_center_district_is_explicit(self):
        self.vm.execute("city.GetDistricts = function() return { GetDistrict = function() return nil end } end")
        result = self.call()
        city = result["city"]
        self.assertIs(city["center_district_found"], False)
        self.assertIsNone(city["defense_strength"])
        self.assertIsNone(city["health"]["hp"])
        self.assertIsNone(city["walls"]["hp"])
        self.assertIsNone(city["walls"]["present"])
        self.assertTrue(any("DISTRICT_CITY_CENTER" in w for w in result["warnings"]))

    def test_neighbor_fog_and_river_unknown(self):
        self.vm.execute("state.river_fail['9,11'] = true")
        self.vm.execute("state.unrevealed['9,9'] = true")
        result = self.call()
        sw = result["neighbors"][3]
        self.assertIsNone(sw["river_crossing"])
        self.assertEqual(sw["river_status"], "unavailable")
        self.assertEqual([u["unit_id"] for u in sw["units"]], [104])
        self.assertIsNone(self.unit(result, 104)["river_crossing_to_city"])
        nw = result["neighbors"][5]
        self.assertEqual(nw["visibility"], "unexplored")
        self.assertIsNone(nw["river_crossing"])
        self.assertEqual(nw["river_status"], "neighbor_unexplored")
        self.assertEqual(nw["units_status"], "not_visible")
        self.assertIsNone(nw["units"])

    def test_own_city_skips_attack_evaluation(self):
        self.vm.execute("city.GetOwner = function() return 0 end")
        result = self.call()
        self.assertIs(result["city"]["owner_is_me"], True)
        self.assertIs(result["city"]["at_war_with_me"], False)
        self.assertIs(result["city"]["hostile"], False)
        self.assertEqual(result["attack_status"], "target_not_hostile")
        self.assertEqual(result["our_units"], [])
        self.assertEqual(result["attack_candidates"], [])
        self.assertTrue(result["warnings"])
        self.assertEqual(self.vm.globals().counters.can_start, 0)

    def test_hostility_unknown_gives_null_candidates(self):
        self.vm.execute("diplomacy.IsAtWarWith = function() error('diplomacy unavailable') end")
        result = self.call()
        self.assertIsNone(result["city"]["at_war_with_me"])
        self.assertIsNone(result["city"]["hostile"])
        self.assertEqual(result["attack_status"], "hostility_unknown")
        self.assertIsNone(result["our_units"])
        self.assertIsNone(result["attack_candidates"])
        self.assertTrue(result["warnings"])

    def test_engine_failure_is_not_reported_as_blocked(self):
        self.vm.execute("ourUnits[1].fail_melee = true")
        self.vm.execute("ourUnits[1].fail_reach = true")
        result = self.call()
        u101 = self.unit(result, 101)
        self.assertIsNone(u101["can_attack_now"])
        self.assertEqual(u101["candidate_modes"], [])
        self.assertEqual(u101["limits"], ["ENGINE_UNKNOWN"])
        self.assertNotIn(101, result["attack_candidates"])

    def test_explicit_engine_false_is_not_overridden_by_listing(self):
        self.vm.execute("ourUnits[1].melee_confirm = false")
        result = self.call()
        u101 = self.unit(result, 101)
        self.assertIs(u101["can_attack_now"], False)
        self.assertEqual(u101["candidate_modes"], [])
        self.assertEqual(u101["limits"], ["NO_VALID_ATTACK"])
        self.assertNotIn(101, result["attack_candidates"])

    def test_melee_requires_distance_one(self):
        self.vm.execute("ourUnits[1].x = 12")  # distance 2 from the city; still adjacent listed
        result = self.call()
        u101 = self.unit(result, 101)
        self.assertIs(u101["can_attack_now"], False)
        self.assertEqual(u101["candidate_modes"], [])
        self.assertEqual(u101["limits"], ["NOT_ADJACENT"])
        self.assertEqual(u101["distance"], 2)
        self.assertNotIn(101, result["attack_candidates"])

    def test_multiple_wall_buildings_pick_highest_tier(self):
        self.vm.execute("buildingSet[11] = true")
        city = self.call()["city"]
        self.assertEqual(city["walls"]["building"], "BUILDING_CASTLE")
        self.assertEqual(city["walls"]["tier"], "medieval")
        self.assertEqual(city["walls"]["buildings"], ["BUILDING_WALLS", "BUILDING_CASTLE"])

        self.vm.execute("buildingSet[12] = true")
        city = self.call()["city"]
        self.assertEqual(city["walls"]["building"], "BUILDING_STAR_FORT")
        self.assertEqual(city["walls"]["tier"], "renaissance")

        self.vm.execute("buildingSet[13] = true")
        city = self.call()["city"]
        self.assertEqual(city["walls"]["building"], "BUILDING_TSIKHE")
        self.assertEqual(city["walls"]["tier"], "renaissance")
        self.assertEqual(city["walls"]["buildings"], [
            "BUILDING_WALLS", "BUILDING_CASTLE", "BUILDING_STAR_FORT", "BUILDING_TSIKHE"])

    def test_non_player_phase_never_reports_attackable(self):
        for phase in ("AI_TURN", "GAME_OVER"):
            with self.subTest(phase=phase):
                self.api.session.return_value = dict(GAME, phase=phase)
                result = self.call()
                self.assertEqual(result["phase"], phase)
                self.assertEqual(result["attack_status"], "not_player_turn")
                self.assertEqual(result["our_units"], [])
                self.assertEqual(result["attack_candidates"], [])
                self.assertTrue(result["warnings"])
                self.assertEqual(self.vm.globals().counters.can_start, 0)


if __name__ == "__main__":
    unittest.main()
