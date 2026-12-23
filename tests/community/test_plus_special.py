"""Offline checks. Use the test extra for the Lua 5.3 fixture."""

import pytest

from civ_mcp.plus_special import SPECS, build


ARGS = {"other_unit_id": 131079, "target_x": 0, "target_y": 5}
ORDERS = {
    "escort": ("command", 1), "unescort": ("command", 2),
    "form_corps": ("command", 3), "form_army": ("command", 4),
    "airlift": ("command", 5), "deploy": ("operation", 6),
    "rebase": ("operation", 7), "coastal_raid": ("operation", 8),
    "pillage": ("operation", 9), "national_park": ("operation", 10),
    "rock_concert": ("operation", 11), "remove_heresy": ("operation", 12),
    "launch_inquisition": ("operation", 13),
}


def snippet(action):
    return build(action, {k: ARGS[k] for k in SPECS[action]})


def test_order_allowlist_and_scope():
    assert SPECS.keys() == ORDERS.keys()
    for action, spec in SPECS.items():
        assert isinstance(spec, tuple) and set(spec) <= ARGS.keys()
        code = snippet(action)
        assert code.count("UnitManager.Request") == code.count("if execute then") == 1
        assert "return" not in code and "print(" not in code and "DECLARE_WAR" not in code


@pytest.mark.parametrize("action,args", [
    ("escort", {}), ("form_army", {"other_unit_id": True}),
    ("form_corps", {"other_unit_id": 2**31}), ("rebase", {"target_x": 0}),
    ("deploy", {"target_x": -1, "target_y": 1}),
    ("airlift", {"target_x": 1.0, "target_y": 1}),
    ("escort", {"other_unit_id": "1; error('injected')"}),
    ("unescort", {"key": "UNITCOMMAND_DELETE"}), ("pillage", {"target_x": 1}),
    ("declare_war", {}),
])
def test_rejects_malformed_input(action, args):
    with pytest.raises(ValueError):
        build(action, args)


_STUB = """
me, sent, allowed, visible, atWar = 0, 0, true, true, true
function reject(reason) error(reason, 0) end
function check(ok, reason) if not ok then reject(reason) end end
u = {GetID=function() return 65537 end, GetUnitType=function() return 99 end,
     GetX=function() return 2 end, GetY=function() return 5 end,
     GetFormationUnitCount=function() return 2 end, GetComponentID=function() return 456 end}
other = setmetatable({GetID=function() return 131079 end, GetOwner=function() return me end}, {__index=u})
refs = {{player=0,id=7}}
p = {GetUnits=function() return {FindID=function(_, id) if id == 7 then return other end end} end,
     GetDiplomacy=function() return {IsAtWarWith=function(_, owner) return owner == 3 and atWar end} end}
PlayersVisibility = {[0]={IsVisible=function() return visible end}}
CombatManager = {IsAttackChangeWarState=function(id, x, y) assert(id==456); return wars end}
Map = {GetGridSize=function() return 10, 6 end,
       GetPlot=function(x,y) return {GetX=function() return x end, GetY=function() return y end,
           GetOwner=function() return 3 end, GetIndex=function() return y*10+x end} end}
UnitCommandTypes = {ENTER_FORMATION=1,FORM_CORPS=3,FORM_ARMY=4,AIRLIFT=5,
                    PARAM_UNIT_PLAYER='owner',PARAM_UNIT_ID='unit',PARAM_X='cx',PARAM_Y='cy'}
UnitOperationTypes = {DEPLOY=6,REBASE=7,COASTAL_RAID=8,PARAM_X='ox',PARAM_Y='oy'}
UnitCommandResults = {UNITS='units',PLOTS='cp'}
UnitOperationResults = {PLOTS='op'}
GameInfo = {UnitCommands={UNITCOMMAND_EXIT_FORMATION={Hash=2}},
    UnitOperations={UNITOPERATION_PILLAGE={Hash=9},UNITOPERATION_DESIGNATE_PARK={Hash=10},
      UNITOPERATION_TOURISM_BOMB={Hash=11},UNITOPERATION_REMOVE_HERESY={Hash=12},
      UNITOPERATION_LAUNCH_INQUISITION={Hash=13}}}
plots = {50}
function dispatch(api, actor, kind, params)
    assert(actor == u and kind == checked and params == checkedParams)
    sent, sentApi, sentKind = sent+1, api, kind
end
UnitManager = {
    GetCommandTargets=function() return {units=refs,cp=plots} end,
    GetOperationTargets=function() return {op=plots} end,
    CanStartCommand=function(actor, kind, a, b)
        assert(actor == u)
        if kind == 1 and a == nil and b == true then return true, {units=refs} end
        if kind == 5 then assert(a == nil and b.cx == 0 and b.cy == 5); checkedParams=b
        elseif kind == 2 then assert(a == false and b == true)
        else assert(a.owner == me and a.unit == 131079 and b == nil); checkedParams=a end
        checked=kind; return allowed
    end,
    CanStartOperation=function(actor,kind,a,b,c)
        assert(actor == u and a == nil)
        if kind < 9 then assert(b.ox == 0 and b.oy == 5); checkedParams=b
        else assert(b == false and c == false) end
        checked=kind; return allowed
    end,
    RequestCommand=function(...) dispatch('command', ...) end,
    RequestOperation=function(...) dispatch('operation', ...) end,
}
"""


@pytest.fixture
def lua():
    runtime = pytest.importorskip("lupa.lua53").LuaRuntime()
    runtime.execute(_STUB)
    return runtime


@pytest.mark.parametrize("action", ORDERS)
def test_compiled_preview_and_single_order(lua, action):
    run = lua.eval("function(execute)\n" + snippet(action) + "\nreturn 'continued' end")
    g = lua.globals()
    assert run(False) == "continued" and g.sent == 0
    assert g.checked == ORDERS[action][1]
    g.allowed = False
    ok, reason = lua.eval("pcall")(run, True)
    assert not ok and reason.startswith("cannot_") and g.sent == 0
    g.allowed = True
    assert run(True) == "continued" and g.sent == 1
    assert (g.sentApi, g.sentKind) == ORDERS[action]


@pytest.mark.parametrize("action,change,expected", [
    ("escort", "other.GetID=function() return 65543 end", "invalid_other_unit"),
    ("escort", "refs[1].player=1", "invalid_other_unit"),
    ("escort", "other.GetY=function() return 1 end", "escort_not_same_tile"),
    ("unescort", "u.GetFormationUnitCount=function() return 1 end", "not_in_formation"),
    ("form_army", "other.IsDelayedDeath=function() return true end", "invalid_other_unit"),
    ("form_army", "other.IsDead=function() return true end", "invalid_other_unit"),
    ("form_corps", "other.GetUnitType=function() return 18 end", "different_unit_type"),
    ("form_corps", "refs={}", "invalid_other_unit"),
    ("form_corps", "u.GetID=other.GetID", "same_unit"),
    ("form_army", "other.GetOwner=function() return 1 end", "invalid_other_unit"),
    ("rebase", "plots={51}", "invalid_target"),
    ("rebase", "visible=false", "target_not_visible"),
    ("deploy", "Map.GetGridSize=function() return 10,5 end", "outside_map"),
    ("airlift", "plots=nil", "invalid_target"),
    ("coastal_raid", "visible=false", "target_not_visible"),
    ("coastal_raid", "wars={4}", "would_declare_war"),
    ("pillage", "atWar=false", "not_at_war"),
    ("pillage", "CombatManager=nil", "war_check_unavailable"),
    ("rock_concert", "GameInfo.UnitOperations.UNITOPERATION_TOURISM_BOMB=nil", "operation_unavailable"),
])
def test_invalid_target_never_dispatches(lua, action, change, expected):
    lua.execute(change)
    run = lua.eval("function(execute)\n" + snippet(action) + "\nend")
    assert lua.eval("pcall")(run, True) == (False, expected)
    assert lua.globals().sent == 0
