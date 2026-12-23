"""Offline InGame simulations for M12, M17 and M20. No resident connection."""
import asyncio
from unittest.mock import AsyncMock, Mock

import pytest
from lupa.lua53 import LuaRuntime

from civ_mcp.game_state import GameState
from civ_mcp.lua import governance as gov
from civ_mcp.narrate import narrate_governors
from civ_mcp.plus.plus_economies import dispatch


@pytest.fixture
def vm():
    lua = LuaRuntime()
    lua.execute('''
    function rows(t) return function()
        local i=0; return function() i=i+1; return t[i] end
    end end
    function yes() return true end
    function no() return false end
    function zero() return 0 end
    function self(x) return x end
    function members(t) return {Members=function() return ipairs(t) end} end
    GameCapabilities={HasCapability=yes}
    Game={GetLocalPlayer=zero, GetCurrentGameTurn=function() return 256 end}
    Locale={Lookup=self}
    p={IsAlive=yes,IsMajor=yes,GetGovernors=self,GetCulture=self,GetInfluence=self,GetDiplomacy=self,
       GetCities=function() return members({}) end, GetUnits=function() return members({}) end}
    Players={[0]=p}; GameInfo={Buildings=rows({})}
    ''')
    return lua


def execute(vm, code):
    lines = []
    vm.globals().print = lines.append
    vm.execute(code)
    return lines


def view(vm, name):
    api = Mock()
    api.session.return_value = dict(phase='PLAYER_TURN', player=0, turn=256, boot='offline')
    api.lua.side_effect = lambda code, state: execute(vm, code)
    return dispatch('get_' + name, {}, api)[name]


MC = 'monopolies_and_corporations'
SS = 'secret_societies'


@pytest.mark.parametrize('mode,count', [(SS, 'society_count'), (MC, 'industry_count')])
def test_mode_off_unknown_unavailable(vm, mode, count):
    vm.execute('GameCapabilities.HasCapability=no')
    off = view(vm, mode)
    assert off['mode_status'] == 'disabled' and off[count] is None and not off['gaps']
    vm.execute('GameCapabilities.HasCapability=yes')
    unavailable = view(vm, mode)
    assert unavailable['mode_status'] == 'enabled' and unavailable[count] is None and unavailable['gaps']
    vm.execute('GameCapabilities=nil')
    assert view(vm, mode)['mode_status'] == 'unknown'


def test_callable_societies_hash_and_missing_promotion_api(vm):
    vm.execute('''
    GameInfo.SecretSocieties=rows({{Index=0, Hash=-999, SecretSocietyType='S', GovernorType='G'}})
    GameInfo.Governors=rows({{GovernorType='G',Hash=33}})
    p.GetSecretSociety=function() return -999 end
    p.CanEverAppointGovernor=no
    ''')
    data = view(vm, SS)
    assert data['society_count'] == 1 and data['secret_societies_table_available']
    assert data['member_society'] == 'S' and data['member_society_index'] == 0
    row, = data['societies']
    assert row['joined'] and row['promotions_owned'] is None and row['promotion_count'] is None
    assert row['has_governor'] is None
    vm.execute('GameInfo.SecretSocieties=rows({}); p.GetSecretSociety=function() return -1 end')
    assert view(vm, SS)['society_count'] == 0


def test_industry_without_econ_and_visibility_gap(vm):
    vm.execute('''
    GameInfo.Civics={CIVIC_MERCANTILISM={Index=0}}; p.HasCivic=no
    GameInfo.Improvements_MODE=rows({{ImprovementType='CUSTOM',Industry=0,Corporation=1}})
    GameInfo.Improvements={[1]={ImprovementType='CUSTOM',Hash=42}}
    local plot={GetX=zero,GetY=zero,GetOwner=zero,GetImprovementType=function() return 1 end,GetResourceType=zero}
    p.GetCities=function() return members({{GetBuildings=self}}) end
    Map={GetCityPlots=function() return {GetPurchasedPlots=function() return {0} end} end,
         GetPlotByIndex=function() return plot end, GetGridSize=function() return 1,1 end}
    PlayersVisibility={[0]={IsVisible=no}}
    ''')
    data = view(vm, MC)
    assert data['improvements_mode_available'] and data['share_status'] == 'locked'
    assert data['industry_count'] == 0 and data['corporation_count'] == 1
    assert data['luxury_count'] is None and data['corporations'][0]['pillaged'] is None
    vm.execute('PlayersVisibility=nil; p.HasCivic=nil')
    data = view(vm, MC)
    assert data['corporation_count'] is None and len(data['corporations']) == 1
    assert data['share_status'] == 'unknown'


def test_index_only_member_and_governor_collection(vm):
    vm.execute('''
    local s={Index=3,Hash=-88,SecretSocietyType='S',GovernorType='G'}
    GameInfo.SecretSocieties={[-88]=s}
    GameInfo.Governors=rows({{GovernorType='G',Hash=1,SecretSocietyCollection={s}}})
    p.GetSecretSociety=function() return -88 end
    ''')
    data = view(vm, SS)
    assert data['member_society'] == 'S' and data['member_society_index'] == 3
    assert data['society_count'] is None and data['membership_source'] == 'GameInfo'
    assert data['societies'][0]['discovered'] is True
    assert 'secret_societies_table_available' in data['gaps']


def test_free_city_not_an_envoy_target(vm):
    vm.execute('''
    p.HasMet=function(_,i) return i==3 or i==62 end
    p.GetTokensToGive=zero; p.CanGiveTokensToPlayer=no
    GameInfo.Leaders={}; PlayerConfigurations=Players
    for _,i in ipairs({3,62}) do
        Players[i]={IsAlive=yes,IsMajor=no,IsBarbarian=no,GetInfluence=self,
            CanReceiveInfluence=function() return i==3 end,GetTokensReceived=zero,
            GetSuzerain=function() return -1 end,GetLeaderTypeName=function() return 'L' end,
            GetPlayerName=function() assert(i~=62); return 'Minor' end}
    end
    ''')
    city, = gov.parse_city_states_response(execute(vm, gov.build_city_states_query())).city_states
    assert city.player_id == 3
    assert execute(vm, gov.build_send_envoy(62))[0].startswith('ERR:NOT_CITY_STATE')


def test_unassignable_not_idle(vm):
    vm.execute('''
    GameInfo.GovernorsCannotAssign=rows({{GovernorType='GOVERNOR_S',CannotAssign=true}})
    GameInfo.Governors=rows({{GovernorType='GOVERNOR_S',TransitionStrength=100,Hash=9,Name='S',Title='T'}})
    GameInfo.GovernorPromotionSets=rows({}); p.GetGovernorPoints=zero; p.GetGovernorPointsSpent=zero
    p.CanAppoint=no; p.HasGovernor=yes; p.GetGovernor=self
    ''')
    text = narrate_governors(gov.parse_governors_response(execute(vm, gov.build_governors_query())))
    assert 'No city assignment required' in text and 'Unassigned' not in text
    assert execute(vm, gov.build_assign_governor('GOVERNOR_S', 1))[0].startswith('ERR:NOT_ASSIGNABLE')


@pytest.mark.parametrize('change,expected', [
    ('slot=2', 'POLICIES_OBSERVED'), ('', 'POLICIES_UNCONFIRMED'),
    ('slot=2; count=2', 'POLICIES_UNCONFIRMED'), ('slot=2; government=8', 'POLICIES_UNCONFIRMED'),
])
def test_single_policy_request_and_delayed_readback(vm, change, expected, monkeypatch):
    vm.execute('''
    slot=1; count=1; government=3; writes=0
    GameInfo.Policies={[1]={PolicyType='POLICY_A'}, [2]={PolicyType='POLICY_B',Index=2,Hash=55}}
    GameInfo.Policies.POLICY_B=GameInfo.Policies[2]
    p.GetCurrentGovernment=function() return government end; p.GetNumPolicySlots=function() return count end
    p.GetSlotType=zero; p.GetSlotPolicy=function() return slot end; p.CanSlotPolicy=yes
    p.RequestPolicyChanges=function(_,clear,add) assert(clear[1]==0 and add[0]==55); writes=writes+1 end
    UI={RequestPlayerOperation=yes}; PlayerOperations={UNLOCK_POLICIES=1}
    p.GetTechs=self; p.GetScienceYield=function() return 702.3 end
    GameInfo.Units={[1]={UnitType='UNIT_BUILDER'},[2]={MakeTradeRoute=true}}
    p.GetUnits=function() return members({{GetType=function() return 1 end,GetID=zero,GetMaxMoves=function() return 2 end},
        {GetType=function() return 2 end,GetID=function() return 99 end}}) end
    GameInfo.Yields={[0]={YieldType='YIELD_FOOD'}}
    p.GetCities=function() return members({{GetID=zero,GetTrade=self,GetOutgoingRoutes=function()
        return {{OriginCityPlayer=0, DestinationCityPlayer=0,DestinationCityID=11,TraderUnitID=99,
                 OriginYields={{YieldIndex=0,Amount=5}}}} end}}) end
    ''')
    conn = Mock()
    def run(code):
        if conn.execute_write.call_count == 3:
            vm.execute(change)
        return execute(vm, code)
    conn.execute_write = AsyncMock(side_effect=run)
    monkeypatch.setattr(asyncio, 'sleep', AsyncMock())
    receipt = asyncio.run(GameState(conn).set_policies({0: 'POLICY_B'}))
    assert receipt.startswith(expected) and 'SILENT_FAILURE' not in receipt
    assert 'science=702.3' in receipt and 'builderMaxById=[0:2]' in receipt and '99@0>11:YIELD_FOOD:5' in receipt
    assert vm.globals().writes == 1 and 3 <= conn.execute_write.call_count <= 5


@pytest.mark.parametrize('response', [[], ['POLICY_FRAME|0|256|3|1'], TimeoutError()])
def test_missing_slot_is_not_an_empty_slot(response, monkeypatch):
    conn = Mock()
    conn.execute_write = AsyncMock(side_effect=[[
        'POLICY_FRAME|0|256|3|1|0:0:POLICY_A', 'OK:POLICIES_REQUESTED|sent',
    ]] + [response] * 4)
    monkeypatch.setattr(asyncio, 'sleep', AsyncMock())
    receipt = asyncio.run(GameState(conn).set_policies({0: 'NONE'}))
    assert receipt.startswith('POLICIES_UNCONFIRMED')
    assert sum('RequestPolicyChanges(' in call.args[0] for call in conn.execute_write.await_args_list) == 1
