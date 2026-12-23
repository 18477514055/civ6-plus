"""Offline InGame regressions: trap forbidden reads, even inside Lua pcall."""

import pytest

from civ_mcp.lua import diplomacy as dip
from civ_mcp.lua import economy as econ
from civ_mcp.lua import governance as gov
from civ_mcp.lua import great_people as gp
from civ_mcp.lua import religion as rel

lupa = pytest.importorskip("lupa")


_WORLD = r"""
function forbidden(_, key) violation = tostring(key); error('private read: '..violation) end
function no() return false end
function yes() return true end
function same(self) return self end
function zero() return 0 end
function rows(entries)
    return setmetatable(entries, {__call=function(t)
        local n=0; return function() n=n+1; return t[n] end
    end})
end
function members(list) return {Members=function() return ipairs(list) end} end
Game={GetLocalPlayer=zero,GetTradeManager=no,GetQuestsManager=no}
GameInfo={Quests={}, Civics={}, Alliances={}, Leaders={}, Units={[1]={MakeTradeRoute=true}},
          UnitOperations={UNITOPERATION_MAKE_TRADE_ROUTE={Hash=20}}}
Locale={Lookup=same}
function player(id,name)
    return {GetCivilizationShortDescription=function() return name end, GetLeaderName=function() return name end,
      GetPlayerName=function() return name end, GetLeaderTypeName=function() return 'LEADER' end,
      IsAlive=yes, IsMajor=function() return id~=3 end, IsBarbarian=no, IsHuman=no,
      GetDiplomacy=same, HasMet=function(_,i) return i==1 or i==3 end,
      IsAtWarWith=no, GetGrievancesAgainst=zero, GetVisibilityOn=function() return 3 end,
      HasDelegationAt=no, HasEmbassyAt=no, HasDefensivePact=no, GetDiplomaticAI=same,
      GetDiplomaticStateIndex=function() return 3 end, GetDiplomaticModifiers=function() return {} end,
      GetReligion=same, GetReligionInMajorityOfCities=function() return 1 end, GetPantheon=function() return -1 end,
      GetReligionTypeCreated=function() return -1 end, GetFaithBalance=zero,
      GetCities=forbidden, GetUnits=forbidden, GetResources=forbidden, GetTreasury=forbidden,
      GetInfluence=same, CanReceiveInfluence=function() return id==3 end, GetTokensToGive=zero, GetTokensReceived=zero,
      CanGiveTokensToPlayer=yes, GetSuzerain=function() return 2 end}
end
us,them,cs=player(0,'Home'),player(1,'Known'),player(3,'Minor')
Players=setmetatable({[0]=us,[1]=them,[3]=cs},{__index=forbidden})
PlayerConfigurations=Players
PlayerManager={GetAliveMajors=function() return {us,them,{}, {}} end}
us.GetResources=same; us.IsResourceVisible=function(_,hash) return hash==101 end
us.GetTreasury=same; us.GetGoldBalance=zero; us.GetGoldYield=zero; us.GetTotalMaintenance=zero
us.GetTrade=same; us.GetNumOutgoingRoutes=zero; us.GetOutgoingRouteCapacity=function() return 2 end
us.GetGreatPeoplePoints=no
function city(x,owner,name)
    return {GetOwner=function() return owner end,GetX=function() return x end,GetY=zero,
        GetID=function() return 100+x end, GetName=function() return name end, GetPopulation=function() return 4 end,
        IsCapital=no,GetCulturalIdentity=no,GetTrade=same,HasActiveTradingPost=no,
        GetReligion=same,GetMajorityReligion=function() return -1 end,GetReligionsInCity=no}
end
home,seen=city(0,0,'Local'),city(1,1,'Port')
us.GetCities=function() return members({home}) end
-- x=2 revealed but fogged, x=3 visible but owned by an unmet player.
PlayersVisibility={[0]={IsVisible=function(_,x,y) return y==0 and x~=2 end, IsRevealed=yes}}
Map={GetGridSize=function() return 4,1 end, GetPlot=function(x,y)
    if x==2 then forbidden(nil,'fogged plot') end
    return {IsCity=yes,GetOwner=function() return x==3 and 2 or x end}
end}
CityManager={GetCityAt=function(x,y)
    if x>=2 then forbidden(nil,'hidden city') end
    return x==0 and home or seen
end}
trader={GetX=zero, GetY=zero, GetMovesRemaining=function() return 2 end,
        GetType=function() return 1 end, GetID=function() return 10 end}
us.GetUnits=function() return members({trader}) end
UnitManager={GetUnit=function() return trader end, CanStartOperation=no, RequestOperation=forbidden}
UnitOperationTypes={PARAM_X0=1,PARAM_Y0=2,PARAM_X1=3,PARAM_Y1=4}
GameInfo.Resources=rows({
    {Index=1,Hash=101,Name='Silk',ResourceType='RESOURCE_SILK',ResourceClassType='RESOURCECLASS_LUXURY'},
    {Index=2,Hash=102,Name='Private',ResourceType='RESOURCE_PRIVATE',ResourceClassType='RESOURCECLASS_STRATEGIC'}})
GameInfo.Resources.RESOURCE_PRIVATE=GameInfo.Resources[2]
DealItemTypes={GOLD=1,RESOURCES=2,FAVOR=3}
DealDirection={OUTGOING=1,INCOMING=2}
DiplomacyManager={FindOpenSessionID=no, RequestSession=forbidden}
DealManager={GetWorkingDeal=no,HasPendingDeal=no,ClearWorkingDeal=forbidden,GetPossibleDealItems=function(a,b,kind)
    if kind==2 then return {{ForType=1,MaxAmount=2},{ForType=2,MaxAmount=999}} end
    if kind==1 then return {{Duration=30,MaxAmount=8},{Duration=0,MaxAmount=27}} end
    return {}
end}
GameInfo.Religions=rows({{Index=1,Name='Sun',ReligionType='SUN'},{Index=2,Name='Moon',ReligionType='MOON'}})
"""


def run(code, setup=""):
    vm = lupa.LuaRuntime()
    lines = []
    vm.globals().print = lines.append
    vm.execute(_WORLD + setup)
    vm.execute(code)
    assert vm.globals().violation is None
    assert lines[-1] == "---END---"
    assert "Private" not in str(lines)
    return lines[:-1]


def test_diplomacy_only_visible_city_count_and_per_agenda_access():
    lines = run(dip.build_diplomacy_query(), """
        GameInfo.HistoricalAgendas=rows({{LeaderType='LEADER',AgendaType='HIST'}})
        GameInfo.Agendas=setmetatable({[1]={AgendaType='HIST',Name='History',Description='Public'}},{__index=forbidden})
        them.GetAgendasAndVisibilities=function() return {{Agenda=1,Visibility=0},{Agenda=2,Visibility=4}} end
    """)
    civ, = dip.parse_diplomacy_response(lines)
    assert civ.player_id == 1 and civ.num_cities == 1
    assert [c.name for c in civ.visible_cities] == ["Port"]
    assert [a.name for a in civ.agendas] == ["History", "???"]


def test_trade_only_panel_resources_and_visible_cities():
    opts = dip.parse_deal_options_response(run(dip.build_deal_options_query(1)))
    assert (opts.their_gold, opts.their_gpt) == (27, 8)
    assert opts.their_luxuries == opts.our_luxuries == ["Silk x2"]
    assert opts.our_strategics == opts.their_strategics == []
    assert [c.name for c in opts.their_cities] == ["Port"]
    opts = dip.parse_deal_options_response(run(dip.build_deal_options_query(1),
                                             "DealManager=nil; PlayersVisibility=nil"))
    assert not opts.their_luxuries and not opts.their_cities


@pytest.mark.parametrize("code", [
    dip.build_deal_options_query(2), dip.build_form_alliance(2, "MILITARY"),
    dip.build_propose_peace(2), dip.build_respond_to_deal(2, True),
    dip.build_send_diplo_action(2, "DECLARE_SURPRISE_WAR"),
    dip.build_send_diplo_action(2, "DENOUNCE"), gov.build_send_envoy(2),
])
def test_unmet_rejected_before_player_lookup(code):
    assert run(code)[0].startswith("ERR:NOT_MET")


@pytest.mark.parametrize("builder", [dip.build_test_trade, dip.build_propose_trade])
@pytest.mark.parametrize("item", [{"type": "RESOURCE", "name": "RESOURCE_PRIVATE"},
                                  {"type": "CITY", "city_id": 102}])
def test_hidden_deal_item_cannot_be_probed(builder, item):
    assert run(builder(1, [], [item]))[0].startswith("ERR:INCOMPLETE_DEAL")


def test_incoming_deal_filters_unrevealed_items_and_unmet_sessions():
    setup = """
        ContextPtr={LookUpControl=no}
        function DiplomacyManager.FindOpenSessionID(_,i) if i==1 then return 7 end end
        function makeItem(id)
            return {GetFromPlayerID=function() return 1 end,GetType=function() return 2 end,
                    GetSubType=zero,GetAmount=function() if id==2 then forbidden(nil,'hidden amount') end; return 1 end,GetDuration=zero,
                    GetValueType=function() return id end,GetValueTypeID=function() return GameInfo.Resources[id].Name end}
        end
        function DealManager.GetWorkingDeal() return {GetItemCount=function() return 2 end,
            Items=rows({makeItem(1),makeItem(2)})} end
    """
    assert any("Silk" in l for l in run(dip.build_pending_deals_query(), setup))
    assert any("RESOURCE_SILK" in l for l in run(dip.build_diplomacy_session_query(), setup))
    assert run(dip.build_respond_to_deal(1, True), setup)[0].startswith("ERR:INCOMPLETE_DEAL")


def test_suzerain_and_claimant_do_not_disclose_unmet_identity():
    cs, = gov.parse_city_states_response(run(gov.build_city_states_query())).city_states
    assert (cs.player_id, cs.suzerain_id, cs.suzerain_name) == (3, -1, "Unknown")
    lines = run(gp.build_great_people_query(), """
        Game.GetGreatPeople=function() return {GetTimeline=function() return {
           {Class=1,Individual=1,Claimant=2},{Class=1,Individual=1,Claimant=1}} end} end
        GameInfo.GreatPersonClasses={[1]={Name='Artist'}}; GameInfo.Eras={}
        GameInfo.GreatPersonIndividuals={[1]={Name='A',ActionEffectTextOverride='X'}}
        Locale.Lookup=function(x) return x=='X' and 'Art' or x end
    """)
    assert [p.claimant for p in gp.parse_great_people_response(lines)] == ["Unknown", "Known"]


def test_religion_counts_known_majorities_but_never_infers_victory():
    status = rel.parse_religion_status_response(run(rel.build_religion_status_query()))
    assert [c.city_name for c in status.cities] == ["Local", "Port"]
    result, = status.summary
    assert (result.civs_with_majority, result.total_majors) == (2, 4)
    assert not rel.parse_religion_status_response(run(rel.build_religion_status_query(),
                                                     "PlayerManager=nil")).summary


def test_religion_choices_use_anonymous_ui_availability():
    setup = """
        Game.GetReligion=function() return {
            IsInSomeReligion=function(_,i) return i==3 end, IsInSomePantheon=function(_,i) return i==1 end,
            HasBeenFounded=function(_,i) return i==1 end} end
        GameInfo.Beliefs=rows({})
        for i=1,4 do GameInfo.Beliefs[i]={Index=i,BeliefType='B'..i,Name='B'..i,Description='Effect',
            BeliefClassType=i<3 and 'BELIEF_CLASS_PANTHEON' or 'BELIEF_CLASS_FOLLOWER'} end
    """
    pan = rel.parse_pantheon_status_response(run(rel.build_pantheon_status_query(), setup))
    assert [b.belief_type for b in pan.available_beliefs] == ["B2"]
    info = rel.parse_religion_beliefs_response(run(rel.build_religion_beliefs_query(), setup))
    assert info.available_religions == [("MOON", "Moon")]
    assert [b.belief_type for b in info.beliefs_by_class["BELIEF_CLASS_FOLLOWER"]] == ["B4"]


def test_trade_destinations_require_engine_approval_no_fallback():
    code = econ.build_trade_destinations_query(10)
    assert run(code) == ["WARN:CANNOT_START|CanStartOperation blocked all destinations."]
    lines = run(code, "UnitManager.CanStartOperation=yes")
    assert [d.city_name for d in econ.parse_trade_destinations_response(lines)] == ["Port"]
    for build in (econ.build_make_trade_route, econ.build_teleport_to_city):
        assert run(build(10, 2, 0))[0].startswith("ERR:")
        assert run(build(10, 3, 0))[0].startswith("ERR:")


@pytest.mark.parametrize("pid,cid,expected", [(1, 101, "Port"), (1, 102, "?"), (2, 103, "?")])
def test_active_trade_keeps_own_route_without_hidden_destination(pid, cid, expected):
    setup = """
        function home:GetOutgoingRoutes() return {{TraderUnitID=10,OriginCityPlayer=0,OriginCityID=100,
          DestinationCityPlayer=%d,DestinationCityID=%d, OriginYields={{YieldIndex=2,Amount=3}},
          DestinationYields={{YieldIndex=2,Amount=5}}}} end
    """ % (pid, cid)
    status = econ.parse_trade_routes_response(run(econ.build_trade_routes_query(), setup))
    route, = status.traders
    assert status.active_count == 1 and route.on_route and route.origin_yields == "Gold:3"
    assert route.route_dest == expected
    assert route.dest_yields == ("Gold:5" if expected == "Port" else "")
