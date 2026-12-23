"""Offline read-only tests for plus_actions.get_unit_special_actions."""
from __future__ import annotations

import json
from pathlib import Path
import sys
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).resolve().parents[1]
from civ_mcp.plus import luacheck_min, plus_actions, plus_observe

GAME = dict(phase="PLAYER_TURN", player=0, turn=80, boot="fixture-boot")


def _code(uid=77, improvement=None):
    return (plus_actions._QUERY.replace("__ACTIONS__", plus_actions._ACTIONS_LUA)
            .replace("__UID__", str(uid))
            .replace("__IMPROVEMENT__", json.dumps(improvement)))


def test_tool_schema_and_invalid_inputs_never_touch_api():
    assert [t["name"] for t in plus_actions.TOOLS] == ["get_unit_special_actions"]
    tool = plus_actions.TOOLS[0]
    assert tool["inputSchema"] == {
        "type": "object",
        "properties": {"unit_id": {"type": "integer", "minimum": 0, "maximum": 2147483647},
                       "improvement": {"type": "string", "pattern": "^[A-Z][A-Z0-9_]{0,127}$"}},
        "required": ["unit_id"], "additionalProperties": False,
    }
    desc = tool["description"]
    for word in ("只读", "EXCAVATE", "EVANGELIZE_BELIEF", "build_improvement_adjacent", "候选"):
        assert word in desc
    api = Mock()
    bad = [
        ("get_unit_special_actions", {}),
        ("get_unit_special_actions", {"unit_id": -1}),
        ("get_unit_special_actions", {"unit_id": 2**31}),
        ("get_unit_special_actions", {"unit_id": True}),
        ("get_unit_special_actions", {"unit_id": "1"}),
        ("get_unit_special_actions", {"unit_id": 1, "improvement": "improvement_farm"}),
        ("get_unit_special_actions", {"unit_id": 1, "improvement": 5}),
        ("get_unit_special_actions", {"unit_id": 1, "boot": "x"}),
        ("get_unit_special_actions", []),
        ("get_unit_special_actions", None),
        ("get_other", {"unit_id": 1}),
    ]
    for name, args in bad:
        with pytest.raises(ValueError):
            plus_actions.dispatch(name, args, api)
    assert not api.mock_calls


def test_query_is_static_read_only_lua():
    code = plus_observe._BASE + _code()
    assert luacheck_min.check(Mock(read_text=Mock(return_value=code))) == []
    q = plus_actions._QUERY
    for forbidden in (
        "RequestOperation", "RequestCommand", "RequestPlayerOperation", "RequestAction",
        "SetValue", "SetProperty", "ChangeMovesRemaining", "RemoveAt", "ACTION_ENDTURN",
        "GameCore_Tuner", "DECLARE_WAR", "---END---", "/api/",
    ):
        assert forbidden not in q
    for token in (
        "UnitManager.CanStartCommand", "UnitManager.CanStartOperation",
        "UnitManager.GetCommandTargets", "UnitManager.GetOperationTargets",
        "FAILURE_REASONS", "offered_improvements", "improvement_valid",
    ):
        assert token in q
    for name, (_, official, _) in plus_actions.ACTIONS.items():
        assert official in plus_actions._ACTIONS_LUA and name in plus_actions._ACTIONS_LUA
    assert "visibility:IsVisible" in q


def test_dispatch_uses_capture_and_probe(monkeypatch):
    api = Mock()
    session = {**GAME, "gameSeed": 1, "mapSeed": 2, "leader": "LEADER_X", "run": None}

    def fake_capture(api_arg, collect, run=None, expected=None):
        assert api_arg is api and run is None and expected is None
        return {"game": {}, "turn": session["turn"], **collect(session.copy())}

    seen = {}

    def fake_probe(api_arg, sess, code):
        seen["code"] = code
        return {"found": True, "unit_id": 77, "act": {"excavate": {"available": True}}}

    monkeypatch.setattr(plus_actions, "_capture", fake_capture)
    monkeypatch.setattr(plus_actions, "_probe", fake_probe)
    result = plus_actions.dispatch("get_unit_special_actions", {"unit_id": 77, "improvement": "IMPROVEMENT_FARM"}, api)
    json.dumps(result, allow_nan=False)
    assert result == {"game": {}, "turn": 80, "found": True, "unit_id": 77,
                      "act": {"excavate": {"available": True}}, "source": "InGame"}
    assert 'local improvement = "IMPROVEMENT_FARM"' in seen["code"]
    assert "__ACTIONS__" not in seen["code"] and "__UID__" not in seen["code"]


def test_missing_unit_raises(monkeypatch):
    api = Mock()
    monkeypatch.setattr(plus_actions, "_capture",
                        lambda api_arg, collect, run=None, expected=None: collect({**GAME, "gameSeed": 1}))
    monkeypatch.setattr(plus_actions, "_probe", lambda *a: {"found": False})
    with pytest.raises(ValueError, match="未找到该本地单位"):
        plus_actions.dispatch("get_unit_special_actions", {"unit_id": 99}, api)


def _fixture():
    rows = ["UnitCommands={}", "UnitOperations={}", "HASH={}"]
    for i, (name, (kind, official, mode)) in enumerate(sorted(plus_actions.ACTIONS.items())):
        table = "UnitCommands" if kind == "command" else "UnitOperations"
        h = (1000 if kind == "command" else 2000) + i
        mode_lit = {"self": "nil", "target": '"INTERFACEMODE_TARGET"',
                    "improve": '"INTERFACEMODE_BUILD_IMPROVEMENT_ADJACENT"',
                    "spy": '"INTERFACEMODE_SPY_CHOOSE_MISSION"'}[mode]
        rows.append(f'{table}["{official}"]={{Hash={h}, Type="{official}", InterfaceMode={mode_lit}}}')
        rows.append(f'HASH["{name}"]={h}')
    declared = "; ".join(rows) + "; "
    return declared + r'''
Game = {GetLocalPlayer=function() return 0 end, GetCurrentGameTurn=function() return 42 end}
local function methods(t)
  function t:GetID() return 77 end
  function t:GetOwner() return 0 end
  function t:GetType() return 31 end
  function t:GetX() return 2 end
  function t:GetY() return 2 end
  function t:GetMovesRemaining() return 2 end
  function t:GetDamage() return 5 end
  function t:GetMaxDamage() return 100 end
  function t:GetCombat() return 20 end
  function t:GetReligiousStrength() return 110 end
  function t:GetBuildCharges() return 2 end
  function t:GetSpreadCharges() return 3 end
  function t:GetReligiousHealCharges() return 1 end
  function t:GetDisasterCharges() return 1 end
  function t:GetActionCharges() return 3 end
  function t:GetSpyOperation() return -1 end
  return t
end
u = methods({})
player = {GetUnits=function() return {Members=function() return ipairs({u}) end} end}
Players = {[0]=player}
invisible = {}
PlayersVisibility = {[0]={IsVisible=function(self,x,y) return invisible[x+y*10] ~= true end}}
UnitCommandTypes = {PARAM_X="cmd_x", PARAM_Y="cmd_y"}
UnitOperationTypes = {PARAM_X="op_x", PARAM_Y="op_y", PARAM_IMPROVEMENT_TYPE="imp"}
UnitCommandResults = {PLOTS="cmd_plots", MODIFIERS="cmd_mods", MODIFIER_IS_TARGET="IS_TARGET"}
CityCommandResults = {PLOTS="cmd_plots", MODIFIERS="cmd_mods", MODIFIER_IS_TARGET="IS_TARGET"}
UnitOperationResults = {PLOTS="op_plots", FAILURE_REASONS="reasons", IMPROVEMENTS="imps", MODIFIER_IS_TARGET="IS_TARGET"}
OperationResultsTypes = {NO_TARGETS="NO_TARGETS"}
Locale = {Lookup=function(v) return "T:"..tostring(v) end}
local farm = {ImprovementType="IMPROVEMENT_FARM", Hash=501}
GameInfo = {Units={[31]={UnitType="UNIT_APOSTLE"}}, Improvements={IMPROVEMENT_FARM=farm, [501]=farm},
            UnitCommands=UnitCommands, UnitOperations=UnitOperations}
local function plot(x,y)
  local p={}
  function p:GetX() return x end; function p:GetY() return y end; function p:GetIndex() return x+y*10 end
  return p
end
local plots = {[22]=plot(2,2), [43]=plot(3,4), [55]=plot(5,5), [44]=plot(4,4)}
Map = {GetPlot=function(x,y) return plots[x+y*10] end, GetPlotByIndex=function(i) return plots[i] end}
local function failure(reason) return false, {reasons={reason}} end
UnitManager = {
  CanStartCommand=function(unit, hash, a, b)
    if type(a)=="table" then
      if a.cmd_x==3 and a.cmd_y==4 then return true end
      return failure("LOC_BLOCKED_TARGET")
    end
    if a==true then return true end
    return true, {}
  end,
  CanStartOperation=function(unit, hash, third, fourth, fifth)
    if hash==HASH.spy_zombify then return true, {op_plots={44}} end
    if type(fourth)=="table" then
      if fourth.imp==501 and fourth.op_x==3 and fourth.op_y==4 then return true end
      if fourth.op_x==3 and fourth.op_y==4 then return true end
      if next(fourth)==nil and fifth==true then return true, {imps={501}} end
      return failure("LOC_BLOCKED_OPERATION")
    end
    if fourth==nil and fifth==true then return true end
    return true, {reasons={}}
  end,
  GetCommandTargets=function(unit, hash)
    if hash == HASH.paradrop or hash == HASH.move_jump then return {cmd_plots={43,55}} end
    if hash == HASH.priority_target then return {cmd_plots={43,55}, cmd_mods={"IS_TARGET","OTHER"}} end
    return {cmd_plots={}}
  end,
  GetOperationTargets=function(unit, hash, params)
    return {op_plots={43,55}}
  end,
}
'''


def _run(improvement=None):
    lua = pytest.importorskip("lupa.lua53").LuaRuntime()
    lines = []
    lua.globals().print = lambda s: lines.append(s)
    lua.execute(_fixture() + plus_observe._BASE + _code(77, improvement))
    return plus_observe._parse(lines)


def test_lua_dynamic_scan_candidates_and_conditions():
    row = _run(improvement="IMPROVEMENT_FARM")
    json.dumps(row, allow_nan=False)
    assert row["turn"] == 42 and row["player"] == 0
    assert row["found"] is True and row["unit_id"] == 77
    assert row["unit_type"] == "UNIT_APOSTLE"
    assert (row["x"], row["y"], row["moves"]) == (2, 2, 2)
    assert row["religious_strength"] == 110 and row["action_charges"] == 3
    act = row["act"]
    assert act["excavate"] == {"kind": "operation", "type": "UNITOPERATION_EXCAVATE",
                               "defined": True, "interface_mode": None,
                               "possible": True, "available": True, "reasons": {"count": 0}}
    assert act["evangelize_belief"]["available"] is True
    assert act["condemn_heretic"]["kind"] == "command"
    assert act["condemn_heretic"]["interface_mode"] is None
    assert act["condemn_heretic"]["available"] is True
    # Paradrop: two engine targets, only (3,4) passes CanStartCommand with PARAM_X/Y.
    para = act["paradrop"]
    assert para["targets"]["count"] == 2
    t1, t2 = para["targets"]["1"], para["targets"]["2"]
    assert (t1["index"], t1["x"], t1["y"], t1["available"]) == (43, 3, 4, True)
    assert (t2["index"], t2["x"], t2["y"], t2["available"]) == (55, 5, 5, False)
    assert t2["reasons"]["1"] == "T:LOC_BLOCKED_TARGET"
    assert para["available"] is True
    # Priority target keeps only MODIFIER_IS_TARGET candidates.
    pri = act["priority_target"]
    assert pri["targets"]["count"] == 1 and pri["targets"]["1"]["index"] == 43
    assert pri["available"] is True
    # Soothsayer sacrifice uses operation targets and per-target CanStartOperation.
    sac = act["soothsayer_sacrifice"]
    assert sac["targets"]["count"] == 2
    assert sac["targets"]["1"]["available"] is True and sac["targets"]["2"]["available"] is False
    # Build improvement adjacent lists offered improvements and targets for the chosen one.
    adj = act["build_improvement_adjacent"]
    assert adj["offered_improvements"] == {"1": "IMPROVEMENT_FARM", "count": 1}
    assert adj["improvement_valid"] is True and adj["targets"]["count"] == 2
    assert adj["targets"]["1"]["available"] is True and adj["available"] is True
    # Zombie Outbreak spy operation: checked at the spy's city, targets from result plots.
    spy = act["spy_zombify"]
    assert spy["available"] is True and spy["possible"] is True
    assert spy["targets"] == {"count": 1, "1": {"index": 44, "x": 4, "y": 4}}


def test_unknown_row_remains_null_and_does_not_guess():
    row = _run()
    adj = row["act"]["build_improvement_adjacent"]
    assert adj["offered_improvements"]["count"] == 1
    assert adj["improvement_valid"] is None
    assert adj["available"] is None and "targets" not in adj
    # Remove a row before evaluation: defined=false and no availability is emitted.
    lua = pytest.importorskip("lupa.lua53").LuaRuntime()
    lines = []
    lua.globals().print = lambda s: lines.append(s)
    lua.execute(_fixture())
    lua.execute('GameInfo.UnitOperations["UNITOPERATION_EXCAVATE"]=nil')
    lua.execute(plus_observe._BASE + _code())
    parsed = plus_observe._parse(lines)
    assert parsed["act"]["excavate"]["defined"] is False
    assert "available" not in parsed["act"]["excavate"]
    assert parsed["act"]["spy_zombify"]["defined"] is True


def test_invisible_targets_are_filtered_before_conditions_and_output():
    lua = pytest.importorskip("lupa.lua53").LuaRuntime()
    lines = []
    lua.globals().print = lambda s: lines.append(s)
    lua.execute(_fixture())
    lua.execute("invisible[43] = true")
    lua.execute(plus_observe._BASE + _code(77, "IMPROVEMENT_FARM"))
    row = plus_observe._parse(lines)
    act = row["act"]
    # (3,4) is hidden: it must not be returned even though the engine lists it and CanStart would pass.
    para = act["paradrop"]
    assert para["targets"]["count"] == 1
    assert (para["targets"]["1"]["index"], para["targets"]["1"]["x"], para["targets"]["1"]["y"]) == (55, 5, 5)
    assert para["available"] is False
    assert "43" not in [str(v.get("index")) for v in [para["targets"]["1"]]]
    assert act["priority_target"]["targets"]["count"] == 0
    assert act["priority_target"]["available"] is False
    for name in ("soothsayer_sacrifice", "build_improvement_adjacent"):
        assert act[name]["targets"]["count"] == 1
        assert act[name]["targets"]["1"]["index"] == 55
        assert act[name]["available"] is False
    # Hide the spy's own city tile too: the operation and its candidate districts are not exposed.
    lua.execute("invisible[22] = true")
    lines.clear()
    lua.execute(plus_observe._BASE + _code(77))
    spy = plus_observe._parse(lines)["act"]["spy_zombify"]
    assert spy["available"] is None and spy["possible"] is None and "targets" not in spy
