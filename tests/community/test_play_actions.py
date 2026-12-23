"""Offline checks for play_actions in the host run() template (lupa.lua53)."""
import re

import pytest

from civ_mcp.play_actions import LUA, SPECS
from civ_mcp import play_orders


EXPECTED = {
    "excavate": {"unit_id": "int"},
    "evangelize_belief": {"unit_id": "int"},
    "religious_heal": {"unit_id": "int"},
    "convert_barbarians": {"unit_id": "int"},
    "plant_forest": {"unit_id": "int"},
    "clear_contamination": {"unit_id": "int"},
    "retrain": {"unit_id": "int"},
    "cause_disaster": {"unit_id": "int"},
    "condemn_heretic": {"unit_id": "int"},
    "plunder_trade_route": {"unit_id": "int"},
    "district_production": {"unit_id": "int"},
    "wonder_production": {"unit_id": "int"},
    "harvest_wonder": {"unit_id": "int"},
    "project_production": {"unit_id": "int"},
    "building_production": {"unit_id": "int"},
    "release_levy": {"unit_id": "int"},
    "spread_dissent": {"unit_id": "int"},
    "paradrop": {"unit_id": "int", "target_x": "int", "target_y": "int"},
    "move_jump": {"unit_id": "int", "target_x": "int", "target_y": "int"},
    "priority_target": {"unit_id": "int", "target_x": "int", "target_y": "int"},
    "soothsayer_sacrifice": {"unit_id": "int", "target_x": "int", "target_y": "int"},
    "build_improvement_adjacent": {
        "unit_id": "int", "improvement": "type", "target_x": "int", "target_y": "int",
    },
    "spy_zombify": {"unit_id": "int"},
}

# action -> (official kind, row Hash, target coords or None, improvement Hash or None)
CASES = {
    "excavate": ("operation", 2001, None, None),
    "evangelize_belief": ("operation", 2002, None, None),
    "religious_heal": ("operation", 2003, None, None),
    "convert_barbarians": ("operation", 2004, None, None),
    "plant_forest": ("operation", 2005, None, None),
    "clear_contamination": ("operation", 2006, None, None),
    "retrain": ("operation", 2007, None, None),
    "cause_disaster": ("operation", 2008, None, None),
    "condemn_heretic": ("command", 1001, None, None),
    "plunder_trade_route": ("command", 1002, None, None),
    "district_production": ("command", 1003, None, None),
    "wonder_production": ("command", 1004, None, None),
    "harvest_wonder": ("command", 1005, None, None),
    "project_production": ("command", 1006, None, None),
    "building_production": ("command", 1007, None, None),
    "release_levy": ("command", 1008, None, None),
    "spread_dissent": ("command", 1009, None, None),
    "paradrop": ("command", 1010, (3, 4), None),
    "move_jump": ("command", 1011, (3, 4), None),
    "priority_target": ("command", 1012, (3, 4), None),
    "soothsayer_sacrifice": ("operation", 2009, (3, 4), None),
    "build_improvement_adjacent": ("operation", 2010, (3, 4), 501),
    "spy_zombify": ("operation", 2011, None, None),
}


def test_specs_contract_and_host_registry():
    assert SPECS == EXPECTED
    for action, params in SPECS.items():
        assert re.fullmatch(r"[a-z][a-z0-9_]*", action)
        assert isinstance(params, dict) and params
        assert not {"boot", "turn", "action"} & params.keys()
        assert set(params.values()) <= {"int", "type", "text"}
    assert isinstance(LUA, str) and LUA.strip()
    assert LUA.count("UnitManager.Request") == LUA.count("if execute then") == 6
    assert all(LUA.count(f'"{name}"') or LUA.count(f" {name} =") for name in SPECS)
    assert "print(" not in LUA and "DECLARE_WAR" not in LUA
    registry = play_orders.modules()
    assert registry["excavate"][:2] == ("actions", SPECS["excavate"])
    assert registry["paradrop"][:2] == ("actions", SPECS["paradrop"])


def _order(action):
    order = {"boot": "a" * 24, "turn": 12, "action": action, "unit_id": 77}
    for key in SPECS[action]:
        if key == "unit_id":
            continue
        if key == "improvement":
            order[key] = "IMPROVEMENT_FARM"
        elif key == "target_x":
            order[key] = 3
        elif key == "target_y":
            order[key] = 4
    return order


_STUB = r'''
me = 0
allow_command, allow_operation = true, true
visible = true
sent, sent_kind, sent_hash, sent_params = 0, nil, nil, nil
cmd_plots, cmd_mods, op_plots = {43}, {"IS_TARGET"}, {43}
local function row(t, h, mode) return {CommandType=t, OperationType=t, Type=t, Hash=h, InterfaceMode=mode} end
GameInfo = {
  Units = {[31] = {UnitType="UNIT_ARCHAEOLOGIST"}},
  Improvements = {IMPROVEMENT_FARM={ImprovementType="IMPROVEMENT_FARM", Hash=501}},
  UnitCommands = {
    UNITCOMMAND_CONDEMN_HERETIC=row("UNITCOMMAND_CONDEMN_HERETIC",1001),
    UNITCOMMAND_PLUNDER_TRADE_ROUTE=row("UNITCOMMAND_PLUNDER_TRADE_ROUTE",1002),
    UNITCOMMAND_DISTRICT_PRODUCTION=row("UNITCOMMAND_DISTRICT_PRODUCTION",1003),
    UNITCOMMAND_WONDER_PRODUCTION=row("UNITCOMMAND_WONDER_PRODUCTION",1004),
    UNITCOMMAND_HARVEST_WONDER=row("UNITCOMMAND_HARVEST_WONDER",1005),
    UNITCOMMAND_PROJECT_PRODUCTION=row("UNITCOMMAND_PROJECT_PRODUCTION",1006),
    UNITCOMMAND_BUILDING_PRODUCTION=row("UNITCOMMAND_BUILDING_PRODUCTION",1007),
    UNITCOMMAND_RELEASE_LEVY=row("UNITCOMMAND_RELEASE_LEVY",1008),
    UNITCOMMAND_SPREAD_DISSENT=row("UNITCOMMAND_SPREAD_DISSENT",1009),
    UNITCOMMAND_PARADROP=row("UNITCOMMAND_PARADROP",1010,"INTERFACEMODE_PARADROP"),
    UNITCOMMAND_MOVE_JUMP=row("UNITCOMMAND_MOVE_JUMP",1011,"INTERFACEMODE_MOVE_JUMP"),
    UNITCOMMAND_PRIORITY_TARGET=row("UNITCOMMAND_PRIORITY_TARGET",1012,"INTERFACEMODE_PRIORITY_TARGET"),
  },
  UnitOperations = {
    UNITOPERATION_EXCAVATE=row("UNITOPERATION_EXCAVATE",2001),
    UNITOPERATION_EVANGELIZE_BELIEF=row("UNITOPERATION_EVANGELIZE_BELIEF",2002),
    UNITOPERATION_RELIGIOUS_HEAL=row("UNITOPERATION_RELIGIOUS_HEAL",2003),
    UNITOPERATION_CONVERT_BARBARIANS=row("UNITOPERATION_CONVERT_BARBARIANS",2004),
    UNITOPERATION_PLANT_FOREST=row("UNITOPERATION_PLANT_FOREST",2005),
    UNITOPERATION_CLEAR_CONTAMINATION=row("UNITOPERATION_CLEAR_CONTAMINATION",2006),
    UNITOPERATION_RETRAIN=row("UNITOPERATION_RETRAIN",2007),
    UNITOPERATION_CAUSE_DISASTER=row("UNITOPERATION_CAUSE_DISASTER",2008),
    UNITOPERATION_SOOTHSAYER_SACRIFICE=row("UNITOPERATION_SOOTHSAYER_SACRIFICE",2009,"INTERFACEMODE_SACRIFICE_SELECTION"),
    UNITOPERATION_BUILD_IMPROVEMENT_ADJACENT=row("UNITOPERATION_BUILD_IMPROVEMENT_ADJACENT",2010,"INTERFACEMODE_BUILD_IMPROVEMENT_ADJACENT"),
    UNITOPERATION_SPY_ZOMBIFY=row("UNITOPERATION_SPY_ZOMBIFY",2011,"INTERFACEMODE_SPY_CHOOSE_MISSION"),
  },
}
UnitCommandTypes = {PARAM_X="cmd_x", PARAM_Y="cmd_y"}
UnitOperationTypes = {PARAM_X="op_x", PARAM_Y="op_y", PARAM_IMPROVEMENT_TYPE="imp"}
UnitCommandResults = {PLOTS="cmd_plots", MODIFIERS="cmd_mods", MODIFIER_IS_TARGET="IS_TARGET"}
CityCommandResults = {PLOTS="cmd_plots", MODIFIERS="cmd_mods", MODIFIER_IS_TARGET="IS_TARGET"}
UnitOperationResults = {PLOTS="op_plots", FAILURE_REASONS="reasons", MODIFIER_IS_TARGET="IS_TARGET"}
OperationResultsTypes = {NO_TARGETS="NO_TARGETS"}
PlayersVisibility = {[0] = {IsVisible=function() return visible end}}
local plots = {
  [22] = {GetX=function() return 2 end, GetY=function() return 2 end, GetIndex=function() return 22 end, GetOwner=function() return 0 end},
  [43] = {GetX=function() return 3 end, GetY=function() return 4 end, GetIndex=function() return 43 end, GetOwner=function() return 0 end},
  [55] = {GetX=function() return 5 end, GetY=function() return 5 end, GetIndex=function() return 55 end, GetOwner=function() return 0 end},
}
Map = {
  GetGridSize=function() return 10, 10 end,
  GetPlot=function(x,y) return plots[x + y*10] end,
  GetPlotByIndex=function(i) return plots[i] end,
}
Cities = {GetPlotPurchaseCity=function(p) return p and {} or nil end}
u = {
  GetID=function() return 77 end, GetType=function() return 31 end, GetOwner=function() return 0 end,
  GetX=function() return 2 end, GetY=function() return 2 end, GetMovesRemaining=function() return 2 end,
  GetBuildCharges=function() return 2 end, GetSpreadCharges=function() return 3 end,
  GetReligiousHealCharges=function() return 1 end, GetDisasterCharges=function() return 2 end,
  GetActionCharges=function() return 3 end, GetSpyOperation=function() return -1 end,
}
player = {GetUnits=function() return {Members=function() return {u} end} end}
Players = {[0] = player}
UnitManager = {}
function UnitManager.GetCommandTargets(unit, h)
  assert(unit == u and (h == 1010 or h == 1011 or h == 1012))
  return {cmd_plots=cmd_plots, cmd_mods=cmd_mods}
end
function UnitManager.GetOperationTargets(unit, h, params)
  assert(unit == u)
  if h == 2010 then assert(params.imp == 501) end
  return {op_plots=op_plots}
end
function UnitManager.CanStartCommand(unit, h, a, b)
  assert(unit == u)
  if type(a) == "table" then assert(a.cmd_x == 3 and a.cmd_y == 4) else assert(a == false and b == true) end
  return allow_command
end
function UnitManager.CanStartOperation(unit, h, a, b, c)
  assert(unit == u)
  if h == 2011 then assert(a ~= nil and b == false and c == true)
  elseif type(b) == "table" then
    if h == 2010 then assert(b.op_x == 3 and b.op_y == 4 and b.imp == 501)
    else assert(b.op_x == 3 and b.op_y == 4) end
  else assert(b == false and c == "NO_TARGETS") end
  return allow_operation, {}
end
function UnitManager.RequestCommand(unit, h, params)
  assert(unit == u); sent = sent + 1; sent_kind = "command"; sent_hash = h; sent_params = params
end
function UnitManager.RequestOperation(unit, h, params)
  assert(unit == u); sent = sent + 1; sent_kind = "operation"; sent_hash = h; sent_params = params
end
'''

_WRAPPER = r'''
local puts = {}
function put(k, v) puts[#puts+1] = k .. "=" .. tostring(v) end
local me, player = 0, Players[0]
local function safe(f) local ok, v = pcall(f); if ok then return v end end
local function check(ok, why) if not ok then error("BLOCKED:" .. tostring(why), 0) end end
local function unit(id) if id == 77 then return u end end
local function city(id) return nil end
local a, execute, reading
local function run()
''' + LUA + r'''
end
harness = function(order, exec, readMode)
  a, execute, reading = order, exec, readMode
  sent, sent_kind, sent_hash, sent_params = 0, nil, nil, nil
  local ok, err = pcall(run)
  local px, py, imp = -1, -1, -1
  if type(sent_params) == "table" then
    px = sent_params.cmd_x or sent_params.op_x or -1
    py = sent_params.cmd_y or sent_params.op_y or -1
    imp = sent_params.imp or -1
  end
  return ok, ok and "" or tostring(err), sent, sent_kind or "", sent_hash or 0, px, py, imp
end
'''


class _Harness:
    def __init__(self, rt):
        object.__setattr__(self, "rt", rt)
        object.__setattr__(self, "g", rt.globals())

    def __getattr__(self, name):
        return getattr(self.g, name)

    def __setattr__(self, name, value):
        if isinstance(value, (dict, list, set, tuple)):
            value = self.rt.table_from(value)
        setattr(self.g, name, value)

    def harness(self, order, execute, reading):
        return self.g.harness(self.rt.table_from(order), execute, reading)


@pytest.fixture
def harness():
    lua = pytest.importorskip("lupa.lua53").LuaRuntime()
    lua.execute(_STUB + _WRAPPER)
    return _Harness(lua)


@pytest.mark.parametrize("action", CASES)
def test_reading_never_checks_or_sends_and_execute_sends_once(harness, action):
    order = _order(action)
    kind, row_hash, coords, imp = CASES[action]
    harness.allow_command = False
    harness.allow_operation = False
    ok, err, sent, *_ = harness.harness(order, False, True)
    assert ok and err == "" and sent == 0
    harness.allow_command = True
    harness.allow_operation = True
    ok, err, sent, *_ = harness.harness(order, False, False)
    assert ok and err == "" and sent == 0
    ok, err, sent, got_kind, got_hash, px, py, got_imp = harness.harness(order, True, False)
    assert ok and err == "" and sent == 1
    assert (got_kind, got_hash) == (kind, row_hash)
    if coords:
        assert (px, py) == coords
    if imp:
        assert got_imp == imp


@pytest.mark.parametrize("action", CASES)
def test_blocked_preflight_never_sends(harness, action):
    order = _order(action)
    harness.allow_command = False
    harness.allow_operation = False
    ok, err, sent, *_ = harness.harness(order, True, False)
    assert not ok and err.startswith("BLOCKED:CANNOT_") and sent == 0


@pytest.mark.parametrize("action,target_x,target_y,err_code", [
    ("paradrop", 20, 4, "INVALID_TARGET"),
    ("move_jump", 3, -1, "INVALID_TARGET"),
    ("soothsayer_sacrifice", 5, 5, "TARGET_NOT_OFFERED"),
    ("build_improvement_adjacent", 5, 5, "TARGET_NOT_OFFERED"),
])
def test_invalid_or_unoffered_target_never_sends(harness, action, target_x, target_y, err_code):
    order = _order(action)
    order["target_x"], order["target_y"] = target_x, target_y
    ok, err, sent, *_ = harness.harness(order, True, False)
    assert not ok and err.endswith(err_code) and sent == 0


def test_priority_target_requires_target_modifier_and_bad_unit_is_rejected(harness):
    harness.cmd_plots = {35}
    harness.cmd_mods = {"OTHER"}
    order = _order("priority_target")
    ok, err, sent, *_ = harness.harness(order, True, False)
    assert not ok and err.endswith("TARGET_NOT_OFFERED") and sent == 0
    # Missing/unknown local unit is blocked before any request.
    order["unit_id"] = 999
    ok, err, sent, *_ = harness.harness(order, True, False)
    assert not ok and err.endswith("UNIT_NOT_FOUND_OR_NOT_LOCAL") and sent == 0


@pytest.mark.parametrize("action", [
    "paradrop", "move_jump", "priority_target", "soothsayer_sacrifice", "build_improvement_adjacent",
])
def test_invisible_target_is_blocked_before_reading_or_sending(harness, action):
    harness.visible = False
    ok, err, sent, *_ = harness.harness(_order(action), True, False)
    assert not ok and err.endswith("TARGET_NOT_VISIBLE") and sent == 0
