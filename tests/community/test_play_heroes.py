"""Offline checks for play_heroes: SPECS shape, static Lua contract, and the
spliced LUA executed under a local Lua 5.3 fixture (lupa.lua53).

Install the test extra. No game, HTTP, Tuner or file writes.
"""
import re

import pytest

from civ_mcp import play_heroes
from civ_mcp.play_heroes import SPECS, LUA

lua53 = pytest.importorskip("lupa.lua53")


# action -> (hero class index, unit index, unit command type, command hash)
HEROES = {
    "resource_inspire": (1, 11, "UNITCOMMAND_RESOURCE_INSPIRE", 9009),
    "transform_unit": (2, 12, "UNITCOMMAND_TRANSFORM_UNIT", 9002),
    "kill_weaker_unit": (3, 13, "UNITCOMMAND_KILL_WEAKER_UNIT", 9001),
    "complete_district": (4, 14, "UNITCOMMAND_COMPLETE_DISTRICT", 9007),
    "destroy_development": (4, 14, "UNITCOMMAND_DESTROY_DEVELOPMENT", 9008),
    "grant_envoy": (5, 15, "UNITCOMMAND_GRANT_ENVOY", 9005),
    "force_levy_military": (5, 15, "UNITCOMMAND_FORCE_LEVY_MILITARY", 9006),
    "restore_unit_moves": (6, 16, "UNITCOMMAND_RESTORE_UNIT_MOVES", 9003),
    "create_random_resource": (8, 18, "UNITCOMMAND_CREATE_RANDOM_RESOURCE", 9011),
    "area_damage_heal": (10, 20, "UNITCOMMAND_AREA_DAMAGE_HEAL", 9010),
    "naval_gold_raid": (11, 21, "UNITCOMMAND_NAVAL_GOLD_RAID", 9004),
}
TARGETED = {"kill_weaker_unit", "transform_unit", "restore_unit_moves", "naval_gold_raid"}


def test_specs_cover_the_official_eleven_commands_and_recall():
    assert set(SPECS) == set(HEROES) | {"recall_hero"}
    for action, params in SPECS.items():
        assert isinstance(params, dict) and params
        assert {"boot", "turn", "action"}.isdisjoint(params)
        for name, kind in params.items():
            assert name.isidentifier() and kind in {"int", "type", "text"}
    for action in TARGETED:
        assert SPECS[action] == {"unit_id": "int", "target_x": "int", "target_y": "int"}
    for action in set(HEROES) - TARGETED:
        assert SPECS[action] == {"unit_id": "int"}
    assert SPECS["recall_hero"] == {"hero_class": "type"}


def test_lua_static_contract():
    code = LUA
    lua53.LuaRuntime().compile("local function run()\n" + code + "\nend")
    # Three official routes, each behind a single `if execute then`.
    assert code.count("if execute then") == 3
    assert code.count("CityManager.RequestCommand(") == 1
    assert code.count("UnitManager.RequestCommand(") == 2
    assert code.count("if reading then return end") == 2
    # Prior state is put first in each branch, reading returns before preflight.
    first = code.index("if reading then return end")
    second = code.index("if reading then return end", first + 1)
    recall_puts = code.index('heroEmit("action", "recall_hero")')
    unit_puts = code.index('heroEmit("action", a.action)')
    assert recall_puts < first < code.index("CityManager.CanStartCommand(")
    assert first < unit_puts < second < code.index("UnitManager.CanStartCommand(")
    # Every request is preceded by its own CanStart check and only runs if execute.
    checks = [
        code.index("CityManager.CanStartCommand(originCity, CityCommandTypes.PURCHASE, false, params, true)"),
        code.index("UnitManager.CanStartCommand(u, cmdRow.Hash, targetParams) == true, blocked)"),
        code.index("UnitManager.CanStartCommand(u, cmdRow.Hash, false, true) == true, blocked)"),
    ]
    requests = [
        code.index("if execute then\n        params[CityCommandTypes.PARAM_MILITARY_FORMATION_TYPE] = formation\n        CityManager.RequestCommand("),
        code.index("if execute then UnitManager.RequestCommand(u, cmdRow.Hash, targetParams) end"),
        code.index("if execute then UnitManager.RequestCommand(u, cmdRow.Hash) end"),
    ]
    assert checks[0] < requests[0] and checks[1] < requests[1] and checks[2] < requests[2]
    for token in ("changeGoldBalance", "ChangeGoldBalance", "SetProperty", "FinishMoves",
                  "SetDamage", "DeleteUnit", "SpawnUnit", "UI.Request", "RequestOperation",
                  "RequestPlayerOperation"):
        assert token not in code
    # No string interpolation of arguments: everything goes through validated `a`.
    assert not re.search(r'"[^"\n]*"\s*\.\.\s*a\.', code)


_FIXTURE = r'''
state = {
  execute = false, reading = false, allowed = true, visible = true,
  width = 10, height = 10,
  heroClass = 1, unitType = 11, unitId = 101, unitX = 2, unitY = 3,
  unitMissing = false,
  claimed = 0, originId = 42, originIdNil = false, originOwned = true,
  canRecall = true, noManager = false, cityCheckError = false, checkError = false,
  otherUnitType = -1, cost = 300, a = {}, myUnits = nil,
  failReasons = {"LOC_REASON_ONE"},
}
calls = { checked = 0, sent = 0, canCity = 0, otherUnits = 0 }
lastCall = nil

UnitCommandTypes = {PARAM_X = "PARAM_X", PARAM_Y = "PARAM_Y"}
CityCommandTypes = {PURCHASE = 41, PARAM_UNIT_TYPE = "PARAM_UNIT_TYPE",
                    PARAM_YIELD_TYPE = "PARAM_YIELD_TYPE",
                    PARAM_MILITARY_FORMATION_TYPE = "PARAM_MILITARY_FORMATION_TYPE"}
CityCommandResults = {FAILURE_REASONS = "FAILURE_REASONS"}
MilitaryFormationTypes = {STANDARD_MILITARY_FORMATION = 1}
UnitPropertyKeys = {LifespanRemaining = "LIFESPAN_REMAINING"}

local function snapParams(p)
  if type(p) ~= "table" then return nil end
  return {x = p[UnitCommandTypes.PARAM_X], y = p[UnitCommandTypes.PARAM_Y],
          unit = p[CityCommandTypes.PARAM_UNIT_TYPE], faith = p[CityCommandTypes.PARAM_YIELD_TYPE],
          formation = p[CityCommandTypes.PARAM_MILITARY_FORMATION_TYPE]}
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
local heroClasses, units, classCommandRows = {}, {}, {}
for _, h in ipairs(heroRows) do
  local row = {Index = h.index, HeroClassType = h.cls, UnitType = h.unit,
               CreationProjectType = "PROJECT_CREATE_" .. h.cls:sub(11), Name = "LOC_" .. h.unit .. "_NAME"}
  heroClasses[h.index] = row
  heroClasses[h.cls] = row
  local unitRow = {Index = h.unitIndex, UnitType = h.unit, Hash = h.hash}
  units[h.unitIndex] = unitRow
  units[h.unit] = unitRow
  classCommandRows[h.index] = {}
  for _, name in ipairs(h.commands) do
    classCommandRows[h.index][#classCommandRows[h.index] + 1] =
      {HeroClassType = h.cls, UnitCommandType = name}
  end
end
local heroCommandRows = {
  {"UNITCOMMAND_KILL_WEAKER_UNIT", 9001, "INTERFACEMODE_KILL_WEAKER_UNIT"},
  {"UNITCOMMAND_TRANSFORM_UNIT", 9002, "INTERFACEMODE_TRANSFORM_UNIT"},
  {"UNITCOMMAND_RESTORE_UNIT_MOVES", 9003, "INTERFACEMODE_RESTORE_UNIT_MOVES"},
  {"UNITCOMMAND_NAVAL_GOLD_RAID", 9004, "INTERFACEMODE_NAVAL_GOLD_RAID"},
  {"UNITCOMMAND_GRANT_ENVOY", 9005},
  {"UNITCOMMAND_FORCE_LEVY_MILITARY", 9006},
  {"UNITCOMMAND_COMPLETE_DISTRICT", 9007},
  {"UNITCOMMAND_DESTROY_DEVELOPMENT", 9008},
  {"UNITCOMMAND_RESOURCE_INSPIRE", 9009},
  {"UNITCOMMAND_AREA_DAMAGE_HEAL", 9010},
  {"UNITCOMMAND_CREATE_RANDOM_RESOURCE", 9011},
}
local unitCommands = {}
for _, r in ipairs(heroCommandRows) do
  unitCommands[r[1]] = {CommandType = r[1], Hash = r[2], InterfaceMode = r[3]}
end
GameInfo = {
  HeroClasses = setmetatable(heroClasses, {__call = function()
    local i = 0
    return function() i = i + 1; return heroClasses[i] end
  end}),
  Units = units,
  UnitCommands = unitCommands,
  HeroClassUnitCommands = function()
    local rows = classCommandRows[state.heroClass] or {}
    local i = 0
    return function() i = i + 1; return rows[i] end
  end,
  Yields = {YIELD_FAITH = {Index = 3}},
}

unitObj = {
  GetID = function() return state.unitId end,
  GetType = function() return state.unitType end,
  GetX = function() return state.unitX end,
  GetY = function() return state.unitY end,
  GetHeroClassType = function() return state.heroClass end,
  GetMovesRemaining = function() return 2 end,
  GetActionCharges = function() return 2 end,
  GetProperty = function(self, k) return 17 end,
  GetName = function() return "Hero" end,
}
originCity = {
  GetID = function() return state.originId end,
  GetX = function() return 4 end,
  GetY = function() return 5 end,
  GetGold = function() return {GetPurchaseCost = function(self, y, h, f) return state.cost end} end,
}
playerObj = {
  GetReligion = function() return {GetFaithBalance = function() return 250 end} end,
  GetUnits = function() return {Members = function() return ipairs(state.myUnits or {}) end} end,
}
local otherUnits = {}
local otherProxy = {GetType = function() return state.otherUnitType end}
otherUnits[1] = {otherProxy}
Players = setmetatable({}, {__index = function(_, id)
  if id == 0 then return playerObj end
  return {GetUnits = function()
    calls.otherUnits = calls.otherUnits + 1
    return {Members = function() return ipairs(otherUnits[id] or {}) end}
  end}
end})

local heroManager = {
  GetHeroClaimPlayer = function(self, idx) return state.claimed end,
  GetHeroOriginCityID = function(self, idx)
    if state.originIdNil then return nil end
    return {id = state.originId}
  end,
  IsHeroDiscovered = function(self, p, idx) return true end,
  GetHeroClassBaseCharges = function(self, idx) return 2 end,
}
Game = {GetHeroesManager = function() if state.noManager then return nil end return heroManager end}

Map = {
  GetGridSize = function() return state.width, state.height end,
  GetPlot = function(x, y)
    if x < 0 or y < 0 or x >= state.width or y >= state.height then return nil end
    return {GetX = function() return x end, GetY = function() return y end}
  end,
}
PlayersVisibility = {[0] = {IsVisible = function(self, x, y) return state.visible end}}
Locale = {Lookup = function(s)
  if s == "LOC_REASON_ONE" then return "Not enough Faith" end
  if s == "LOC_REASON_TWO" then return "Origin city | occupied" end
  return s
end}

UnitManager = {
  GetUnitTypeBaseLifespan = function(index) return 30 end,
  CanStartCommand = function(u, hash, p1, p2)
    calls.checked = calls.checked + 1
    if state.checkError then error("engine unavailable") end
    local mode = "other"
    if type(p1) == "table" then mode = "params"
    elseif p1 == false and p2 == true then mode = "strict"
    elseif p1 == nil and p2 == nil then mode = "loose" end
    lastCall = {kind = "unitCheck", hash = hash, mode = mode, params = snapParams(p1)}
    return state.allowed
  end,
  RequestCommand = function(u, hash, p1, p2)
    calls.sent = calls.sent + 1
    local mode = "none"
    if type(p1) == "table" then mode = "params" elseif p1 ~= nil then mode = "other" end
    lastCall = {kind = "unitRequest", hash = hash, mode = mode, params = snapParams(p1)}
  end,
}
CityManager = {
  CanStartCommand = function(c, cmd, ui, params, results)
    calls.canCity = calls.canCity + 1
    if state.cityCheckError then error("city engine unavailable") end
    lastCall = {kind = "cityCheck", cmd = cmd,
                mode = tostring(ui) .. "," .. tostring(results), params = snapParams(params)}
    if state.canRecall then return true end
    return false, {[CityCommandResults.FAILURE_REASONS] = state.failReasons}
  end,
  RequestCommand = function(c, cmd, params)
    calls.sent = calls.sent + 1
    lastCall = {kind = "cityRequest", cmd = cmd,
                mode = type(params) == "table" and "params" or "none", params = snapParams(params)}
  end,
}
'''

_HARNESS = r'''
local function safe(f) local ok, v = pcall(f); if ok then return v end; return nil end
local puts = {}
local function put(k, v) puts[#puts + 1] = tostring(k) .. "=" .. tostring(v) end
local function check(cond, code) if not cond then error(code, 0) end end
local function unit(id)
  if id ~= nil and not state.unitMissing and id == state.unitId then return unitObj end
  return nil
end
local function city(id)
  if not state.originIdNil and state.originOwned and id == state.originId then return originCity end
  return nil
end
local a = state.a
local me = 0
local player = Players[0]
local execute = state.execute
local reading = state.reading
local function run()
''' + LUA + r'''
end
local ok, err = pcall(run)
heroResult = {ok = ok, err = err, puts = puts}
'''


@pytest.fixture
def vm():
    runtime = lua53.LuaRuntime()
    runtime.execute(_FIXTURE)
    return runtime


def arm(runtime, action, **args):
    payload = {"action": action}
    payload.update(args)
    runtime.globals().state.a = runtime.table_from(payload)


def run(runtime, action=None, execute=False, reading=False, **args):
    g = runtime.globals()
    if action is not None:
        arm(runtime, action, **args)
    g.state.execute = execute
    g.state.reading = reading
    runtime.execute(_HARNESS)
    return g.heroResult


def observed(result):
    out = {}
    puts = result.puts
    for i in range(1, len(puts) + 1):
        key, _, value = puts[i].partition("=")
        out[key] = value
    return out


def as_hero(runtime, action):
    cls, unit_type, _, _ = HEROES[action]
    runtime.globals().state.heroClass = cls
    runtime.globals().state.unitType = unit_type


@pytest.mark.parametrize("action", sorted(HEROES))
def test_command_preview_execute_and_engine_veto(vm, action):
    _, _, command, hash_ = HEROES[action]
    as_hero(vm, action)
    args = {"unit_id": 101}
    if action in TARGETED:
        args.update(target_x=4, target_y=5)
    g = vm.globals()

    result = run(vm, action, execute=False, **args)
    assert result.ok, result.err
    assert g.calls.checked == 1 and g.calls.sent == 0
    assert g.lastCall.kind == "unitCheck" and g.lastCall.hash == hash_
    if action in TARGETED:
        assert g.lastCall.mode == "params"
        assert (g.lastCall.params.x, g.lastCall.params.y) == (4, 5)
    else:
        assert g.lastCall.mode == "strict" and g.lastCall.params is None
    seen = observed(result)
    assert seen["command"] == command and seen["unit_found"] == "true"
    assert seen["unit_id"] == "101" and seen["unit_type"].startswith("UNIT_HERO_")
    assert seen["hero_class_index"] == str(HEROES[action][0]) and seen["command"] == command
    assert seen["x"] == "2" and seen["y"] == "3" and seen["moves"] == "2" and seen["charges"] == "2"
    assert seen["lifespan_remaining"] == "17" and seen["base_lifespan"] == "30"
    if action in TARGETED:
        assert seen["target_visible"] == "true" and seen["target_plot_found"] == "true"
        assert seen["target_params"] == "true"

    result = run(vm, action, execute=True, **args)
    assert result.ok, result.err
    assert g.calls.checked == 2 and g.calls.sent == 1
    assert g.lastCall.kind == "unitRequest" and g.lastCall.hash == hash_
    assert g.lastCall.mode == ("params" if action in TARGETED else "none")

    g.state.allowed = False
    result = run(vm, action, execute=True, **args)
    assert result.ok is False and result.err == "CANNOT_" + action.upper()
    assert g.calls.sent == 1


@pytest.mark.parametrize("action", sorted(HEROES))
def test_reading_never_calls_engine_even_if_execute(vm, action):
    as_hero(vm, action)
    g = vm.globals()
    g.state.checkError = True
    args = {"unit_id": 101}
    if action in TARGETED:
        args.update(target_x=4, target_y=5)
    result = run(vm, action, execute=True, reading=True, **args)
    assert result.ok, result.err
    assert g.calls.checked == 0 and g.calls.sent == 0
    seen = observed(result)
    assert seen["action"] == action and seen["unit_found"] == "true"
    assert "charges" in seen and "lifespan_remaining" in seen


@pytest.mark.parametrize("action,change,error", [
    ("kill_weaker_unit", "state.visible = false", "TARGET_NOT_VISIBLE"),
    ("kill_weaker_unit", "state.width = 4", "TARGET_OUT_OF_BOUNDS"),
    ("kill_weaker_unit", "state.height = 5", "TARGET_OUT_OF_BOUNDS"),
    ("kill_weaker_unit", "state.unitMissing = true", "UNIT_NOT_FOUND_OR_NOT_LOCAL"),
    ("kill_weaker_unit", "state.heroClass = -1", "NOT_HERO"),
    ("kill_weaker_unit", "state.unitType = 11", "HERO_CLASS_MISMATCH"),
    ("kill_weaker_unit", "state.heroClass = 1; state.unitType = 11", "HERO_COMMAND_NOT_AVAILABLE"),
    ("kill_weaker_unit", "state.heroClass = 7; state.unitType = 17", "HERO_COMMAND_NOT_AVAILABLE"),
    ("resource_inspire", "state.heroClass = 3; state.unitType = 13", "HERO_COMMAND_NOT_AVAILABLE"),
])
def test_bad_hero_or_target_blocks_before_engine(vm, action, change, error):
    as_hero(vm, action)
    vm.execute(change)
    args = {"unit_id": 101}
    if action in TARGETED:
        args.update(target_x=4, target_y=5)
    result = run(vm, action, execute=True, **args)
    assert result.ok is False and result.err == error
    g = vm.globals()
    assert g.calls.checked == 0 and g.calls.sent == 0


def test_missing_unit_reading_reports_unit_found_false(vm):
    as_hero(vm, "kill_weaker_unit")
    vm.globals().state.unitMissing = True
    result = run(vm, "kill_weaker_unit", reading=True, unit_id=101, target_x=4, target_y=5)
    assert result.ok, result.err
    seen = observed(result)
    assert seen["unit_found"] == "false" and seen["command"] == "UNITCOMMAND_KILL_WEAKER_UNIT"


def test_unknown_action_is_rejected(vm):
    result = run(vm, "declare_war", execute=True, unit_id=101)
    assert result.ok is False and result.err == "UNKNOWN_HERO_ACTION"


def recall(vm, execute=False, reading=False, hero_class="HEROCLASS_ANANSI", **overrides):
    g = vm.globals()
    g.state.heroClass = 1
    g.state.unitType = 11
    g.state.claimed = 0
    for key, value in overrides.items():
        g.state[key] = value
    return run(vm, "recall_hero", execute=execute, reading=reading, hero_class=hero_class)


def test_recall_preview_execute_and_veto(vm):
    g = vm.globals()
    result = recall(vm)
    assert result.ok, result.err
    assert g.calls.canCity == 1 and g.calls.sent == 0
    assert g.lastCall.kind == "cityCheck" and g.lastCall.cmd == 41 and g.lastCall.mode == "false,true"
    p = g.lastCall.params
    assert (p.unit, p.faith, p.formation) == (1101, 3, None)
    seen = observed(result)
    assert seen["action"] == "recall_hero" and seen["heroes_manager"] == "true"
    assert seen["hero_class"] == "HEROCLASS_ANANSI" and seen["hero_unit_type"] == "UNIT_HERO_ANANSI"
    assert seen["claimed_by"] == "0" and seen["claimed_by_me"] == "true"
    assert seen["origin_city_id"] == "42" and seen["origin_city_owned"] == "true"
    assert seen["origin_city_x"] == "4" and seen["origin_city_y"] == "5"
    assert seen["alive"] == "false" and seen["faith_cost"] == "300" and seen["faith_balance"] == "250"
    assert seen["recall_status"] == "eligible" and seen["can_recall"] == "true"

    result = recall(vm, execute=True)
    assert result.ok, result.err
    assert g.calls.canCity == 2 and g.calls.sent == 1
    assert g.lastCall.kind == "cityRequest" and g.lastCall.cmd == 41 and g.lastCall.mode == "params"
    p = g.lastCall.params
    assert (p.unit, p.faith, p.formation) == (1101, 3, 1)

    g.state.canRecall = False
    g.state.failReasons = vm.table_from(["LOC_REASON_ONE", "LOC_REASON_TWO"])
    result = recall(vm, execute=True)
    assert result.ok is False and result.err == "CANNOT_RECALL"
    assert g.calls.sent == 1
    seen = observed(result)
    assert seen["recall_status"] == "blocked" and seen["can_recall"] == "false"
    assert seen["recall_failure_1"] == "Not enough Faith"
    assert seen["recall_failure_2"] == "Origin city   occupied"


def test_recall_reading_never_calls_engine(vm):
    g = vm.globals()
    g.state.cityCheckError = True
    result = recall(vm, execute=True, reading=True)
    assert result.ok, result.err
    assert g.calls.canCity == 0 and g.calls.sent == 0
    seen = observed(result)
    assert seen["claimed_by"] == "0" and seen["origin_city_id"] == "42" and seen["faith_cost"] == "300"
    assert seen["alive"] == "false" and seen["origin_city_owned"] == "true"
    assert "can_recall" not in seen and "recall_status" not in seen


@pytest.mark.parametrize("overrides,error", [
    ({"noManager": True}, "HEROES_MODE_UNAVAILABLE"),
    ({"claimed": 1}, "HERO_NOT_CLAIMED_BY_ME"),
    ({"originIdNil": True}, "ORIGIN_CITY_UNKNOWN"),
    ({"originOwned": False}, "ORIGIN_CITY_NOT_OWNED"),
    ({"cityCheckError": True}, "CANNOT_RECALL"),
])
def test_recall_guards(vm, overrides, error):
    result = recall(vm, execute=True, **overrides)
    assert result.ok is False and result.err == error
    assert vm.globals().calls.sent == 0


def test_recall_unknown_hero_class(vm):
    result = recall(vm, execute=True, hero_class="HEROCLASS_NOPE")
    assert result.ok is False and result.err == "UNKNOWN_HERO_CLASS"
    assert vm.globals().calls.canCity == 0


def test_recall_claimed_by_other_reports_alive_without_origin_or_recall(vm):
    g = vm.globals()
    result = recall(vm, reading=True, claimed=1)
    assert result.ok, result.err
    seen = observed(result)
    assert seen["claimed_by_me"] == "false" and "claimed_by" not in seen
    assert "alive" not in seen and "origin_city_id" not in seen
    assert "can_recall" not in seen and "recall_status" not in seen
    result = recall(vm, reading=True, claimed=1, otherUnitType=11)
    assert "alive" not in observed(result)
    result = recall(vm, execute=True, claimed=1)
    assert result.ok is False and result.err == "HERO_NOT_CLAIMED_BY_ME"
    assert g.calls.canCity == 0 and g.calls.sent == 0
    # Strict local view: another player's unit list is never touched.
    assert g.calls.otherUnits == 0


def test_recall_living_own_hero_is_blocked(vm):
    vm.execute('''
    state.myUnits = {{GetID=function() return 101 end, GetX=function() return 2 end,
        GetY=function() return 3 end, GetType=function() return 11 end}}
    ''')
    result = recall(vm, execute=True)
    assert result.ok is False and result.err == "HERO_ALREADY_ALIVE"
    seen = observed(result)
    assert seen["alive"] == "true" and "can_recall" not in seen
    assert vm.globals().calls.canCity == 0 and vm.globals().calls.sent == 0
