"""Offline contract tests for plus_heroes.get_heroes (read-only, local view).

No game, HTTP or Tuner is touched.  The dynamic class runs the real Lua query
(_BASE + _QUERY) under a local Lua 5.3 fixture (lupa).
"""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
from civ_mcp.plus import luacheck_min, plus_heroes
from civ_mcp.plus.plus_observe import _BASE
from lupa.lua53 import LuaRuntime

GAME = dict(phase="PLAYER_TURN", player=0, turn=77, boot="fixture-boot",
            run="GC_PLUS_" + "a" * 24, leader="LEADER_TRAJAN", gameSeed=1, mapSeed=2,
            ruleset="RULESET_EXPANSION_2")


class Contract(unittest.TestCase):
    def test_tool_schema(self):
        self.assertEqual([t["name"] for t in plus_heroes.TOOLS], ["get_heroes"])
        schema = plus_heroes.TOOLS[0]["inputSchema"]
        self.assertEqual(schema["type"], "object")
        self.assertEqual(schema["properties"], {})
        self.assertEqual(schema["required"], [])
        self.assertIs(schema["additionalProperties"], False)
        description = plus_heroes.TOOLS[0]["description"]
        for word in ("只读", "召回", "激活", "不猜", "未遇对手"):
            self.assertIn(word, description)

    def test_invalid_inputs_never_touch_api(self):
        api = Mock()
        for name, args in [("get_heroes", {"unit_id": 1}), ("get_heroes", {"x": 0}),
                           ("get_heroes", None), ("get_heroes", []), ("get_other", {}),
                           ("get_heroes", "x")]:
            with self.subTest(name=name, args=args), self.assertRaises(ValueError):
                plus_heroes.dispatch(name, args, api)
        self.assertFalse(api.mock_calls)

    def test_static_lua_contract(self):
        code = _BASE + plus_heroes._QUERY
        self.assertEqual(luacheck_min.check(Mock(read_text=Mock(return_value=code))), [])
        self.assertNotRegex(code, r"Request|FinishMoves|RemoveAt|SetDamage|---END---|RequestAction")
        self.assertNotIn("Players[", plus_heroes._QUERY)
        self.assertNotIn("other:GetUnits", plus_heroes._QUERY)
        for token in (
            "IsHeroDiscovered", "GetHeroClaimPlayer", "GetHeroOriginCityID",
            "GetHeroClassBaseCharges", "GetUnitTypeBaseLifespan", "LifespanRemaining",
            "HeroClassUnitCommands", "CanStartCommand", "GetPurchaseCost",
            "GetActivationHighlightPlots", "GetActionCharges", "IsGreatPerson",
            "UNITOPERATION_FOUND_RELIGION", "UNITCOMMAND_ACTIVATE_GREAT_PERSON",
            "HasMet", "claimed_by_other", "PlayersVisibility[me]",
        ):
            self.assertIn(token, code)


_FIXTURE = r'''
reset()
local function makeGP(spec)
  local gp = {}
  gp.IsGreatPerson = function() return spec.isPerson ~= false end
  gp.GetIndividual = function()
    if spec.individualError then error("individual unavailable") end
    return spec.individual
  end
  gp.GetActionCharges = function()
    if spec.chargesError then error("gp charges unavailable") end
    return spec.charges
  end
  gp.GetActivationHighlightPlots = function()
    if spec.plotsError then error("plots unavailable") end
    return spec.plots
  end
  return gp
end

local function makeUnit(spec)
  local u = {spec = spec}
  u.GetID = function() return spec.id end
  u.GetType = function() return spec.utype end
  u.GetX = function() return spec.x or 0 end
  u.GetY = function() return spec.y or 0 end
  u.GetMovesRemaining = function()
    if spec.movesError then error("moves unavailable") end
    return spec.moves
  end
  u.GetActionCharges = function()
    if spec.chargesError then error("charges unavailable") end
    return spec.charges
  end
  u.GetProperty = function(self, key)
    if spec.propertyError then error("property unavailable") end
    return spec.lifespan
  end
  u.GetName = function() return spec.name or "Unit" end
  u.GetGreatPerson = function()
    if spec.gpError then error("gp unavailable") end
    if spec.gp == nil then return nil end
    return makeGP(spec.gp)
  end
  return u
end

local function makeCity(spec)
  local c = {spec = spec}
  c.GetID = function() return spec.id end
  c.GetX = function() return spec.x or 0 end
  c.GetY = function() return spec.y or 0 end
  c.GetGold = function()
    return {GetPurchaseCost = function(self, y, h, f)
      local hs = state.heroStates[hashToHero[h] or -1]
      if hs and hs.costError then error("cost unavailable") end
      if hs and hs.cost ~= nil then return hs.cost end
      return 250
    end}
  end
  return c
end

local heroRows = {
  {index=1, cls="HEROCLASS_ANANSI", unit="UNIT_HERO_ANANSI", unitIndex=11, hash=1101,
   commands={"UNITCOMMAND_RESOURCE_INSPIRE"}},
  {index=2, cls="HEROCLASS_ARTHUR", unit="UNIT_HERO_ARTHUR", unitIndex=12, hash=1201,
   commands={"UNITCOMMAND_TRANSFORM_UNIT"}},
  {index=3, cls="HEROCLASS_BEOWULF", unit="UNIT_HERO_BEOWULF", unitIndex=13, hash=1301,
   commands={"UNITCOMMAND_KILL_WEAKER_UNIT"}},
  {index=4, cls="HEROCLASS_HERCULES", unit="UNIT_HERO_HERCULES", unitIndex=14, hash=1401,
   commands={"UNITCOMMAND_COMPLETE_DISTRICT", "UNITCOMMAND_DESTROY_DEVELOPMENT"}},
  {index=5, cls="HEROCLASS_HIMIKO", unit="UNIT_HERO_HIMIKO", unitIndex=15, hash=1501,
   commands={"UNITCOMMAND_GRANT_ENVOY", "UNITCOMMAND_FORCE_LEVY_MILITARY"}},
  {index=6, cls="HEROCLASS_HIPPOLYTA", unit="UNIT_HERO_HIPPOLYTA", unitIndex=16, hash=1601,
   commands={"UNITCOMMAND_RESTORE_UNIT_MOVES"}},
  {index=7, cls="HEROCLASS_HUNAHPU", unit="UNIT_HERO_HUNAHPU", unitIndex=17, hash=1701, commands={}},
  {index=8, cls="HEROCLASS_MAUI", unit="UNIT_HERO_MAUI", unitIndex=18, hash=1801,
   commands={"UNITCOMMAND_CREATE_RANDOM_RESOURCE"}},
  {index=9, cls="HEROCLASS_MULAN", unit="UNIT_HERO_MULAN", unitIndex=19, hash=1901, commands={}},
  {index=10, cls="HEROCLASS_OYA", unit="UNIT_HERO_OYA", unitIndex=20, hash=2001,
   commands={"UNITCOMMAND_AREA_DAMAGE_HEAL"}},
  {index=11, cls="HEROCLASS_SINBAD", unit="UNIT_HERO_SINBAD", unitIndex=21, hash=2101,
   commands={"UNITCOMMAND_NAVAL_GOLD_RAID"}},
  {index=12, cls="HEROCLASS_WUKONG", unit="UNIT_HERO_WUKONG", unitIndex=22, hash=2201, commands={}},
}
local heroClasses, units, classCommandRows, allClassCommandRows = {}, {}, {}, {}
for _, h in ipairs(heroRows) do
  local row = {Index=h.index, HeroClassType=h.cls, UnitType=h.unit,
               CreationProjectType="PROJECT_CREATE_HERO_" .. h.cls:sub(11),
               Name="LOC_" .. h.unit .. "_NAME"}
  heroClasses[h.index] = row
  heroClasses[h.cls] = row
  local unitRow = {Index=h.unitIndex, UnitType=h.unit, Hash=h.hash}
  units[h.unitIndex] = unitRow
  units[h.unit] = unitRow
  for _, name in ipairs(h.commands) do
    local r = {HeroClassType=h.cls, UnitCommandType=name}
    allClassCommandRows[#allClassCommandRows + 1] = r
  end
end
local gpUnitRows = {
  {31, "UNIT_GREAT_SCIENTIST", 3101, "GREAT_PERSON_CLASS_SCIENTIST"},
  {32, "UNIT_GREAT_PROPHET", 3201, "GREAT_PERSON_CLASS_PROPHET"},
  {33, "UNIT_GREAT_ARTIST", 3301, "GREAT_PERSON_CLASS_ARTIST"},
  {34, "UNIT_GREAT_ENGINEER", 3401, "GREAT_PERSON_CLASS_ENGINEER"},
}
for _, r in ipairs(gpUnitRows) do
  local row = {Index=r[1], UnitType=r[2], Hash=r[3], GreatPersonClass=r[4]}
  units[r[1]] = row
  units[r[2]] = row
end
local gpIndividuals = {
  [501] = {Index=501, GreatPersonIndividualType="GREAT_PERSON_INDIVIDUAL_ISAAC_NEWTON",
           Name="LOC_GP_NEWTON_NAME", ActionEffectTileHighlighting=true},
  [502] = {Index=502, GreatPersonIndividualType="GREAT_PERSON_INDIVIDUAL_JOHN_THE_BAPTIST",
           Name="LOC_GP_BAPTIST_NAME", ActionEffectTileHighlighting=false},
  [503] = {Index=503, GreatPersonIndividualType="GREAT_PERSON_INDIVIDUAL_MICHELANGELO",
           Name="LOC_GP_MICHELANGELO_NAME", ActionEffectTileHighlighting=true},
  [504] = {Index=504, GreatPersonIndividualType="GREAT_PERSON_INDIVIDUAL_ISIDORE_OF_MILETUS",
           Name="LOC_GP_ISIDORE_NAME", ActionEffectTileHighlighting=false},
}
GameInfo = {
  HeroClasses = setmetatable(heroClasses, {__call = function()
    local i = 0
    return function() i = i + 1; return heroClasses[i] end
  end}),
  Units = units,
  HeroClassUnitCommands = function()
    local i = 0
    return function() i = i + 1; return allClassCommandRows[i] end
  end,
  GreatPersonIndividuals = gpIndividuals,
  UnitCommands = {["UNITCOMMAND_ACTIVATE_GREAT_PERSON"] = {Hash = 7001}},
  UnitOperations = {["UNITOPERATION_FOUND_RELIGION"] = {Hash = 7101}},
  Yields = {YIELD_FAITH = {Index = 3}},
}
UnitOperationTypes = {PARAM_X = "PARAM_X", PARAM_Y = "PARAM_Y"}
UnitPropertyKeys = {LifespanRemaining = "LIFESPAN_REMAINING"}
MilitaryFormationTypes = {STANDARD_MILITARY_FORMATION = 1}
CityCommandTypes = {PURCHASE = 41, PARAM_UNIT_TYPE = "PARAM_UNIT_TYPE",
                    PARAM_YIELD_TYPE = "PARAM_YIELD_TYPE"}
CityCommandResults = {FAILURE_REASONS = "FAILURE_REASONS"}
Locale = {Lookup = function(s)
  local map = {LOC_FAIL_FAITH="Need more Faith", LOC_FAIL_OCC="City is occupied",
               LOC_GP_NEWTON_NAME="Isaac Newton", LOC_GP_BAPTIST_NAME="John the Baptist",
               LOC_GP_MICHELANGELO_NAME="Michelangelo", LOC_GP_ISIDORE_NAME="Isidore of Miletus"}
  return map[s] or s
end}

local playerObj = {}
playerObj.GetUnits = function(self)
  if state.unitsError then error("units unavailable") end
  local list = {}
  for _, spec in ipairs(state.unitSpecs) do list[#list + 1] = makeUnit(spec) end
  return {Members = function() return ipairs(list) end}
end
playerObj.GetCities = function(self)
  if state.citiesError then error("cities unavailable") end
  local list = {}
  for _, spec in ipairs(state.cities) do list[#list + 1] = makeCity(spec) end
  return {Members = function() return ipairs(list) end}
end
playerObj.GetReligion = function()
  return {GetFaithBalance = function() return state.faith end}
end
playerObj.GetDiplomacy = function()
  return {HasMet = function(self, pid)
    if state.diplomacyError then error("diplomacy unavailable") end
    if state.met == nil then return false end
    return state.met[pid] == true
  end}
end
Players = setmetatable({}, {__index = function(_, id)
  if id == 0 then return playerObj end
  return {GetUnits = function()
    calls.otherUnits = calls.otherUnits + 1
    local list = {}
    for _, spec in ipairs(state.otherSpecs[id] or {}) do list[#list + 1] = makeUnit(spec) end
    return {Members = function() return ipairs(list) end}
  end}
end})

local heroManager = {}
heroManager.IsHeroDiscovered = function(self, pid, idx)
  local hs = state.heroStates[idx]
  if hs and hs.discoveredError then error("discovered unavailable") end
  return hs ~= nil and hs.discovered == true
end
heroManager.GetHeroClaimPlayer = function(self, idx)
  local hs = state.heroStates[idx]
  if hs == nil then return -1 end
  if hs.claimError then error("claim unavailable") end
  if hs.claimed == nil then return -1 end
  return hs.claimed
end
heroManager.GetHeroOriginCityID = function(self, idx)
  local hs = state.heroStates[idx]
  if hs == nil or hs.originNil then return nil end
  if hs.originError then error("origin unavailable") end
  return {id = hs.originId}
end
heroManager.GetHeroClassBaseCharges = function(self, idx)
  local hs = state.heroStates[idx]
  if hs and hs.baseChargesError then error("charges unavailable") end
  if hs and hs.baseCharges ~= nil then return hs.baseCharges end
  return 2
end

Game = {
  GetLocalPlayer = function() return 0 end,
  GetCurrentGameTurn = function() return 77 end,
  GetHeroesManager = function()
    if state.managerError then error("manager unavailable") end
    if not state.heroesEnabled then return nil end
    return heroManager
  end,
}

Map = {}
Map.GetPlotByIndex = function(idx)
  local p = state.plots[idx]
  if p == nil then return nil end
  return {GetX = function() return p.x end, GetY = function() return p.y end}
end
PlayersVisibility = {[0] = {IsVisible = function(self, x, y)
  return state.vision[x .. "," .. y] == true
end}}

hashToHero = {}
for _, h in ipairs(heroRows) do hashToHero[h.hash] = h.index end
CityManager = {}
CityManager.CanStartCommand = function(c, cmd, ui, params, results)
  calls.canStart = calls.canStart + 1
  local unitHash = params[CityCommandTypes.PARAM_UNIT_TYPE]
  local hs = state.heroStates[hashToHero[unitHash] or -1]
  if hs and hs.checkError then error("city check unavailable") end
  if hs and hs.canRecall == true then return true end
  local reasons = nil
  if hs and hs.failReasons then reasons = hs.failReasons end
  if reasons then return false, {[CityCommandResults.FAILURE_REASONS] = reasons} end
  return false, nil
end
CityManager.RequestCommand = function() calls.request = calls.request + 1 end

UnitManager = {}
UnitManager.GetUnitTypeBaseLifespan = function(index) return 30 end
UnitManager.CanStartCommand = function(u, hash, p1, p2)
  calls.canStart = calls.canStart + 1
  local spec = u.spec
  if spec and spec.checkError then error("gp check unavailable") end
  if spec and spec.canActivate ~= nil then return spec.canActivate end
  return true
end
UnitManager.CanStartOperation = function(u, hash, exc, params, results)
  calls.canOp = calls.canOp + 1
  lastOperation = {hash = hash, x = params[UnitOperationTypes.PARAM_X], y = params[UnitOperationTypes.PARAM_Y]}
  local spec = u.spec
  if spec and spec.opError then error("operation check unavailable") end
  if spec and spec.canActivate ~= nil then return spec.canActivate end
  return false
end
'''

# reset() must be defined before the fixture body calls it.
_PREFIX = r'''
reset = function()
  state = {
    heroesEnabled = true, managerError = false, diplomacyError = false,
    unitSpecs = {}, otherSpecs = {}, heroStates = {},
    cities = {{id=42, x=4, y=5}},
    citiesError = false, unitsError = false, faith = 250,
    vision = {}, plots = {}, met = nil,
  }
  calls = { canStart = 0, canOp = 0, request = 0, otherUnits = 0 }
  lastOperation = nil
end
'''


@unittest.skipIf(LuaRuntime is None, "optional lupa.lua53 not installed")
class Dynamic(unittest.TestCase):
    def setUp(self):
        self.vm = LuaRuntime()
        self.vm.execute(_PREFIX + _FIXTURE)
        self.api = Mock()
        self.api.session.return_value = GAME
        self.api.lua.side_effect = self.lua

    def lua(self, code, state="InGame"):
        self.assertEqual(state, "InGame")
        lines = []
        self.vm.globals().print = lines.append
        self.vm.execute(code)
        return lines

    def state(self, **kw):
        g = self.vm.globals()
        for k, v in kw.items():
            if isinstance(v, (dict, list)):
                v = self.vm.table_from(v, recursive=True)
            setattr(g.state, k, v)

    def call(self):
        result = plus_heroes.dispatch("get_heroes", {}, self.api)
        json.dumps(result, allow_nan=False)
        return result

    def item(self, result, hero_class):
        rows = [h for h in result["heroes"]["items"] if h["hero_class"] == hero_class]
        self.assertEqual(len(rows), 1)
        return rows[0]

    def test_default_mode_enabled_and_static_definitions(self):
        result = self.call()
        self.assertEqual(result["source"], "InGame")
        self.assertEqual(result["perspective"], "player")
        self.assertEqual(result["turn"], 77)
        self.assertEqual(result["phase"], "PLAYER_TURN")
        self.assertEqual(result["game"]["player"], 0)
        self.assertEqual(self.api.lua.call_args.kwargs, {"state": "InGame"})
        self.assertNotIn("get", self.api.mock_calls[0]._mock_name or "")
        self.api.get.assert_not_called()
        self.api.request.assert_not_called()
        heroes = result["heroes"]
        self.assertIs(heroes["available"], True)
        self.assertIs(heroes["manager_available"], True)
        self.assertEqual(heroes["count"], 12)
        self.assertEqual([h["index"] for h in heroes["items"]], list(range(1, 13)))
        anansi = self.item(result, "HEROCLASS_ANANSI")
        self.assertEqual(anansi["unit_type"], "UNIT_HERO_ANANSI")
        self.assertEqual(anansi["creation_project"], "PROJECT_CREATE_HERO_ANANSI")
        self.assertEqual(anansi["base_lifespan"], 30)
        self.assertEqual(anansi["base_charges"], 2)
        self.assertEqual(anansi["abilities"], ["ABILITY_HERO_IGNORE_FOREST_TERRAIN_COST"])
        self.assertEqual(anansi["commands"], ["UNITCOMMAND_RESOURCE_INSPIRE"])
        self.assertIs(anansi["discovered"], False)
        for key in ("claimed_by", "claimed_by_me", "claimed_by_other", "alive",
                    "origin_city_id", "origin_city_owned", "origin_city", "unit", "recall"):
            self.assertIsNone(anansi[key], key)
        arthur = self.item(result, "HEROCLASS_ARTHUR")
        self.assertEqual(arthur["abilities"], [])
        self.assertEqual(arthur["commands"], ["UNITCOMMAND_TRANSFORM_UNIT"])
        hercules = self.item(result, "HEROCLASS_HERCULES")
        self.assertEqual(hercules["commands"], ["UNITCOMMAND_COMPLETE_DISTRICT", "UNITCOMMAND_DESTROY_DEVELOPMENT"])
        himiko = self.item(result, "HEROCLASS_HIMIKO")
        self.assertEqual(himiko["commands"], ["UNITCOMMAND_GRANT_ENVOY", "UNITCOMMAND_FORCE_LEVY_MILITARY"])
        self.assertEqual(himiko["abilities"], ["ABILITY_HERO_COMBAT_STRENGTH_AOE",
                                              "ABILITY_HERO_ENTER_FOREIGN_LANDS",
                                              "ABILITY_HERO_IGNORE_ALL_TERRAIN_COST"])
        self.assertEqual(self.item(result, "HEROCLASS_WUKONG")["commands"], [])
        gp = result["great_people"]
        self.assertIs(gp["available"], True)
        self.assertEqual(gp["unit_count"], 0)
        self.assertEqual(gp["units"], [])
        self.assertEqual(self.vm.globals().calls.otherUnits, 0)

    def test_hero_claim_origin_lifespan_kit_and_recall(self):
        self.state(
            heroStates={
                1: {"discovered": True, "claimed": 0, "originId": 42, "canRecall": True, "cost": 300},
                2: {"discovered": True, "claimed": -1},
                3: {"discovered": True, "claimed": 0, "originId": 42, "canRecall": True, "cost": 500},
                4: {"discovered": True, "claimed": 0, "originId": 99, "canRecall": True, "cost": 100},
                5: {"discovered": True, "claimed": 1},
                6: {"discovered": True, "discoveredError": True},
                7: {"discovered": True, "claimed": 0, "originId": 42, "canRecall": True, "cost": 250,
                    "baseChargesError": True},
                8: {"discovered": True, "claimed": 0, "originId": 42, "checkError": True, "cost": 300},
                10: {"discovered": True, "claimed": 0, "originNil": True},
                11: {"discovered": True, "claimed": 0, "originId": 42, "canRecall": False, "cost": 400,
                     "failReasons": ["LOC_FAIL_FAITH", "LOC_FAIL_OCC"]},
                12: {"discovered": True, "claimed": 1},
            },
            unitSpecs=[
                {"id": 101, "utype": 11, "x": 3, "y": 4, "moves": 2, "charges": 2, "lifespan": 17},
            ],
            met={1: True},
            otherSpecs={1: [{"id": 555, "utype": 15, "x": 9, "y": 9}]},
        )
        result = self.call()
        calls = self.vm.globals().calls
        self.assertEqual(calls.otherUnits, 0)

        anansi = self.item(result, "HEROCLASS_ANANSI")
        self.assertIs(anansi["discovered"], True)
        self.assertEqual(anansi["claimed_by"], 0)
        self.assertIs(anansi["claimed_by_me"], True)
        self.assertIs(anansi["claimed_by_other"], False)
        self.assertEqual(anansi["origin_city_id"], 42)
        self.assertIs(anansi["origin_city_owned"], True)
        self.assertEqual(anansi["origin_city"], {"x": 4, "y": 5})
        self.assertIs(anansi["alive"], True)
        self.assertEqual(anansi["unit"], {"unit_id": 101, "x": 3, "y": 4, "moves": 2, "charges": 2,
                                          "lifespan_remaining": 17})
        self.assertEqual(anansi["recall"], {"status": "hero_alive", "eligible": False,
                                            "faith_cost": 300, "failure_reasons": []})

        beowulf = self.item(result, "HEROCLASS_BEOWULF")
        self.assertIs(beowulf["alive"], False)
        self.assertIsNone(beowulf["unit"])
        self.assertEqual(beowulf["recall"], {"status": "eligible", "eligible": True,
                                             "faith_cost": 500, "failure_reasons": []})

        hercules = self.item(result, "HEROCLASS_HERCULES")
        self.assertIs(hercules["origin_city_owned"], False)
        self.assertIsNone(hercules["origin_city"])
        self.assertEqual(hercules["recall"]["status"], "origin_city_not_owned")
        self.assertIs(hercules["recall"]["eligible"], False)
        self.assertIsNone(hercules["recall"]["faith_cost"])

        himiko = self.item(result, "HEROCLASS_HIMIKO")
        self.assertEqual(himiko["claimed_by"], 1)
        self.assertIs(himiko["claimed_by_me"], False)
        self.assertIs(himiko["claimed_by_other"], True)
        self.assertIsNone(himiko["alive"])
        self.assertIsNone(himiko["unit"])
        self.assertIsNone(himiko["origin_city_id"])
        self.assertIsNone(himiko["recall"])
        wukong = self.item(result, "HEROCLASS_WUKONG")
        self.assertEqual(wukong["claimed_by"], 1)
        self.assertIsNone(wukong["alive"])
        self.assertIsNone(wukong["recall"])

        sinbad = self.item(result, "HEROCLASS_SINBAD")
        self.assertEqual(sinbad["recall"], {"status": "blocked", "eligible": False, "faith_cost": 400,
                                            "failure_reasons": ["Need more Faith", "City is occupied"]})
        oya = self.item(result, "HEROCLASS_OYA")
        self.assertIsNone(oya["origin_city_id"])
        self.assertIs(oya["origin_city_owned"], False)
        self.assertEqual(oya["recall"]["status"], "origin_city_unknown")
        self.assertIs(oya["recall"]["eligible"], False)
        maui = self.item(result, "HEROCLASS_MAUI")
        self.assertEqual(maui["recall"]["status"], "recall_check_unavailable")
        self.assertIsNone(maui["recall"]["eligible"])
        self.assertEqual(maui["recall"]["faith_cost"], 300)
        self.assertIsNone(maui["unit"])
        hunahpu = self.item(result, "HEROCLASS_HUNAHPU")
        self.assertIsNone(hunahpu["base_charges"])
        self.assertEqual(hunahpu["recall"]["status"], "eligible")
        self.assertEqual(hunahpu["recall"]["faith_cost"], 250)

        arthur = self.item(result, "HEROCLASS_ARTHUR")
        self.assertEqual(arthur["claimed_by"], -1)
        self.assertIs(arthur["claimed_by_me"], False)
        self.assertIs(arthur["claimed_by_other"], False)
        self.assertIsNone(arthur["alive"])
        self.assertIsNone(arthur["recall"])

        hippolyta = self.item(result, "HEROCLASS_HIPPOLYTA")
        self.assertIsNone(hippolyta["discovered"])
        self.assertIsNone(hippolyta["claimed_by"])
        self.assertIsNone(hippolyta["alive"])
        self.assertIsNone(hippolyta["recall"])
        self.assertEqual(hippolyta["commands"], ["UNITCOMMAND_RESTORE_UNIT_MOVES"])
        self.assertEqual(calls.otherUnits, 0)

    def test_undiscovered_hero_reports_nothing_dynamic(self):
        self.state(heroStates={1: {"discovered": False, "claimed": 0, "originId": 42,
                                   "canRecall": True, "cost": 300}},
                   met={0: True})
        anansi = self.item(self.call(), "HEROCLASS_ANANSI")
        self.assertIs(anansi["discovered"], False)
        for key in ("claimed_by", "claimed_by_me", "claimed_by_other", "alive", "origin_city_id",
                    "origin_city_owned", "origin_city", "recall", "unit"):
            self.assertIsNone(anansi[key], key)
        self.assertEqual(self.vm.globals().calls.canStart, 0)

    def test_unmet_opponent_id_hidden_and_their_units_never_read(self):
        self.state(heroStates={5: {"discovered": True, "claimed": 2}},
                   met={}, otherSpecs={2: [{"id": 777, "utype": 15, "x": 9, "y": 9}]})
        himiko = self.item(self.call(), "HEROCLASS_HIMIKO")
        self.assertIsNone(himiko["claimed_by"])
        self.assertIs(himiko["claimed_by_me"], False)
        self.assertIs(himiko["claimed_by_other"], True)
        self.assertIsNone(himiko["alive"])
        self.assertIsNone(himiko["unit"])
        self.assertIsNone(himiko["origin_city_id"])
        self.assertIsNone(himiko["recall"])
        self.assertEqual(self.vm.globals().calls.otherUnits, 0)
        self.state(met={2: True})
        himiko = self.item(self.call(), "HEROCLASS_HIMIKO")
        self.assertEqual(himiko["claimed_by"], 2)
        self.assertIs(himiko["claimed_by_other"], True)
        self.assertIsNone(himiko["alive"])
        self.assertEqual(self.vm.globals().calls.otherUnits, 0)

    def test_mode_disabled_and_manager_unavailable(self):
        self.vm.execute("savedHeroClasses = GameInfo.HeroClasses; state.heroesEnabled = false; "
                        "GameInfo.HeroClasses = nil")
        result = self.call()
        heroes = result["heroes"]
        self.assertIs(heroes["available"], False)
        self.assertIsNone(heroes["manager_available"])
        self.assertEqual(heroes["items"], [])
        self.assertEqual(heroes["count"], 0)
        self.assertIs(result["great_people"]["available"], True)
        self.vm.execute("GameInfo.HeroClasses = savedHeroClasses; state.heroesEnabled = true; "
                        "state.managerError = true")
        heroes = self.call()["heroes"]
        self.assertIs(heroes["available"], True)
        self.assertIs(heroes["manager_available"], False)
        anansi = self.item(self.call(), "HEROCLASS_ANANSI")
        self.assertIsNone(anansi["discovered"])
        self.assertIsNotNone(anansi["base_lifespan"])
        self.assertEqual(anansi["commands"], ["UNITCOMMAND_RESOURCE_INSPIRE"])

    def test_unavailable_reads_are_null_not_guesses(self):
        self.state(
            heroStates={1: {"discovered": True, "claimed": 0, "originId": 42,
                            "canRecall": True, "cost": 300}},
            unitSpecs=[{"id": 201, "utype": 31, "gp": {"individual": 501, "charges": 1,
                                                       "plots": [1001], "canActivate": True}}],
            unitsError=True,
        )
        result = self.call()
        anansi = self.item(result, "HEROCLASS_ANANSI")
        self.assertIsNone(anansi["alive"])
        self.assertIsNone(anansi["unit"])
        self.assertEqual(anansi["recall"]["status"], "alive_unknown")
        self.assertIsNone(anansi["recall"]["eligible"])
        self.assertEqual(anansi["origin_city_id"], 42)
        self.assertIs(anansi["origin_city_owned"], True)
        self.assertIsNone(result["great_people"]["unit_count"])
        self.assertEqual(result["great_people"]["units"], [])

        self.state(unitsError=False, citiesError=True)
        anansi = self.item(self.call(), "HEROCLASS_ANANSI")
        self.assertIsNone(anansi["origin_city_owned"])
        self.assertIsNone(anansi["origin_city"])
        self.assertEqual(anansi["recall"]["status"], "origin_city_lookup_unavailable")
        self.assertIsNone(anansi["recall"]["eligible"])

    def test_great_people_activation_candidates_and_charges(self):
        self.state(
            unitSpecs=[
                {"id": 201, "utype": 31, "x": 6, "y": 7, "moves": 1, "charges": 1,
                 "gp": {"individual": 501, "charges": 2, "plots": [1001, 1002, 1003], "canActivate": True}},
                {"id": 202, "utype": 32, "x": 6, "y": 7, "moves": 1, "charges": 1,
                 "gp": {"individual": 502, "charges": 1, "plotsError": True, "canActivate": False}},
                {"id": 203, "utype": 33, "x": 6, "y": 7},
                {"id": 204, "utype": 34, "x": 6, "y": 7,
                 "gp": {"isPerson": False, "individual": 503, "charges": 1}},
                {"id": 205, "utype": 34, "x": 8, "y": 9, "moves": 1, "charges": 2,
                 "gp": {"individual": 504, "charges": 1, "plots": []}},
                {"id": 206, "utype": 31, "x": 8, "y": 9, "moves": 0, "movesError": True,
                 "chargesError": True, "checkError": True,
                 "gp": {"individual": 501, "charges": 1, "chargesError": True, "plots": [1001]}},
            ],
            vision={"1,2": True, "5,6": True},
            plots={1001: {"x": 1, "y": 2}, 1002: {"x": 4, "y": 4},
                   1003: {"x": 5, "y": 6}, 1004: {"x": 9, "y": 9}},
        )
        result = self.call()
        gp = result["great_people"]
        self.assertEqual(gp["unit_count"], 4)
        rows = {u["unit_id"]: u for u in gp["units"]}
        self.assertEqual(sorted(rows), [201, 202, 205, 206])
        self.assertIsNotNone(rows[201]["can_activate"])

        scientist = rows[201]
        self.assertEqual(scientist["unit_type"], "UNIT_GREAT_SCIENTIST")
        self.assertEqual(scientist["great_person_class"], "GREAT_PERSON_CLASS_SCIENTIST")
        self.assertEqual(scientist["individual"], "GREAT_PERSON_INDIVIDUAL_ISAAC_NEWTON")
        self.assertEqual(scientist["individual_name"], "Isaac Newton")
        self.assertEqual((scientist["x"], scientist["y"], scientist["moves"]), (6, 7, 1))
        self.assertEqual(scientist["action_charges"], 2)
        self.assertEqual(scientist["unit_action_charges"], 1)
        self.assertEqual(scientist["activation_mode"], "activate_great_person")
        self.assertIs(scientist["can_activate"], True)
        self.assertIs(scientist["tile_highlighting"], True)
        self.assertIs(scientist["activation_plots_known"], True)
        self.assertEqual(scientist["activation_plots"], [{"x": 1, "y": 2}, {"x": 5, "y": 6}])
        self.assertEqual(scientist["activation_plot_count"], 2)

        prophet = rows[202]
        self.assertEqual(prophet["unit_type"], "UNIT_GREAT_PROPHET")
        self.assertEqual(prophet["activation_mode"], "found_religion")
        self.assertIs(prophet["can_activate"], False)
        self.assertIs(prophet["tile_highlighting"], False)
        self.assertIs(prophet["activation_plots_known"], False)
        self.assertIsNone(prophet["activation_plots"])
        self.assertIsNone(prophet["activation_plot_count"])
        self.assertEqual(prophet["action_charges"], 1)
        operation = self.vm.globals().lastOperation
        self.assertEqual(operation.hash, 7101)
        self.assertEqual((operation.x, operation.y), (6, 7))

        engineer = rows[205]
        self.assertEqual(engineer["unit_type"], "UNIT_GREAT_ENGINEER")
        self.assertIs(engineer["can_activate"], True)
        self.assertIs(engineer["tile_highlighting"], False)
        self.assertIs(engineer["activation_plots_known"], True)
        self.assertEqual(engineer["activation_plots"], [])
        self.assertEqual(engineer["activation_plot_count"], 0)

        unknown = rows[206]
        self.assertIsNone(unknown["moves"])
        self.assertIsNone(unknown["action_charges"])
        self.assertIsNone(unknown["unit_action_charges"])
        self.assertIsNone(unknown["can_activate"])
        self.assertEqual(unknown["activation_plots"], [{"x": 1, "y": 2}])
