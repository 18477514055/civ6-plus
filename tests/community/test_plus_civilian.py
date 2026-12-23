"""Offline only. Use the test extra for the Lua 5.3 fixtures."""

import pytest

from civ_mcp.plus_civilian import SPECS, build


ARGS = {"key": "IMPROVEMENT_FARM", "target_x": 0, "target_y": 5}


def snippet(action):
    return build(action, {field: ARGS[field] for field in SPECS[action]})


@pytest.mark.parametrize("action", SPECS)
def test_single_conditional_request(action):
    code = snippet(action)
    kind = "Command" if action == "activate" else "Operation"
    assert code.count("UnitManager.Request") == 1
    assert code.index(f"UnitManager.CanStart{kind}") < code.index(f"if execute then UnitManager.Request{kind}")
    assert "return" not in code and "print(" not in code and "DECLARE_WAR" not in code


@pytest.mark.parametrize("action,args", [
    ("pillage", {}), ("found_city", {"target_x": 0}), ("repair", {"other_unit_id": 5}),
    ("repair", {"extra": None}), ("improve", {"key": "IMPROVEMENT_" + "A" * 128}),
    ("improve", {}), ("improve", {"key": None}), ("improve", {"key": 1}),
    ("improve", {"key": 'IMPROVEMENT_FARM"; error() --'}), ("improve", {"key": "UNIT_SETTLER"}),
    ("trade_route", {"target_x": 0}), ("trade_route", {"target_x": 1, "target_y": False}),
    ("trade_route", {"target_x": -1, "target_y": 0}), ("trade_route", {"target_x": "1", "target_y": 3}),
    ("trade_route", {"target_x": 1.5, "target_y": 0}), ("trade_route", {"target_x": 2**31, "target_y": 0}),
])
def test_invalid_arguments_never_become_lua(action, args):
    with pytest.raises(ValueError):
        build(action, args)


# Sentinel IDs distinguish enums from hashes and destination from origin. The
# fake engine asserts strict eligibility checks, not just UI visibility checks.
ENGINE = """
local me, execute, allowed = 3, send, legal
local function reject(reason) error(reason, 0) end
local function check(condition, reason) if not condition then reject(reason) end end
local function val(v) return function() return v end end
local gp = {GetActionCharges=val(1)}
local u = {GetID=val(131074), GetX=val(2), GetY=val(1), GetType=val(6), GetMovesRemaining=val(2),
           GetSpreadCharges=val(1), GetGreatPerson=val(gp)}
local plot = {GetX=u.GetX, GetY=u.GetY, IsWater=val(false), IsCity=val(false), IsMountain=val(false),
              GetImprovementType=val(2), IsImprovementPillaged=val(true), GetRouteType=val(0),
              IsRoutePillaged=val(true), GetFeatureType=val(0), GetResourceType=val(0)}
local p = {GetResources=val({IsResourceVisible=function(_, hash) return hash == -28 end})}
local outgoing = {{TraderUnitID=2}}
local city = {GetTrade=val({GetOutgoingRoutes=val(outgoing)})}
p.GetCities = val({Members=function() return ipairs({city}) end})
local Map = {GetPlot=val(plot), GetGridSize=function() return 8, 6 end}
local farm = {ImprovementType='IMPROVEMENT_FARM', Hash=-17}
local GameInfo = {UnitOperations={[expected]={Hash=-12}}, Units={[6]={UnitType='UNIT_GREAT_ARTIST'}},
    Resources={[0]={Hash=-28}}, Improvements={IMPROVEMENT_FARM=farm, [0]=farm},
    UnitCommands={[expected]={Hash=-19}}}
local UnitOperationTypes = {PARAM_X=1, PARAM_Y=2, PARAM_IMPROVEMENT_TYPE=3,
                            PARAM_X0=4, PARAM_Y0=5, PARAM_X1=6, PARAM_Y1=7}
local OperationResultsTypes, UnitOperationResults = {NO_TARGETS=20}, {IMPROVEMENTS=21}
local PlayersVisibility = {[me]={IsVisible=val(true), IsRevealed=val(true)}}
local CityManager = {GetCityAt=function(x,y)
    if x==2 and y==1 then return {GetOwner=val(me), GetID=val(42)} end
    if x==0 and y==5 then return {GetOwner=val(7), GetID=val(55), GetX=val(x), GetY=val(y)} end
end}
local trade = {GetTradeRoutePath=function(_,a,b,c,d)
    assert(a==me and b==42 and c==7 and d==55); return {123, 222}
end}
local Game = {GetTradeManager=val(trade)}
local UnitManager = {}
function UnitManager.CanStartOperation(unit, op, excluded, params, results)
    assert(unit==u and op==-12 and excluded==nil)
    if expected=='UNITOPERATION_BUILD_IMPROVEMENT' then
        assert(params[1]==2 and params[2]==1 and results==true)
        if params[3]==nil then return true, {[21]={0}} end
        assert(params[3]==0)
    elseif expected=='UNITOPERATION_MAKE_TRADE_ROUTE' then
        assert(params[4]==0 and params[5]==5 and params[6]==2 and params[7]==1)
    else
        assert(params==false and results==20)
    end
    checked = true
    return allowed
end
function UnitManager.CanStartCommand(unit, cmd, visible, results)
    assert(unit==u and cmd==-19 and visible==false and results==true)
    checked = true
    return allowed
end
function UnitManager.RequestOperation(unit, op, params)
    assert(unit==u and op==-12 and checked)
    if expected=='UNITOPERATION_BUILD_IMPROVEMENT' then
        assert(params[3]==-17 and params[1]==2 and params[2]==1)
    elseif expected=='UNITOPERATION_MAKE_TRADE_ROUTE' then
        assert(params[4]==0 and params[5]==5 and params[6]==2 and params[7]==1)
    else assert(params==nil) end
    calls = calls + 1
end
function UnitManager.RequestCommand(unit, cmd)
    assert(unit==u and cmd==-19 and checked); calls = calls + 1
end
"""


def run(action, send=True, legal=True, setup="", reason=None):
    lua53 = pytest.importorskip("lupa.lua53")
    lua = lua53.LuaRuntime()
    state = lua.globals()
    state.send, state.legal, state.calls = send, legal, 0
    state.expected = {
        "improve": "UNITOPERATION_BUILD_IMPROVEMENT",
        "trade_route": "UNITOPERATION_MAKE_TRADE_ROUTE",
        "activate": "UNITCOMMAND_ACTIVATE_GREAT_PERSON",
    }.get(action, "UNITOPERATION_" + action.upper())
    chunk = lua.compile(ENGINE + setup + "\n" + snippet(action) + "\nreturn 'continued'")
    if reason:
        with pytest.raises(lua53.LuaError, match=reason):
            chunk()
        assert state.calls == 0
    else:
        assert chunk() == "continued"
        assert state.checked and state.calls == int(send)


@pytest.mark.parametrize("action", SPECS)
def test_preview_execute_and_engine_veto(action):
    run(action, send=False)
    run(action)
    run(action, legal=False, reason="cannot_" + action)


@pytest.mark.parametrize("action,setup,reason", [
    ("found_city", "plot.IsCity=val(true)", "invalid_found_site"),
    ("improve", "GameInfo.Improvements[0]=nil", "improvement_not_offered"),
    ("improve", "GameInfo.Improvements.IMPROVEMENT_FARM=nil", "unknown_improvement"),
    ("repair", "plot.IsImprovementPillaged=val(false)", "no_damaged_improvement"),
    ("repair_route", "plot.IsRoutePillaged=val(false)", "no_damaged_route"),
    ("remove_feature", "plot.GetFeatureType=val(-1)", "no_feature"),
    ("remove_improvement", "plot.GetImprovementType=val(-1)", "no_improvement"),
    ("harvest_resource", "p:GetResources().IsResourceVisible=val(false)", "no_visible_resource"),
    ("build_route", "u.GetMovesRemaining=val(0)", "no_moves"),
    ("spread_religion", "u.GetSpreadCharges=val(0)", "no_spread_charges"),
    ("activate", "GameInfo.Units[6].UnitType='UNIT_GREAT_PROPHET'", "not_activatable"),
    ("trade_route", "Map.GetGridSize=function() return 8,5 end", "target_out_of_bounds"),
    ("trade_route", "PlayersVisibility[me].IsVisible=val(false); CityManager=nil", "destination_not_visible"),
    ("trade_route", "trade.GetTradeRoutePath=val({})", "no_trade_path"),
    ("trade_route", "outgoing[1].TraderUnitID=u:GetID()", "trader_already_active"),
])
def test_bad_target_blocks_even_when_engine_would_allow(action, setup, reason):
    run(action, setup=setup, reason=reason)
