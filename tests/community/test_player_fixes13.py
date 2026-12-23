"""Offline checks for batch-13 player fixes.

Lua parts run in the bundled lupa.lua53 fixture; everything else is fake
(no game process, no FireTuner socket, no GUI, no save/config access).
Covers:
  * JOINT_WAR clause binds its third-party target (and war type) per item;
    missing target refuses submission; trade test reads the target back.
  * War-declaration cleanup runs only on a confirmed WAR_DECLARED receipt,
    only for the exact session id opened by that call; a changed/replaced
    session or a failed/unknown result is never closed.
  * promote_unit submits the real InGame PROMOTE player command and verifies
    promotion / HP / movement / remaining promotions by read-back (no
    SetPromotion, SetDamage or ChangeStoredPromotions anywhere).
  * spy missions include LISTENING_POST, DISRUPT_ROCKETRY, FOMENT_UNREST and
    BREACH_DAM, with operation hashes resolved dynamically from
    GameInfo.UnitOperations (missing rows report MISSION_UNAVAILABLE).
  * propose_trade accepts per-resource quantities (RESOURCE_X:N).
"""

import asyncio
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

import pytest

from civ_mcp import narrate as nr
from civ_mcp import server
from civ_mcp.game_state import GameState, _parse_promote_state
from civ_mcp.lua import diplomacy as ld
from civ_mcp.lua import espionage as le
from civ_mcp.lua import governance as lg
from civ_mcp.lua import units, map as maps, tech


def _runtime():
    return pytest.importorskip("lupa.lua53").LuaRuntime(unpack_returned_tuples=True)


def _run(lua, code):
    """Execute a Lua chunk with print captured into a Python list."""
    out = []
    lua.globals().print = lambda *args: out.append(
        "".join("" if a is None else str(a) for a in args)
    )
    lua.execute(code)
    return out


def _lua_list(lua, name):
    tbl = lua.globals()[name]
    return list(tbl.values()) if tbl is not None else []


def test_rendered_map_does_not_read_fogged_improvements_or_invisible_units():
    vm=_runtime()
    vm.execute('''Game={GetLocalPlayer=function()return 0 end};fog=true;calls=0
    local yes=function()return true end;local zero=function()return 0 end
    local empty={Members=function()return ipairs({})end}
    Players={[0]={GetUnits=function()return empty end,GetTechs=zero}}
    PlayersVisibility={[0]={IsVisible=function()return not fog end,IsRevealed=yes,IsUnitVisible=function()return false end}}
    GameInfo={Terrains={[0]={TerrainType='TERRAIN_GRASS'}}}
    local function live()assert(not fog);calls=calls+1;return -1 end
    local plot={GetX=zero,GetY=zero,GetIndex=zero,GetTerrainType=zero,IsHills=yes,IsRiver=yes,IsCoastalLand=yes,
       GetFeatureType=live,GetImprovementType=live,GetRouteType=live,GetDistrictType=live,GetResourceType=live,
       GetOwner=live,IsFreshWater=yes,GetYield=zero,IsCity=function()assert(not fog);return false end}
    Map={GetPlot=function()return plot end};MapLayers={ANY=1}
    Units={GetUnitsInPlotLayerID=function()assert(not fog);return {{GetType=function()error('invisible unit')end}} end}''')
    for code in (maps.build_map_area_query(0,0,0),units.build_post_move_visibility_query(0,0,0)):
        vm.execute('fog=true;calls=0');assert _run(vm,code)[-1]=='---END---' and vm.globals().calls==0
        vm.execute('fog=false');assert _run(vm,code)[-1]=='---END---' and vm.globals().calls>0
    for code in (units.build_units_query(),units.build_threat_scan_query(),units.build_attack_followup_query(0,0),tech.build_tech_civics_query()):
        vm.compile(code)


def test_uninvited_society_and_hidden_research_blocked():
    vm=_runtime()
    vm.execute('''Game={GetLocalPlayer=function()return 0 end}
    GameConfiguration={GetValue=function()return true end}
    GameInfo={Governors={GOVERNOR_TEST={Hash=111}},Technologies=function()local row={TechnologyType='TECH_TEST',Index=5};return function()local r=row;row=nil;return r end end}
    local p={}; Players={[0]=p};function p:GetGovernors()return self end;function p:GetTechs()return self end
    function p:CanAppoint()return true end;function p:HasGovernor()return false end
    function p:CanEverAppointGovernor()return false end;function p:IsTechRevealed()return false end''')
    assert any(s.startswith('ERR:NOT_APPOINTABLE') for s in _run(vm,lg.build_appoint_governor('GOVERNOR_TEST')))
    assert any(s.startswith('ERR:NOT_REVEALED') for s in _run(vm,tech.build_set_research('TECH_TEST')))


# ---------------------------------------------------------------------------
# Trade: JOINT_WAR target binding + preview read-back + resource quantities
# ---------------------------------------------------------------------------

_TRADE_STUB = r"""
DealItemTypes = {GOLD=1, RESOURCES=2, FAVOR=3, AGREEMENTS=4, CITIES=5, GREATWORK=6}
DealAgreementTypes = {OPEN_BORDERS=10, JOINT_WAR=11, THIRD_PARTY_WAR=12, ALLIANCE=13, RESEARCH_AGREEMENT=14}
WarTypes = {SURPRISE_WAR=100, FORMAL_WAR=101, HOLY_WAR=102, LIBERATION_WAR=103,
            RECONQUEST_WAR=104, PROTECTORATE_WAR=105, COLONIAL_WAR=106,
            TERRITORIAL_WAR=107, GOLDEN_AGE_WAR=108, WAR_OF_RETRIBUTION=109,
            IDEOLOGICAL_WAR=110}
DealDirection = {OUTGOING=1, INCOMING=2}
DealProposalAction = {PROPOSED=1, ACCEPTED=2, ADJUSTED=3, EQUALIZE=4}
Game = {GetLocalPlayer=function() return 0 end}
Locale = {Lookup=function(x) return tostring(x) end}
LuaEvents = {DiplomacyActionView_ShowIngameUI=function() end}
Events = {HideLeaderScreen=function() end}
PlayerConfigurations = {[1]={GetCivilizationShortDescription=function() return "Rome" end}}
local diplo = {HasMet=function() return true end, IsAtWarWith=function() return false end}
Players = {
  [0]={IsAlive=function() return true end, GetDiplomacy=function() return diplo end},
  [1]={IsAlive=function() return true end, GetDiplomacy=function() return diplo end},
  [2]={IsAlive=function() return true end, GetDiplomacy=function() return diplo end},
  [3]={IsAlive=function() return true end, GetDiplomacy=function() return diplo end},
}
GameInfo = {Resources={RESOURCE_IRON={Index=41,Hash=141}, RESOURCE_SILK={Index=42,Hash=142}}}
GameInfo.Resources[41] = GameInfo.Resources.RESOURCE_IRON
GameInfo.Resources[42] = GameInfo.Resources.RESOURCE_SILK
Players[0].GetResources = function() return {IsResourceVisible=function(_,hash) return hash==141 or hash==142 end} end
log = {}
local function record(s) table.insert(log, s) end
local lastDeal = nil
local function newItem(kind, from)
  local it = {kind=kind, from=from, amount=0, duration=0, valueType=nil, subType=nil, param={}, valid=true, id=0}
  function it:SetAmount(n) self.amount=n; record("AMOUNT|"..tostring(self.kind).."|"..tostring(n)) end
  function it:SetDuration(n) self.duration=n; record("DURATION|"..tostring(self.kind).."|"..tostring(n)) end
  function it:SetValueType(v) self.valueType=v; record("VT|"..tostring(self.kind).."|"..tostring(self.subType).."|"..tostring(v)) end
  function it:SetSubType(s) self.subType=s; record("SUBTYPE|"..tostring(self.kind).."|"..tostring(s)) end
  function it:SetParameterValue(k, v) self.param[k]=v; record("PARAM|"..tostring(self.kind).."|"..tostring(self.subType).."|"..tostring(k).."="..tostring(v)) end
  function it:GetFromPlayerID() return self.from end
  function it:GetType() return self.kind end
  function it:GetAmount() return self.amount end
  function it:GetDuration() return self.duration end
  function it:GetValueType() return self.valueType end
  function it:GetValueTypeID() return "DIPLOACTION_VALUE" end
  function it:GetSubType() return self.subType end
  function it:GetSubTypeID() return "DIPLOACTION_SUB_"..tostring(self.subType) end
  function it:GetParameterValue(k) return self.param[k] end
  function it:GetID() return self.id end
  function it:IsValid() return self.valid end
  return it
end
local function newDeal()
  local d = {items={}}
  function d:AddItemOfType(kind, from)
    local it = newItem(kind, from)
    it.id = #d.items + 1
    table.insert(d.items, it)
    return it
  end
  -- Engine Items() is a one-value iterator; return an iterator function.
  function d:Items()
    local i = 0
    return function() i = i + 1; return d.items[i] end
  end
  function d:GetItemCount() return #d.items end
  function d:RemoveItemByID(id)
    for i, it in ipairs(d.items) do if it.id == id then table.remove(d.items, i) break end end
  end
  return d
end
local sessionOpen = false
local lastKind = nil
DealManager = {}
function DealManager.HasPendingDeal(a, b) return false end
function DealManager.ClearWorkingDeal(dir, a, b) lastDeal = newDeal() end
function DealManager.GetWorkingDeal(dir, a, b) return lastDeal end
function DealManager.SendWorkingDeal(action, a, b) log.Action = action end
DiplomacyManager = {}
function DiplomacyManager.RequestSession(a, b, kind) sessionOpen = true; lastKind = kind end
function DiplomacyManager.FindOpenSessionID(a, b) if sessionOpen then return 501 end return nil end
function DiplomacyManager.CloseSession(sid) sessionOpen = false end
function DiplomacyManager.AddResponse(sid, me, resp) end
"""


def _trade_lua():
    lua = _runtime()
    lua.execute(_TRADE_STUB)
    return lua


def _jw(target, war_type="FORMAL_WAR"):
    return {
        "type": "AGREEMENT",
        "subtype": "JOINT_WAR",
        "target_player": target,
        "war_type": war_type,
    }


def test_joint_war_target_is_bound_per_item():
    code2 = ld.build_test_trade(1, [_jw(2)], [_jw(2)])
    code3 = ld.build_test_trade(1, [_jw(3)], [_jw(3)])
    assert code2 != code3
    assert code2.count("SetValueType(2)") == 2
    assert code3.count("SetValueType(3)") == 2
    assert 'SetParameterValue("WarType", WarTypes.FORMAL_WAR)' in code2
    assert "SetValueType(2)" not in code3

    send2 = ld.build_propose_trade(1, [_jw(2)], [_jw(2)])
    assert send2.count("SetValueType(2)") == 2
    assert 'SetParameterValue("WarType", WarTypes.FORMAL_WAR)' in send2


@pytest.mark.parametrize("bad", [
    {"type": "AGREEMENT", "subtype": "JOINT_WAR"},
    {"type": "AGREEMENT", "subtype": "JOINT_WAR", "target_player": 0},
    {"type": "AGREEMENT", "subtype": "JOINT_WAR", "target_player": 1},
    {"type": "AGREEMENT", "subtype": "JOINT_WAR", "target_player": "2"},
    {"type": "AGREEMENT", "subtype": "JOINT_WAR", "target_player": 2, "war_type": "NOT_A_WAR"},
])
def test_joint_war_without_valid_target_refuses_submission(bad):
    with pytest.raises(ValueError):
        ld.build_propose_trade(1, [bad], [])
    with pytest.raises(ValueError):
        ld.build_test_trade(1, [], [bad])


def test_lua_guard_refuses_self_or_unmet_target_before_any_item():
    # target_player == local player (me=2): refused by the Lua preflight,
    # before the working deal is cleared or any item is added.
    lua = _trade_lua()
    lua.execute("Game = {GetLocalPlayer=function() return 2 end}")
    out = _run(lua, ld.build_propose_trade(1, [_jw(2)], [_jw(2)]))
    assert any("ERR:INVALID_JOINT_WAR_TARGET" in s for s in out)
    assert not any("OK:" in s for s in out)
    assert _lua_list(lua, "log") == []
    assert lua.globals().lastDeal is None

    # target 3 not met: refused before any UI/session mutation.
    lua = _trade_lua()
    lua.execute(
        "Players[0].GetDiplomacy().HasMet = function(self, p) return p == 1 end"
    )
    out = _run(lua, ld.build_test_trade(1, [_jw(3)], [_jw(3)]))
    assert any("ERR:INVALID_JOINT_WAR_TARGET" in s for s in out)
    assert not any("OK:" in s for s in out)
    assert _lua_list(lua, "log") == []
    assert lua.globals().lastDeal is None


def test_trade_test_preview_reads_back_third_party():
    for tgt in (2, 3):
        lua = _trade_lua()
        out = _run(
            lua,
            ld.build_test_trade(
                1, [_jw(tgt)], [_jw(tgt), {"type": "GOLD", "amount": 10, "duration": 0}]
            ),
        )
        parsed = ld.parse_test_trade_response(out)
        agree = [i for i in parsed.proposed if i.item_type == "AGREEMENT"]
        assert len(agree) == 2
        for item in agree:
            assert item.value_id == str(tgt)
            assert f"JOINT_WAR_TARGET_{tgt}" in item.subtype_id
            assert "WARTYPE_101" in item.subtype_id
        text = nr.narrate_test_trade(parsed)
        assert "Joint War" in text and str(tgt) in text
        vts = [
            s for s in _lua_list(lua, "log")
            if isinstance(s, str) and s.startswith("VT|4|11|")
        ]
        assert len(vts) == 2 and all(s.endswith(f"|{tgt}") for s in vts)


def test_propose_trade_sends_bound_clause_and_reports_target():
    lua = _trade_lua()
    out = _run(
        lua,
        ld.build_propose_trade(
            1, [_jw(2)], [_jw(2), {"type": "RESOURCE", "name": "RESOURCE_IRON", "amount": 5, "duration": 30}]
        ),
    )
    assert any("OK:ACCEPTANCE_REQUESTED" in line for line in out)
    assert any("Joint War vs player 2" in line for line in out)
    logs = _lua_list(lua, "log")
    assert logs.count("VT|4|11|2") == 2
    assert logs.count("PARAM|4|11|WarType=101") == 2
    assert "AMOUNT|2|5" in logs
    assert "VT|2|nil|41" in logs


def test_reject_partial_or_changed_trade_and_preserve_pending_session():
    vm=_trade_lua()
    vm.execute('''local get=DealManager.GetWorkingDeal
    function DealManager.GetWorkingDeal(dir,a,b)
      local d=get(dir,a,b);if dir==DealDirection.INCOMING then d.items[1].amount=1000 end;return d
    end''')
    items=[{'type':'GOLD','amount':1}]
    out=_run(vm,ld.build_propose_trade(1,items,[]))
    assert any('COUNTER_PENDING' in s for s in out) and vm.eval('log.Action')==1
    assert any('PENDING_DIPLOMACY' in s for s in _run(vm,ld.build_test_trade(1,items,[])))
    assert vm.eval('DiplomacyManager.FindOpenSessionID(0,1)')==501
    vm=_trade_lua()
    out=_run(vm,ld.build_propose_trade(1,items,[{'type':'RESOURCE','name':'RESOURCE_MISSING'}]))
    assert any('INCOMPLETE_DEAL' in s for s in out) and vm.eval('log.Action') is None


# ---------------------------------------------------------------------------
# War declaration: cleanup only on confirmed success, only the original session
# ---------------------------------------------------------------------------

def _gs_with_lines(lines):
    conn = NS(execute_write=AsyncMock(return_value=lines))
    return GameState(conn)


@pytest.mark.parametrize("lines", [
    ["ERR:CANNOT_DECLARE_WAR|friendship active"],
    [],
    ["WARN:WAR_UNCERTAIN|DECLARE_FORMAL_WAR session completed but war state not yet confirmed"],
    ["OK:WAR_DECLARED|DECLARE_FORMAL_WAR on Rome — now at war"],  # no session receipt
    ["WARSESSION|77", "ERR:CANNOT_DECLARE_WAR|friendship active"],
    ["WARSESSION|77", "WARN:WAR_UNCERTAIN|war state not yet confirmed"],
])
def test_war_cleanup_not_scheduled_on_failure_unknown_or_missing_session(lines):
    gs = _gs_with_lines(lines)
    gs._cleanup_war_diplomacy = AsyncMock()

    async def go():
        result = await gs.send_diplomatic_action(1, "DECLARE_FORMAL_WAR")
        await asyncio.sleep(0)
        return result

    result = asyncio.run(go())
    # A confirmed WAR_DECLARED without a session receipt is still a success
    # result, but nothing may be closed without knowing which session it was.
    if result.startswith("WAR_DECLARED"):
        assert not any("WARSESSION|" in ln for ln in lines)
    gs._cleanup_war_diplomacy.assert_not_awaited()
    assert gs.conn.execute_write.await_count == 1


def test_war_cleanup_scheduled_only_with_success_and_its_session_id():
    gs = _gs_with_lines(
        ["WARSESSION|77", "OK:WAR_DECLARED|DECLARE_FORMAL_WAR on Rome — now at war"]
    )
    gs._cleanup_war_diplomacy = AsyncMock()

    async def go():
        result = await gs.send_diplomatic_action(1, "DECLARE_FORMAL_WAR")
        # let the created task start (the stub returns immediately, no sleep)
        await asyncio.sleep(0)
        return result

    result = asyncio.run(go())
    assert result.startswith("WAR_DECLARED")
    gs._cleanup_war_diplomacy.assert_awaited_once_with(1, 77)
    assert "WARSESSION|" in gs.conn.execute_write.await_args.args[0]


def test_cleanup_closes_original_session_and_only_then_dismisses(monkeypatch):
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())

    gs = GameState(NS(execute_write=AsyncMock(side_effect=[
        ["SKIP:SESSION_CHANGED|expected:77|open:88"],
    ])))
    asyncio.run(gs._cleanup_war_diplomacy(1, 77))
    assert gs.conn.execute_write.await_count == 1
    assert gs.conn.execute_write.await_args_list[0].args[0] == ld.build_war_close_session(1, 77)

    gs2 = GameState(NS(execute_write=AsyncMock(side_effect=[
        ["OK:SESSION_CLOSED|77"],
        ["OK:VIEW_DISMISSED"],
    ])))
    asyncio.run(gs2._cleanup_war_diplomacy(1, 77))
    calls = [c.args[0] for c in gs2.conn.execute_write.await_args_list]
    assert len(calls) == 2
    assert calls[0] == ld.build_war_close_session(1, 77)
    assert calls[1] == ld.build_war_dismiss_view(1)
    assert "Request" not in calls[1] and "FindOpenSessionID" in calls[1]


@pytest.mark.parametrize("open_sessions,expect_dismiss", [
    ({}, True),
    ({1: 88}, False),   # new session with the same leader
    ({2: 90}, False),   # new session with another leader
])
def test_war_dismiss_view_is_guarded_against_new_sessions(open_sessions, expect_dismiss):
    lua = _runtime()
    sessions = ",".join(f"[{k}]={v}" for k, v in open_sessions.items())
    lua.execute(
        f"""
        dismissed = 0
        openSessions = {{{sessions}}}
        Game = {{GetLocalPlayer=function() return 0 end}}
        DiplomacyManager = {{
          FindOpenSessionID=function(me, pid) return openSessions[pid] end,
        }}
        LuaEvents = {{
          NaturalWonderPopup_Shown=function() dismissed = dismissed + 1 end,
          NaturalWonderPopup_Closed=function() end,
        }}
        Events = {{HideLeaderScreen=function() end}}
        """
    )
    out = _run(lua, ld.build_war_dismiss_view(1))
    if expect_dismiss:
        assert lua.globals().dismissed == 1
        assert any("OK:VIEW_DISMISSED" in s for s in out)
    else:
        assert lua.globals().dismissed == 0
        assert any("SKIP:VIEW_" in s for s in out)
        assert not any("OK:VIEW_DISMISSED" in s for s in out)


def test_war_close_session_guard_behaviour_in_lua():
    def run(open_sid):
        lua = _runtime()
        lua.execute(
            """
            closed = nil
            me = 0
            target = 1
            Game = {GetLocalPlayer=function() return 0 end}
            DiplomacyManager = {
              FindOpenSessionID=function() return open_sid end,
              CloseSession=function(sid) closed = sid end,
            }
            """
        )
        lua.execute(f"open_sid = {open_sid if open_sid is not None else 'nil'}")
        lua.execute("FindOpenSessionID=nil")
        return lua

    # matching session: closed and reported
    lua = _runtime()
    lua.execute(
        """
        closed = nil
        open_sid = 77
        Game = {GetLocalPlayer=function() return 0 end}
        DiplomacyManager = {
          FindOpenSessionID=function() return open_sid end,
          CloseSession=function(sid) closed = sid end,
        }
        """
    )
    out = _run(lua, ld.build_war_close_session(1, 77))
    assert lua.globals().closed == 77
    assert any("OK:SESSION_CLOSED|77" in s for s in out)

    # replaced session: left alone
    lua = _runtime()
    lua.execute(
        """
        closed = nil
        open_sid = 88
        Game = {GetLocalPlayer=function() return 0 end}
        DiplomacyManager = {
          FindOpenSessionID=function() return open_sid end,
          CloseSession=function(sid) closed = sid end,
        }
        """
    )
    out = _run(lua, ld.build_war_close_session(1, 77))
    assert lua.globals().closed is None
    assert any("SKIP:SESSION_CHANGED" in s for s in out)
    assert not any("OK:SESSION_CLOSED" in s for s in out)

    # no open session: nothing closed
    lua = _runtime()
    lua.execute(
        """
        closed = nil
        Game = {GetLocalPlayer=function() return 0 end}
        DiplomacyManager = {
          FindOpenSessionID=function() return nil end,
          CloseSession=function(sid) closed = sid end,
        }
        """
    )
    out = _run(lua, ld.build_war_close_session(1, 77))
    assert lua.globals().closed is None
    assert any("SKIP:NO_SESSION" in s for s in out)


# ---------------------------------------------------------------------------
# PROMOTE: real InGame player command + read-back, no state mutation
# ---------------------------------------------------------------------------

_PROMOTE_STUB = r"""
me = 0
promoted_flags = {}
moves_left = 2
stored_count = 1
offered_list = {5, 6}
can_start = true
requests = 0
req_hash = nil
req_promo = nil
damage_now = 30
max_damage = 100
heal_amount = 50
consume_moves = true
deduct_stored = true
UNIT_ID = 131079
function reset_unit()
  promoted_flags = {}
  moves_left = 2
  stored_count = 1
  offered_list = {5, 6}
  can_start = true
  requests = 0
  req_hash = nil
  req_promo = nil
  damage_now = 30
  heal_amount = 50
  consume_moves = true
  deduct_stored = true
end
local promoRows = {
  {Index=5, PromotionClass="PROMOTION_CLASS_MELEE", Name="Battlecry"},
  {Index=6, PromotionClass="PROMOTION_CLASS_MELEE", Name="Garrison"},
}
GameInfo = {
  Units={[7]={PromotionClass="PROMOTION_CLASS_MELEE"}},
  UnitPromotions=setmetatable(
    {PROMOTION_BATTLECRY=promoRows[1], PROMOTION_GARRISON=promoRows[2]},
    {__call=function()
      local i = 0
      return function() i = i + 1; return promoRows[i] end
    end}),
}
Game = {GetLocalPlayer=function() return 0 end}
Locale = {Lookup=function(x) return tostring(x) end}
UnitCommandTypes = {PROMOTE=3, PARAM_PROMOTION_TYPE="promo"}
UnitCommandResults = {PROMOTIONS="promotions"}
exp = {}
function exp:HasPromotion(idx) return promoted_flags[idx] == true end
function exp:GetStoredPromotions() return stored_count end
unit = {}
function unit:GetID() return UNIT_ID end
function unit:GetOwner() return me end
function unit:GetX() return 3 end
function unit:GetY() return 4 end
function unit:GetType() return 7 end
function unit:GetDamage() return damage_now end
function unit:GetMaxDamage() return max_damage end
function unit:GetMovesRemaining() return moves_left end
function unit:GetExperience() return exp end
Players = {[0]={GetUnits=function() return {Members=function() return ipairs({unit}) end} end}}
UnitManager = {}
function UnitManager.GetUnit(player, idx) error("PROMOTE must resolve the full unit id, not GetUnit(short index)") end
function UnitManager.CanStartCommand(u, h, a, b)
  assert(u == unit and h == UnitCommandTypes.PROMOTE and a == true and b == true)
  if not can_start then return false, nil end
  return true, {promotions=offered_list}
end
function UnitManager.RequestCommand(u, h, params)
  assert(u == unit)
  requests = requests + 1
  req_hash = h
  req_promo = params[UnitCommandTypes.PARAM_PROMOTION_TYPE]
  -- Simulate normal Civ 6 engine behaviour for a legal promotion:
  -- heal (+50 by default, mods may vary), optional movement use, XP accounting.
  promoted_flags[req_promo] = true
  damage_now = math.max(0, damage_now - heal_amount)
  if consume_moves then moves_left = 0 end
  if deduct_stored then stored_count = stored_count - 1 end
  offered_list = {}
end
"""


def _promote_lua():
    lua = _runtime()
    lua.execute(_PROMOTE_STUB)
    return lua


def test_free_promotion_offered_even_without_xp():
    vm = _promote_lua()
    vm.execute('''function exp:GetExperiencePoints()return 0 end
    function exp:GetExperienceForNextLevel()return 30 end
    GameInfo.UnitPromotions[5]=GameInfo.UnitPromotions.PROMOTION_BATTLECRY
    GameInfo.UnitPromotions[5].UnitPromotionType='PROMOTION_BATTLECRY'
    offered_list={5}''')
    status=lg.parse_unit_promotions_response(_run(vm,lg.build_unit_promotions_query(131079)))
    assert status.unit_id==131079 and status.xp==0 and status.xp_needed==30
    assert [p.promotion_type for p in status.promotions]==['PROMOTION_BATTLECRY']
    assert 'ERR:UNIT_NOT_FOUND' in _run(vm,lg.build_upgrade_unit(7))


@pytest.mark.parametrize('used,expected',[(0,'UNCONFIRMED'),(2,'Observed charges: 3 -> 1')])
def test_gp_activation_reads_back_real_charges(used,expected):
    vm=_promote_lua()
    vm.execute('''charges=3;GameInfo.Units[7].UnitType='UNIT_GREAT_WRITER'
    GameInfo.UnitCommands={UNITCOMMAND_ACTIVATE_GREAT_PERSON={Hash=55}}
    function unit:GetName()return 'Author' end
    function unit:GetGreatPerson()return self end
    function unit:GetActionCharges()return charges end
    function UnitManager.CanStartCommand()return true end
    function UnitManager.RequestCommand(u,h,t)assert(u==unit and h==55);requests=requests+1;charges=charges-used end''')
    vm.globals().used=used
    gs=GameState(NS(execute_write=AsyncMock(side_effect=lambda code:_run(vm,code))))
    answer=asyncio.run(gs.activate_great_person(131079))
    assert expected in answer and vm.globals().requests==1 and 'charges_remaining=2' not in answer


def test_promote_builder_uses_real_command_only():
    code = lg.build_promote_unit(131079, "PROMOTION_BATTLECRY")
    for forbidden in (
        "SetPromotion",
        "SetDamage",
        "ChangeStoredPromotions",
        "SetExperience",
        ":Heal",
        "SetMovesRemaining",
        "NotificationManager",
        "UnitManager.GetUnit",
    ):
        assert forbidden not in code
    assert "UnitManager.RequestCommand(unit, UnitCommandTypes.PROMOTE, params)" in code
    assert "UnitManager.CanStartCommand(unit, UnitCommandTypes.PROMOTE, true, true)" in code
    assert "UnitCommandTypes.PARAM_PROMOTION_TYPE] = promo.Index" in code
    assert "Players[me]:GetUnits():Members()" in code
    assert "u:GetID() == 131079 and u:GetOwner() == me" in code  # full composite id
    readback = lg.build_promote_unit_readback(131079, "PROMOTION_BATTLECRY")
    assert "RequestCommand" not in readback and "RequestOperation" not in readback
    assert "HasPromotion" in readback and "PROMOTE_AFTER|" in readback
    assert "u:GetID() == 131079 and u:GetOwner() == me" in readback
    assert "UnitManager.GetUnit" not in readback


def test_promote_lua_roundtrip_through_engine_stub():
    lua = _promote_lua()
    out = _run(lua, lg.build_promote_unit(131079, "PROMOTION_BATTLECRY"))
    assert lua.globals().requests == 1
    assert lua.globals().req_hash == 3
    assert lua.globals().req_promo == 5
    assert "PROMOTE_BEFORE|70|100|30|2|1|2|0" in out
    assert any(s.startswith("OK:PROMOTE_REQUESTED|Battlecry|PROMOTION_BATTLECRY") for s in out)

    before = _parse_promote_state(out, "PROMOTE_BEFORE|")
    out2 = _run(lua, lg.build_promote_unit_readback(131079, "PROMOTION_BATTLECRY"))
    after = _parse_promote_state(out2, "PROMOTE_AFTER|")
    assert before["owned"] == 0 and before["offered"] == 2 and before["moves"] == 2
    assert after["promoted"] is True
    # Normal promotion heals (+50 here): HP rises, never treated as an anomaly.
    assert (before["hp"], before["max_hp"]) == (70, 100)
    assert (after["hp"], after["max_hp"]) == (100, 100)
    assert after["moves"] == 0 and after["stored"] == 0
    assert after["owned"] == before["owned"] + 1 and after["offered"] == 0
    assert lua.globals().requests == 1  # read-back never re-issues the command

    # Modded variant: no heal, movement not consumed, XP accounting different.
    lua.execute("damage_now = 30; heal_amount = 0; consume_moves = false; deduct_stored = false; promoted_flags = {}; moves_left = 2; stored_count = 3; offered_list = {5, 6}")
    out3 = _run(lua, lg.build_promote_unit(131079, "PROMOTION_BATTLECRY"))
    out4 = _run(lua, lg.build_promote_unit_readback(131079, "PROMOTION_BATTLECRY"))
    after_mod = _parse_promote_state(out4, "PROMOTE_AFTER|")
    assert any(s.startswith("OK:PROMOTE_REQUESTED") for s in out3)
    assert after_mod["promoted"] is True and after_mod["owned"] == 1
    assert after_mod["hp"] == 70 and after_mod["moves"] == 2 and after_mod["stored"] == 3


def test_promote_lua_refuses_unoffered_promotion_without_request():
    lua = _promote_lua()
    lua.execute("offered_list = {6}")
    out = _run(lua, lg.build_promote_unit(131079, "PROMOTION_BATTLECRY"))
    assert lua.globals().requests == 0
    assert any("ERR:PROMOTION_NOT_OFFERED" in s for s in out)
    assert not any(s.startswith("OK:") for s in out)


def test_promote_lua_refuses_unknown_and_already_owned():
    lua = _promote_lua()
    out = _run(lua, lg.build_promote_unit(131079, "PROMOTION_DOES_NOT_EXIST"))
    assert any("ERR:PROMOTION_NOT_FOUND" in s for s in out)
    lua.execute("promoted_flags[5] = true")
    out = _run(lua, lg.build_promote_unit(131079, "PROMOTION_BATTLECRY"))
    assert any("ERR:ALREADY_HAS_PROMOTION" in s for s in out)
    assert lua.globals().requests == 0


def test_promote_invalid_type_rejected_before_lua():
    with pytest.raises(ValueError):
        lg.build_promote_unit(131079, 'PROMOTION_X"]; os.execute("x")')
    with pytest.raises(ValueError):
        lg.build_promote_unit_readback(131079, "")


_GOOD_BEFORE = ["PROMOTE_BEFORE|70|100|30|2|1|2|0"]
_GOOD_REQUEST = _GOOD_BEFORE + ["OK:PROMOTE_REQUESTED|Battlecry|PROMOTION_BATTLECRY"]
_GOOD_AFTER = ["PROMOTE_AFTER|1|100|100|0|0|0|0|1"]  # healed +50, moves used


def test_game_state_promote_reads_back_and_verifies():
    conn = NS(execute_write=AsyncMock(side_effect=[_GOOD_REQUEST, _GOOD_AFTER]))
    gs = GameState(conn)
    result = asyncio.run(gs.promote_unit(131079, "PROMOTION_BATTLECRY"))
    assert result.startswith("PROMOTED|Battlecry|PROMOTION_BATTLECRY")
    assert "verified promotion applied" in result
    assert "HP 70/100->100/100" in result
    assert "moves 2->0" in result
    assert "stored 1->0" in result
    assert "offered 2->0" in result
    assert "owned 0->1 (+1)" in result
    assert conn.execute_write.await_count == 2
    first, second = [c.args[0] for c in conn.execute_write.await_args_list]
    assert "UnitCommandTypes.PROMOTE" in first and "RequestCommand" in first
    assert "u:GetID() == 131079" in first and "u:GetID() == 131079" in second
    assert "131079 % 65536" not in first
    for forbidden in ("SetPromotion", "SetDamage", "ChangeStoredPromotions"):
        assert forbidden not in first and forbidden not in second
    assert "RequestCommand" not in second


def test_game_state_promote_failure_never_falls_back():
    conn = NS(execute_write=AsyncMock(return_value=[
        "ERR:PROMOTION_NOT_OFFERED|PROMOTION_BATTLECRY is not currently offered",
    ]))
    gs = GameState(conn)
    result = asyncio.run(gs.promote_unit(131079, "PROMOTION_BATTLECRY"))
    assert result.startswith("Error: PROMOTION_NOT_OFFERED")
    assert conn.execute_write.await_count == 1  # no read-back, no direct edit


def test_game_state_promote_accepts_heal_and_unconsumed_moves():
    # Promotion applied; HP rose by +50, movement NOT consumed, stored unchanged:
    # all legitimate engine/mod variations — accepted and reported as observed.
    conn = NS(execute_write=AsyncMock(side_effect=[
        _GOOD_REQUEST, ["PROMOTE_AFTER|1|100|100|0|2|1|1|1"],
    ]))
    result = asyncio.run(GameState(conn).promote_unit(131079, "PROMOTION_BATTLECRY"))
    assert result.startswith("PROMOTED|Battlecry|PROMOTION_BATTLECRY")
    assert "HP 70/100->100/100" in result
    assert "moves 2->2" in result
    assert "stored 1->1" in result
    assert "owned 0->1 (+1)" in result
    assert "INVARIANT" not in result
    assert conn.execute_write.await_count == 2

    # Modded promotion with no heal either: still accepted, HP reported.
    conn2 = NS(execute_write=AsyncMock(side_effect=[
        _GOOD_REQUEST, ["PROMOTE_AFTER|1|70|100|30|0|0|0|1"],
    ]))
    result2 = asyncio.run(GameState(conn2).promote_unit(131079, "PROMOTION_BATTLECRY"))
    assert result2.startswith("PROMOTED|Battlecry|PROMOTION_BATTLECRY")
    assert "HP 70/100->70/100" in result2


def test_game_state_promote_only_hard_invariant_is_promotion_applied():
    # HasPromotion is true but the unit did not gain a new owned promotion.
    conn = NS(execute_write=AsyncMock(side_effect=[
        _GOOD_REQUEST, ["PROMOTE_AFTER|1|100|100|0|0|0|0|0"],
    ]))
    result = asyncio.run(GameState(conn).promote_unit(131079, "PROMOTION_BATTLECRY"))
    assert result.startswith("Error: PROMOTION_INVARIANT_FAILED")
    assert "owned promotions 0 -> 0 (expected +1)" in result


def test_game_state_promote_unconfirmed_never_resends(monkeypatch):
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    from civ_mcp import game_state as gs_mod

    conn = NS(execute_write=AsyncMock(side_effect=[
        _GOOD_REQUEST,
        ["PROMOTE_AFTER|0|70|100|30|2|1|2|0"],
        ["PROMOTE_AFTER|0|70|100|30|2|1|2|0"],
        ["PROMOTE_AFTER|0|70|100|30|2|1|2|0"],
        ["PROMOTE_AFTER|0|70|100|30|2|1|2|0"],
        ["PROMOTE_AFTER|0|70|100|30|2|1|2|0"],
    ]))
    result = asyncio.run(GameState(conn).promote_unit(131079, "PROMOTION_BATTLECRY"))
    assert result.startswith("UNCONFIRMED:PROMOTION_NOT_CONFIRMED")
    assert conn.execute_write.await_count == 1 + gs_mod._PROMOTE_READBACK_ATTEMPTS
    calls = [c.args[0] for c in conn.execute_write.await_args_list]
    assert sum("RequestCommand" in c for c in calls) == 1
    assert all("RequestCommand" not in c for c in calls[1:])


# ---------------------------------------------------------------------------
# Espionage: new missions + dynamic hashes
# ---------------------------------------------------------------------------

def test_spy_operation_table_includes_new_missions_and_no_hardcoded_hashes():
    assert le._SPY_OP_TYPES["LISTENING_POST"] == "UNITOPERATION_SPY_LISTENING_POST"
    assert le._SPY_OP_TYPES["DISRUPT_ROCKETRY"] == "UNITOPERATION_SPY_DISRUPT_ROCKETRY"
    assert le._SPY_OP_TYPES["FOMENT_UNREST"] == "UNITOPERATION_SPY_FOMENT_UNREST"
    assert le._SPY_OP_TYPES["BREACH_DAM"] == "UNITOPERATION_SPY_BREACH_DAM"
    for name in ("LISTENING_POST", "DISRUPT_ROCKETRY", "FOMENT_UNREST", "BREACH_DAM"):
        assert name in le.SPY_MISSIONS
    assert not hasattr(le, "_SPY_OP_HASHES")
    assert "-1766334630" not in open(le.__file__, encoding="utf-8").read()


_ESPIONAGE_STUB = r"""
me = 0
Game = {GetLocalPlayer=function() return 0 end}
Locale = {Lookup=function(x) return tostring(x) end}
checked = {}
requested = nil
requested_params = nil
UnitOperationTypes = {PARAM_X0="x0", PARAM_Y0="y0"}
GameInfo = {
  Units={[9]={UnitType="UNIT_SPY"}},
  UnitOperations={
    UNITOPERATION_SPY_TRAVEL_NEW_CITY={Index=30, Hash=1111},
    UNITOPERATION_SPY_FOMENT_UNREST={Index=31, Hash=4321},
    UNITOPERATION_SPY_BREACH_DAM={Index=32, Hash=8765},
  },
}
spy_unit = {}
function spy_unit:GetType() return 9 end
function spy_unit:GetX() return 5 end
function spy_unit:GetY() return 6 end
function spy_unit:GetID() return 55 end
function spy_unit:GetOwner() return 0 end
function spy_unit:GetName() return "Agent 3" end
function spy_unit:GetMovesRemaining() return 2 end
function spy_unit:GetSpyOperation() return -1 end
local spy_exp = {}
function spy_exp:GetLevel() return 2 end
function spy_exp:GetExperiencePoints() return 4 end
function spy_unit:GetExperience() return spy_exp end
Players = {[0]={GetUnits=function() return {Members=function() return ipairs({spy_unit}) end} end}}
CityManager = {GetCityAt=function() return nil end}
UnitManager = {}
function UnitManager.GetUnit(player, idx) if idx == 55 then return spy_unit end return nil end
function UnitManager.CanStartOperation(u, h, a, b)
  table.insert(checked, h)
  return true
end
function UnitManager.RequestOperation(u, h, params)
  requested = h
  requested_params = params
end
"""


def _spy_lua():
    lua = _runtime()
    lua.execute(_ESPIONAGE_STUB)
    return lua


@pytest.mark.parametrize("mission,expected_hash", [
    ("LISTENING_POST", 4321),  # mapped to FOMENT row in the stub below
    ("FOMENT_UNREST", 4321),
    ("BREACH_DAM", 8765),
])
def test_spy_mission_dynamic_hash_from_operation_row(mission, expected_hash):
    lua = _spy_lua()
    if mission == "LISTENING_POST":
        lua.execute(
            "GameInfo.UnitOperations.UNITOPERATION_SPY_LISTENING_POST = {Index=33, Hash=4321}"
        )
    code = le.build_spy_mission(55, mission, 10, 20)
    assert "GameInfo.UnitOperations[" in code and ".Hash" in code
    out = _run(lua, code)
    assert _lua_list(lua, "checked") == [expected_hash]
    assert lua.globals().requested == expected_hash
    params = lua.globals().requested_params
    assert params["x0"] == 10 and params["y0"] == 20
    assert any(f"OK:SPY_MISSION|{mission}" in s for s in out)


def test_spy_mission_missing_row_reports_unavailable_without_request():
    lua = _spy_lua()
    lua.execute("GameInfo.UnitOperations.UNITOPERATION_SPY_DISRUPT_ROCKETRY = nil")
    out = _run(lua, le.build_spy_mission(55, "DISRUPT_ROCKETRY", 10, 20))
    assert any("ERR:MISSION_UNAVAILABLE|DISRUPT_ROCKETRY" in s for s in out)
    assert lua.globals().requested is None
    assert _lua_list(lua, "checked") == []


def test_spy_travel_uses_dynamic_hash():
    lua = _spy_lua()
    out = _run(lua, le.build_spy_travel(55, 10, 20))
    assert _lua_list(lua, "checked") == [1111]
    assert lua.globals().requested == 1111
    assert any("OK:SPY_TRAVEL" in s for s in out)


def test_spy_unknown_mission_still_refused():
    code = le.build_spy_mission(55, "NOT_A_MISSION", 1, 2)
    assert "ERR:UNKNOWN_MISSION" in code
    assert "RequestOperation" not in code
    code2 = le.build_spy_mission(55, "TRAVEL", 1, 2)
    assert "ERR:UNKNOWN_MISSION" in code2


def test_get_spies_query_uses_dynamic_hashes_for_available_ops():
    lua = _spy_lua()
    out = _run(lua, le.build_get_spies_query())
    spies = le.parse_spies_response(out)
    assert len(spies) == 1
    assert spies[0].unit_id == 55
    assert 'ERR:UNIT_NOT_FOUND' in _run(lua,le.build_spy_travel(65536+55,10,20))
    assert "FOMENT_UNREST" in spies[0].available_ops
    assert "BREACH_DAM" in spies[0].available_ops
    checked = _lua_list(lua, "checked")
    assert 4321 in checked and 8765 in checked
    # rows absent from GameInfo.UnitOperations are skipped (no stale hashes)
    assert checked == [1111, 4321, 8765]  # TRAVEL + the two rows present in stub


# ---------------------------------------------------------------------------
# Server: propose_trade passes concrete clauses and quantities
# ---------------------------------------------------------------------------

def _ctx(gs):
    logger = NS(
        _turn=1,
        log_error=AsyncMock(),
        log_tool_call=AsyncMock(),
        session_id="offline",
        set_turn=Mock(),
    )
    app = NS(
        game=gs,
        logger=logger,
        camera=NS(push=Mock()),
        spatial=NS(record=AsyncMock(), set_turn=Mock()),
        watchdog=NS(arm=Mock()),
    )
    return NS(request_context=NS(lifespan_context=app))


def test_server_propose_trade_binds_joint_war_target_to_items(monkeypatch):
    monkeypatch.setattr(server.heartbeat, "write", Mock())
    gs = NS(test_trade=AsyncMock(return_value="ok"), propose_trade=AsyncMock(return_value="ok"))
    ctx = _ctx(gs)

    asyncio.run(server.propose_trade(ctx, 1, joint_war_target=2, mode="test"))
    offer2, request2 = gs.test_trade.await_args.args[1:3]
    asyncio.run(server.propose_trade(ctx, 1, joint_war_target=3, mode="test"))
    offer3, request3 = gs.test_trade.await_args.args[1:3]
    assert offer2 != offer3 and request2 != request3
    for items, tgt in ((offer2, 2), (request2, 2), (offer3, 3), (request3, 3)):
        clause = [i for i in items if i["type"] == "AGREEMENT"][0]
        assert clause["subtype"] == "JOINT_WAR"
        assert clause["target_player"] == tgt
        assert clause["war_type"] == "FORMAL_WAR"

    asyncio.run(server.propose_trade(ctx, 1, joint_war_target=2, joint_war_type="holy_war"))
    offer_holy = gs.propose_trade.await_args.args[1]
    assert [i for i in offer_holy if i["type"] == "AGREEMENT"][0]["war_type"] == "HOLY_WAR"


def test_server_propose_trade_refuses_bad_joint_war_before_sending(monkeypatch):
    monkeypatch.setattr(server.heartbeat, "write", Mock())
    gs = NS(test_trade=AsyncMock(return_value="ok"), propose_trade=AsyncMock(return_value="ok"))
    ctx = _ctx(gs)
    for target in (1, -1, 63):
        res = asyncio.run(server.propose_trade(ctx, 1, joint_war_target=target))
        assert res.startswith("Error: joint_war_target")
    res = asyncio.run(
        server.propose_trade(ctx, 1, joint_war_target=2, joint_war_type="NOT_A_WAR")
    )
    assert res.startswith("Error: unknown joint_war_type")
    gs.propose_trade.assert_not_awaited()
    gs.test_trade.assert_not_awaited()


def test_server_propose_trade_resource_quantities(monkeypatch):
    monkeypatch.setattr(server.heartbeat, "write", Mock())
    gs = NS(test_trade=AsyncMock(return_value="ok"), propose_trade=AsyncMock(return_value="ok"))
    ctx = _ctx(gs)
    asyncio.run(server.propose_trade(
        ctx, 1, mode="test",
        offer_resources="RESOURCE_IRON:5,RESOURCE_SILK,RESOURCE_IRON:2",
        request_resources="RESOURCE_TEA:3",
    ))
    offer, request = gs.test_trade.await_args.args[1:3]
    res_offer = {i["name"]: i["amount"] for i in offer if i["type"] == "RESOURCE"}
    assert res_offer == {"RESOURCE_IRON": 7, "RESOURCE_SILK": 1}
    res_req = {i["name"]: i["amount"] for i in request if i["type"] == "RESOURCE"}
    assert res_req == {"RESOURCE_TEA": 3}
    for item in offer + request:
        if item["type"] == "RESOURCE":
            assert item["duration"] == 30

    for bad in ("RESOURCE_IRON:0", "RESOURCE_IRON:x", "IRON:2", "RESOURCE_IRON:5:7"):
        res = asyncio.run(server.propose_trade(ctx, 1, offer_resources=bad, mode="test"))
        assert res.startswith("Error:")
    assert gs.test_trade.await_count == 1
