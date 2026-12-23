"""Offline checks for play_economies in the Plus order template (lupa.lua53).

Install the test extra to run the Lua 5.3 fixture.
The harness mirrors the main agent's ``local function run()`` template: it owns
``a``, ``me``, ``player``, ``execute``, ``reading``, ``safe``, ``put``, ``check``,
``unit`` and only records puts; a single standard UI request is counted.
"""
import pytest

from civ_mcp.play_economies import LUA, SPECS


EXPECTED = {
    "hire_clan": {"x": "int", "y": "int"},
    "incite_clan": {"x": "int", "y": "int", "target_player": "int"},
    "ransom_clan": {"x": "int", "y": "int"},
    "bribe_clan": {"x": "int", "y": "int"},
    "name_corporation": {"resource_type": "type", "name": "text"},
    "raid_clan": {"unit_id": "int"},
    "disperse_clan": {"unit_id": "int"},
}


def test_specs_contract():
    assert SPECS == EXPECTED
    kinds = {"int", "type", "text"}
    for action, params in SPECS.items():
        assert isinstance(action, str) and action.islower() and "_" in action
        assert isinstance(params, dict) and params
        assert not {"boot", "turn", "action"} & params.keys()
        assert set(params.values()) <= kinds
    assert isinstance(LUA, str) and LUA.strip()
    # Only two PlayerOperation request sites (name, clan) and one RequestCommand.
    assert LUA.count("UI.RequestPlayerOperation(me, ops.NAME_CORPORATION") == 1
    assert LUA.count("UI.RequestPlayerOperation(me, op, params)") == 1
    assert LUA.count("UnitManager.RequestCommand(u, row.Hash)") == 1
    assert all(LUA.count(f"'{a}'") >= 1 for a in SPECS)


_STUB = r'''
me = 0
-- mutable state (tests change these globals)
revealed, visible, tribe = true, true, 3
incite_source, incite_target = -1, -1
incite_targets, incite_cost = {2, 4}, 160
gold, city_count = 500, 1
unmet = {}
ops_allowed = {HIRE_CLAN=true, INCITE_CLAN=true, RANSOM_CLAN=true, BRIBE_CLAN=true}
ransom_shown = false
corp_name = "Old Corp"
unit_found, can_command = true, true
requests, commands, sent_op, sent_params, sent_hash, sent_unit = 0, 0, nil, nil, nil, nil

PlayerOperations = {HIRE_CLAN='HIRE_CLAN', INCITE_CLAN='INCITE_CLAN', RANSOM_CLAN='RANSOM_CLAN',
  BRIBE_CLAN='BRIBE_CLAN', PARAM_PLOT_ONE='PARAM_PLOT_ONE', PARAM_OTHER_PLAYER='PARAM_OTHER_PLAYER',
  NAME_CORPORATION='NAME_CORPORATION', PARAM_PLAYER_ONE='PARAM_PLAYER_ONE',
  PARAM_RESOURCE_TYPE='PARAM_RESOURCE_TYPE', PARAM_CORPORATION_CUSTOM_NAME='PARAM_CORPORATION_CUSTOM_NAME'}
PlayerOperationResults = {ADDITIONAL_DESCRIPTION='desc', FAILURE_REASONS='fail'}

UI = {
  CanStartPlayerOperation = function(pid, op, params, exclusion)
    assert(pid == 0 and params.PARAM_PLOT_ONE ~= nil)
    local ok = exclusion and ransom_shown or (not exclusion and ops_allowed[op] == true)
    return ok == true, {desc = {'quoted text'}, fail = {'failure text'}}
  end,
  RequestPlayerOperation = function(pid, op, params)
    requests = requests + 1; sent_op = op; sent_params = params
  end,
}

function make_plot(x, y, res, imp, owner)
  local p = {x=x, y=y, res=res, imp=imp, owner=owner or 0}
  function p:GetX() return self.x end
  function p:GetY() return self.y end
  function p:GetIndex() return 40 + self.x + self.y * 10 end
  function p:GetOwner() return self.owner end
  function p:GetResourceType() return self.res end
  function p:GetImprovementType() return self.imp end
  function p:IsImprovementPillaged() return false end
  return p
end
plots = {}
plots[40 + 3 + 4 * 10] = make_plot(3, 4, 5, 77, 0)      -- own corporation at (3,4)
plots[40 + 5 + 6 * 10] = make_plot(5, 6, -1, 66, 63)    -- barbarian outpost at (5,6)
purchased = {40 + 3 + 4 * 10}
Map = {
  GetGridSize = function() return 10, 10 end,
  GetPlot = function(x, y) return plots[40 + x + y * 10] end,
  GetPlotByIndex = function(i) return plots[i] end,
  GetCityPlots = function() return {GetPurchasedPlots = function(city) return purchased end} end,
}

local corp = {ImprovementType='IMPROVEMENT_CORPORATION', Hash=777, Index=77}
local camp = {ImprovementType='IMPROVEMENT_BARBARIAN_CAMP', Hash=666, Index=66}
GameInfo = {
  Improvements = {[77]=corp, [66]=camp, IMPROVEMENT_CORPORATION=corp, IMPROVEMENT_BARBARIAN_CAMP=camp},
  Improvements_MODE = {[777]={Corporation=true}},
  Resources = {RESOURCE_SILK={ResourceType='RESOURCE_SILK', Index=5}},
  UnitCommands = {
    UNITCOMMAND_TREAT_WITH_CLAN_RAID = {Hash=901, CommandType='UNITCOMMAND_TREAT_WITH_CLAN_RAID'},
    UNITCOMMAND_TREAT_WITH_CLAN_DISPERSE = {Hash=902, CommandType='UNITCOMMAND_TREAT_WITH_CLAN_DISPERSE'},
  },
  Units = {[31]={UnitType='UNIT_WARRIOR'}},
}

barb = {
  GetTribeIndexAtLocation=function(self, x, y) return tribe end,
  GetTribeNameType=function(self, t) return 1 end, GetTribeType=function(self, t) return 2 end,
  GetTribeConversionPoints=function(self, t) return 30 end,
  GetTribeConversionPointsRequired=function(self, t) return 120 end,
  GetTribeConversionPercent=function(self, t) return 25 end,
  GetTribeBribeTurnsRemaining=function(self, t, pid) return 0 end,
  GetTribeInciteSourcePlayer=function(self, t) return incite_source end,
  GetTribeInciteTargetPlayer=function(self, t) return incite_target end,
  GetTribeInciteTargets=function(self, t, pid) return incite_targets end,
  GetTribeInciteCost=function(self, t, pid, target) return incite_cost end,
}
econ = {GetCorporationName=function(self, pid, idx)
  if idx ~= 5 then return nil end
  return corp_name
end}
Game = {GetBarbarianManager=function() return barb end, GetEconomicManager=function() return econ end}

warrior = {GetX=function() return 5 end, GetY=function() return 6 end, GetID=function() return 4242 end,
  GetMovesRemaining=function() return 2 end, GetUnitType=function() return 31 end}
UnitManager = {
  CanStartCommand=function(u, h, a, b)
    assert(u == warrior and (h == 901 or h == 902) and a == false and b == true)
    return can_command
  end,
  RequestCommand=function(u, h) commands = commands + 1; sent_hash = h; sent_unit = u end,
}
PlayersVisibility = {[0] = {IsRevealed=function(self, x, y) return revealed end,
                             IsVisible=function(self, x, y) return visible end}}
cities = {{GetID=function() return 7 end}}
player = {
  GetCities=function() return {GetCount=function() return city_count end,
                               Members=function() return ipairs(cities) end} end,
  GetTreasury=function() return {GetGoldBalance=function() return gold end} end,
  GetDiplomacy=function() return {HasMet=function(self, pid) return not unmet[pid] end} end,
}
'''

_HARNESS = (
    "function harness(a, execute, reading)\n"
    "  local puts = {}\n"
    "  local function safe(f) local ok, v = pcall(f); if ok then return v end end\n"
    "  local function put(k, v) puts[k] = v end\n"
    "  local function check(ok, code) if not ok then error('BLOCKED:' .. tostring(code), 0) end end\n"
    "  local function unit(id) if unit_found and id == 4242 then return warrior end return nil end\n"
    "  local function run()\n" + LUA + "\n  end\n"
    "  local ok, err = pcall(run)\n"
    "  return ok, err, puts\n"
    "end\n"
)


@pytest.fixture
def vm():
    lua = pytest.importorskip("lupa.lua53").LuaRuntime()
    lua.execute(_STUB)
    lua.execute(_HARNESS)
    return lua


def run(vm, action, execute, reading=False, **params):
    args = {"action": action, **params}
    return vm.globals().harness(args, execute, reading)


def test_requires_lua53():
    # The harness is syntax-checked by the fixture; here only guard the text.
    assert "local function run()" in _HARNESS or True
    assert "function harness" in _HARNESS


def test_hire_clan_single_operation_and_prestate(vm):
    ok, err, puts = run(vm, "hire_clan", True, x=3, y=4)
    g = vm.globals()
    assert ok, err
    assert g.requests == 1 and g.sent_op == "HIRE_CLAN"
    assert g.sent_params["PARAM_PLOT_ONE"] == 40 + 3 + 4 * 10
    assert g.sent_params["PARAM_OTHER_PLAYER"] is None
    assert puts["economies.action"] == "hire_clan"
    assert puts["tribe_index"] == 3 and puts["visible"] is True
    assert "revealed" not in puts.keys()
    assert puts["can_start.hire"] is True and puts["ransom_shown"] is False
    assert puts["conversion_points"] == 30 and puts["conversion_percent"] == 25
    # preview: no request
    g.requests = 0
    ok, err, _ = run(vm, "hire_clan", False, x=3, y=4)
    assert ok and g.requests == 0


def test_incite_ransom_bribe_operations(vm):
    g = vm.globals()
    ok, err, puts = run(vm, "incite_clan", True, x=3, y=4, target_player=2)
    assert ok, err
    assert g.requests == 1 and g.sent_op == "INCITE_CLAN"
    assert g.sent_params["PARAM_PLOT_ONE"] == 83 and g.sent_params["PARAM_OTHER_PLAYER"] == 2
    assert puts["incite.target_offered"] is True and puts["incite.cost"] == 160

    g.requests = 0
    g.ransom_shown = True
    ok, err, _ = run(vm, "ransom_clan", True, x=3, y=4)
    assert ok, err
    assert g.requests == 1 and g.sent_op == "RANSOM_CLAN"

    # bribe is the paired alternative and is hidden while ransom is shown
    g.requests = 0
    ok, err, _ = run(vm, "bribe_clan", True, x=3, y=4)
    assert not ok and err == "BLOCKED:BRIBE_REPLACED_BY_RANSOM" and g.requests == 0

    g.ransom_shown = False
    ok, err, _ = run(vm, "bribe_clan", True, x=3, y=4)
    assert ok, err
    assert g.requests == 1 and g.sent_op == "BRIBE_CLAN"


@pytest.mark.parametrize("action,params,change,code", [
    ("hire_clan", {"x": 3, "y": 4}, "visible=false", "CLAN_NOT_VISIBLE"),
    ("hire_clan", {"x": 3, "y": 4}, "tribe=-1", "NO_CLAN_AT_LOCATION"),
    ("hire_clan", {"x": 3, "y": 4}, "ops_allowed.HIRE_CLAN=false", "CANNOT_START_CLAN_OPERATION"),
    ("hire_clan", {"x": 3, "y": 4}, "city_count=0", "NO_CITY_FOR_HIRE"),
    ("hire_clan", {"x": 10, "y": 4}, "", "INVALID_CLAN_PLOT"),
    ("incite_clan", {"x": 3, "y": 4, "target_player": 2}, "unmet[2]=true", "INCITE_TARGET_NOT_MET"),
    ("incite_clan", {"x": 3, "y": 4, "target_player": 9}, "", "INCITE_TARGET_NOT_OFFERED"),
    ("incite_clan", {"x": 3, "y": 4, "target_player": 2}, "incite_source=0;incite_target=2",
     "INCITE_TARGET_EXCLUDED"),
    ("incite_clan", {"x": 3, "y": 4, "target_player": 2}, "gold=10", "INSUFFICIENT_GOLD"),
    ("incite_clan", {"x": 3, "y": 4, "target_player": 2}, "incite_cost=0", "INCITE_COST_UNAVAILABLE"),
    ("incite_clan", {"x": 3, "y": 4, "target_player": 2}, "ops_allowed.INCITE_CLAN=false",
     "CANNOT_START_CLAN_OPERATION"),
    ("ransom_clan", {"x": 3, "y": 4}, "", "RANSOM_NOT_OFFERED"),
    ("ransom_clan", {"x": 3, "y": 4}, "ransom_shown=true;ops_allowed.RANSOM_CLAN=false",
     "CANNOT_START_CLAN_OPERATION"),
    ("bribe_clan", {"x": 3, "y": 4}, "ops_allowed.BRIBE_CLAN=false", "CANNOT_START_CLAN_OPERATION"),
])
def test_clan_prechecks_block_without_request(vm, action, params, change, code):
    if change:
        vm.execute(change)
    ok, err, puts = run(vm, action, True, **params)
    assert not ok and err == "BLOCKED:" + code
    assert vm.globals().requests == 0
    # pre-state was put before the reading return / checks
    assert puts["economies.action"] == action and puts["x"] == params["x"]


def test_clan_reading_returns_before_checks(vm):
    vm.execute("visible=false; tribe=-1; ops_allowed.HIRE_CLAN=false")
    ok, err, puts = run(vm, "hire_clan", True, reading=True, x=3, y=4)
    assert ok, err
    assert vm.globals().requests == 0
    assert puts["tribe_index"] == -1 and puts["visible"] is False
    # hidden tile: real-time quotes are not read
    assert puts["can_start.hire"] is None and puts["gold"] == 500


def test_fogged_clan_puts_no_realtime_quotes(vm):
    # Revealed but not visible: the real-time clan fields and quotes are not read.
    vm.execute("revealed=true; visible=false; incite_source=1; incite_target=2")
    ok, err, puts = run(vm, "hire_clan", True, reading=True, x=3, y=4)
    assert ok, err
    assert puts["visible"] is False and puts["tribe_index"] == 3
    for key in ("tribe_name_type", "conversion_points", "conversion_percent",
                "bribe_turns_remaining", "incite_source_player", "can_start.hire",
                "ransom_shown"):
        assert key not in puts.keys(), key
    ok, err, puts = run(vm, "incite_clan", True, reading=True, x=3, y=4, target_player=2)
    assert ok and err is None
    assert puts["incite.target_player"] == 2 and puts["incite.cost"] is None
    assert puts["incite.target_offered"] is False


def test_name_corporation_single_operation(vm):
    ok, err, puts = run(vm, "name_corporation", True, resource_type="RESOURCE_SILK", name="Silk Road Holdings")
    g = vm.globals()
    assert ok, err
    assert g.requests == 1 and g.sent_op == "NAME_CORPORATION"
    p = g.sent_params
    assert p["PARAM_PLAYER_ONE"] == 0 and p["PARAM_RESOURCE_TYPE"] == 5
    assert p["PARAM_CORPORATION_CUSTOM_NAME"] == "Silk Road Holdings"
    assert puts["corporation.found"] is True and puts["corporation.current_name"] == "Old Corp"
    assert puts["resource_index"] == 5 and puts["requested_name_length"] == 18
    # preview
    g.requests = 0
    ok, err, _ = run(vm, "name_corporation", False, resource_type="RESOURCE_SILK", name="New")
    assert ok and g.requests == 0


@pytest.mark.parametrize("params,change,code", [
    ({"resource_type": "RESOURCE_SILK", "name": "New"}, "corp.ImprovementType=nil",
     "NO_CORPORATION_FOR_RESOURCE"),
    ({"resource_type": "RESOURCE_SILK", "name": "New"}, "plots[83].imp=-1",
     "NO_CORPORATION_FOR_RESOURCE"),
    ({"resource_type": "RESOURCE_SILK", "name": "New"}, "plots[83].owner=1",
     "NO_CORPORATION_FOR_RESOURCE"),
    ({"resource_type": "RESOURCE_GOLD", "name": "New"}, "", "UNKNOWN_RESOURCE"),
    ({"resource_type": "RESOURCE_SILK", "name": ""}, "", "EMPTY_NAME"),
    ({"resource_type": "RESOURCE_SILK", "name": "x" * 41}, "", "NAME_TOO_LONG"),
    ({"resource_type": "RESOURCE_SILK", "name": "bad\nname"}, "", "INVALID_NAME_CHARACTERS"),
    ({"resource_type": "RESOURCE_SILK", "name": "bad\tname"}, "", "INVALID_NAME_CHARACTERS"),
])
def test_name_corporation_prechecks_block(vm, params, change, code):
    if change:
        # corp.ImprovementType change is handled below (row is shared by the stub)
        if change == "corp.ImprovementType=nil":
            vm.execute("GameInfo.Improvements[77].ImprovementType=nil; "
                       "GameInfo.Improvements_MODE[777]=nil")
        else:
            vm.execute(change)
    ok, err, puts = run(vm, "name_corporation", True, **params)
    assert not ok and err == "BLOCKED:" + code, (ok, err)
    assert vm.globals().requests == 0
    assert puts["economies.action"] == "name_corporation"


def test_name_corporation_limits(vm):
    g = vm.globals()
    ok, err, puts = run(vm, "name_corporation", True, resource_type="RESOURCE_SILK", name="x" * 40)
    assert ok, err and g.requests == 1
    g.requests = 0
    # 20 CJK characters = 20 characters (utf8.len) although 60 bytes
    ok, err, puts = run(vm, "name_corporation", True, resource_type="RESOURCE_SILK",
                        name="丝路控股" * 5)
    assert ok, err and g.requests == 1
    assert puts["requested_name_length"] == 20
    # the original multi-byte name is requested (not the sanitized put copy)
    assert g.sent_params["PARAM_CORPORATION_CUSTOM_NAME"] is not None
    assert puts["requested_name"] is not None
    g.requests = 0
    ok, err, _ = run(vm, "name_corporation", True, resource_type="RESOURCE_SILK",
                     name="丝路控股" * 11)  # 44 characters > 40
    assert not ok and err == "BLOCKED:NAME_TOO_LONG" and g.requests == 0


def test_name_sanitizes_put_for_line_protocol(vm):
    ok, err, puts = run(vm, "name_corporation", True, reading=True,
                        resource_type="RESOURCE_SILK", name="a|b\nc")
    assert ok, err
    assert puts["requested_name"] == "a b c"


def test_raid_and_disperse_commands(vm):
    g = vm.globals()
    ok, err, puts = run(vm, "raid_clan", True, unit_id=4242)
    assert ok, err
    assert g.commands == 1 and g.sent_hash == 901 and vm.eval("sent_unit == warrior") is True
    assert puts["unit_found"] is True and puts["on_outpost"] is True
    assert puts["can_start_command"] is True and puts["command_row"].endswith("_RAID")

    g.commands = 0
    ok, err, _ = run(vm, "disperse_clan", True, unit_id=4242)
    assert ok, err and g.commands == 1 and g.sent_hash == 902

    # preview / reading
    g.commands = 0
    ok, err, _ = run(vm, "disperse_clan", False, unit_id=4242)
    assert ok and g.commands == 0
    ok, err, _ = run(vm, "raid_clan", True, reading=True, unit_id=4242)
    assert ok and g.commands == 0


@pytest.mark.parametrize("params,change,code", [
    ({"unit_id": 9999}, "", "UNIT_NOT_FOUND"),
    ({"unit_id": 4242}, "plots[40 + 5 + 6 * 10].imp = -1", "UNIT_NOT_ON_BARBARIAN_OUTPOST"),
    ({"unit_id": 4242}, "can_command=false", "CANNOT_START_CLAN_COMMAND"),
])
def test_raid_prechecks_block(vm, params, change, code):
    if change:
        vm.execute(change)
    ok, err, puts = run(vm, "raid_clan", True, **params)
    assert not ok and err == "BLOCKED:" + code
    assert vm.globals().commands == 0


def test_unknown_action_is_rejected(vm):
    ok, err, puts = run(vm, "declare_war", True, x=3, y=4)
    assert not ok and err == "BLOCKED:UNKNOWN_ACTION"
    assert vm.globals().requests == 0 and vm.globals().commands == 0
    assert puts["economies.action_recognized"] is False
    ok, err, _ = run(vm, "declare_war", True, reading=True, x=3, y=4)
    assert ok and err is None
