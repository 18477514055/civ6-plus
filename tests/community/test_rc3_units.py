"""Local Lua 5.3 replays. No game, socket, disk state, or HTTP requests."""
import asyncio
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

import pytest

from civ_mcp import plus_orders as orders
from civ_mcp.game_state import GameState
from civ_mcp.lua import great_people as gp, units
from civ_mcp.narrate import narrate_gp_advisor, narrate_great_people, narrate_builder_tasks
from civ_mcp.plus import plus_roster

BOOT = '1234567890abcdef12345678'
BASE = dict(boot=BOOT,turn=283,unit_id=131079,from_x=0,from_y=0)
WORLD = '''
function val(v)return function()return v end end
function members(t)return {Members=function()return ipairs(t)end}end
function db(r)return setmetatable({[r.ProjectType or r.BuildingType]=r},{__call=function() local v=r;return function()local x=v;v=nil;return x end end})end
yes,no,zero=val(true),val(false),val(0)
writes=0;turn=283; hp=67; work=-1; charges=0;progress=65
GameConfiguration={GetValue=function()return boot end,IsAnyMultiplayer=no,IsHotseat=no}
Game={GetLocalPlayer=zero,GetCurrentGameTurn=function()return turn end,GetWinningTeam=val(-1)}
Locale={Lookup=function(s)return s end}; UI={IsGameCoreBusy=no}
p={IsAlive=yes,IsHuman=yes,IsTurnActive=yes,IsAtWarWith=yes,HasMet=yes,IsResourceVisible=yes};Players={[0]=p}
p.GetDiplomacy=val(p);p.GetResources=val(p)
a={GetOwner=zero,GetID=val(131079),GetMovesRemaining=val(1),IsReadyToMove=yes,GetName=val('Zhang'),GetType=val(4),GetX=zero,GetY=zero,
   GetActionCharges=zero,IsGreatPerson=yes,GetActivationHighlightPlots=val({1,3}),GetBuildCharges=function()return charges end,
   GetComponentID=val({}),GetAttacksRemaining=val(1),GetMaxDamage=val(100),GetDamage=zero}
a.GetGreatPerson=val(a);p.GetUnits=val(members({a}))
c={GetID=val(65543),GetOwner=zero,GetName=val('Aachen'),HasBuilding=yes,GetNumGreatWorkSlots=val(2),
   GetGreatWorkInSlot=function(_,i,j)assert(i==8); if j==0 then return 0 end;return work end,
   GetX=zero,GetY=zero,GetCurrentProductionTypeHash=val(-123),GetProjectProgress=function(_,i)assert(i==27);return progress end}
c.GetBuildings=val(c);c.GetBuildQueue=val(c);c.GetDistricts=val(members({a}));p.GetCities=val(members({c}))
function plot(x,y)return {GetX=val(x),GetY=val(y),GetIndex=val(x),GetDistrictType=val(x==0 and 2 or -1),
    GetOwner=function()assert(x~=3);return 0 end,IsMountain=no,IsWater=val(x==4),GetImprovementType=val(x==4 and 4 or -1),
    IsImprovementPillaged=yes, GetResourceType=val(-1)}end
Map={GetGridSize=function()return 8,1 end,GetPlot=plot,GetPlotByIndex=function(i)return plot(i,0)end,
    GetPlotDistance=function(x,y,u,v)return math.abs(x-u)end, GetCityPlots=val({GetPurchasedPlots=val({3,4,4})})}
vis={IsVisible=function(_,x)return x~=3 end,IsUnitVisible=yes};PlayersVisibility={[0]=vis}
Cities={GetCityInPlot=val(nil),GetPlotPurchaseCity=function(t)assert(t:GetIndex()~=3);return c end}
enemy={GetOwner=val(1),GetID=val(91),GetType=val(4),GetMaxDamage=val(100),GetDamage=function()return 100-hp end}
MapLayers={ANY=0};Units={GetUnitsInPlotLayerID=function(x)if x==1 then return {enemy} end;return {} end}
GameInfo={Units={[4]={UnitType='UNIT_GREAT_MERCHANT',GreatPersonClass='GREAT_PERSON_CLASS_MERCHANT',Combat=1,Range=2}},
    Districts={[2]={DistrictType='DISTRICT_SPACEPORT'}},Buildings=db({BuildingType='BUILDING_GOV_SCIENCE',Index=8}),
    Projects=db({ProjectType='PROJECT_SATELLITE',Index=27,Hash=-123}),Improvements={[4]={ImprovementType='IMPROVEMENT_OFFSHORE_OIL_RIG'}},
    UnitCommands={UNITCOMMAND_ACTIVATE_GREAT_PERSON={Hash=11},UNITCOMMAND_PROJECT_PRODUCTION={Hash=12}}}
UnitManager={CanStartCommand=function(_,_,loose,strict)assert(loose==false and strict==true);return true end,
    RequestCommand=function(_,hash,params)assert(params==nil);writes=writes+1; if hash==11 then work=44 end end,
    CanStartOperation=yes,RequestOperation=function()writes=writes+1;a.GetAttacksRemaining=zero end}
UnitOperationTypes={RANGE_ATTACK=5,PARAM_X=1,PARAM_Y=2,PARAM_MODIFIERS=3};UnitOperationMoveModifiers={NONE=0}
CombatManager={IsAttackChangeWarState=val({})}
'''
PEOPLE = '''
entry={Class=1,Individual=8,Cost=855,ActionEffectText='Appeal'};points=878;eligible=true
past={};timeline={entry};g={GetTimeline=val(timeline),GetPastTimeline=val(past),GetRejectCost=val(171),
    CanRecruitPerson=function()return eligible end,CanRejectPerson=function()return eligible end,
    GetPatronizeCost=function(_,me,id,y)if y==57 then return 540 end;return 1000000 end,CanPatronizePerson=yes}
Game.GetGreatPeople=val(g);GameInfo.GreatPersonClasses={[1]={Name='Engineer',Index=1}}
GameInfo.GreatPersonClasses.ENGINEER=GameInfo.GreatPersonClasses[1]
GameInfo.GreatPersonIndividuals={[8]={Name='Aalto',GreatPersonClassType='ENGINEER'}};GameInfo.Eras={}
p.GetGreatPeoplePoints=val({GetPointsTotal=function()return points end,GetPointsPerTurn=val(27)})
p.GetReligion=val({GetFaithBalance=val(4195.4)});p.GetTreasury=val({GetGoldBalance=val(67)})
YieldTypes={GOLD=22,FAITH=57};PlayerOperations={PARAM_GREAT_PERSON_INDIVIDUAL_TYPE=1,PARAM_YIELD_TYPE=2,
    REJECT_GREAT_PERSON=11,RECRUIT_GREAT_PERSON=12,PATRONIZE_GREAT_PERSON=13}
UI.RequestPlayerOperation=function(me,op,r)assert(me==0 and r[1]==8);writes=writes+1
    if op==11 then assert(r[2]==nil) elseif op==13 then assert(r[2]==57) else assert(op==12)end end
'''


class World:
    lua_states={1:'InGame',2:'GameCore_Tuner'}
    def __init__(self):
        self.lua=pytest.importorskip('lupa.lua53').LuaRuntime()
        self.lua.globals().boot=BOOT
        self.lua.execute(WORLD)
        self.transition=''
        self.reads=0

    def run(self,code):
        if self.lua.globals().writes:
            self.reads+=1
            if self.reads==2:
                self.lua.execute(self.transition)
        lines=[]
        self.lua.globals().print=lines.append
        self.lua.execute(code)
        assert lines.pop()=='---END---'
        return lines

    @asynccontextmanager
    async def exclusive(self):yield
    async def refresh_lua_states(self):pass
    async def execute_in_state_once(self,index,code,timeout):return self.run(code)
    async def execute_write(self,code):return self.run(code)

    def order(self,action,**params):
        handler=orders.UnitOrders()
        preview=asyncio.run(handler.handle(self,dict(mode='preview',order=dict(BASE,action=action,**params))))
        assert preview['status']=='PREVIEW',preview
        body=dict(mode='execute',ticket=preview['ticket'],confirm=True)
        out=asyncio.run(handler.handle(self,body))
        assert asyncio.run(handler.handle(self,body))['duplicate']
        assert self.lua.globals().writes==1
        return out


@pytest.fixture
def world(monkeypatch):
    monkeypatch.setattr(asyncio,'sleep',AsyncMock())
    return World()


def test_t283_pass_keeps_candidate_uses_class_points(world):
    world.lua.execute(PEOPLE)
    world.transition='points=707;entry.Cost=684;eligible=false'
    gs=GameState(world)
    offer,=asyncio.run(gs.get_great_people())
    assert (offer.reject_points,offer.points_per_turn)==(171,27)
    result=asyncio.run(gs.reject_great_person(8))
    for value in ('quote_GP_POINTS:171','gp_points:878->707','faith:4195.4->4195.4','threshold:855->684','candidate_current:true->true','PASS_OBSERVED'):
        assert value in result,result
    assert world.lua.globals().writes==1
    assert 'faith_cost' not in result
    world.lua.execute('points=734;turn=284')
    assert asyncio.run(gs.get_great_people())[0].eligibility=='PASS_OBSERVED_T283'
    assert 'INELIGIBLE_OR_PASSED' in asyncio.run(gs.recruit_great_person(8))
    world.lua.execute("boot='other'")
    assert asyncio.run(gs.get_great_people())[0].eligibility=='INELIGIBLE_OR_PASSED'
    assert world.lua.globals().writes==1


@pytest.mark.parametrize('change,reason',[
    ("g.GetEarnConditionsText=val('restricted')",'EARN_CONDITIONS'),
    ('g.CountPeopleReceivedByPlayer=val(1);GameInfo.GreatPersonClasses[1].MaxPlayerInstances=1','PLAYER_CLASS_LIMIT'),
    ('points=5','BELOW_THRESHOLD'),('g.CanRecruitPerson=nil','UNKNOWN'),
    ('entry.Individual=nil','NO_CURRENT_CANDIDATE')])
def test_t179_block_reasons_do_not_trigger_request(world,change,reason):
    world.lua.execute(PEOPLE+'eligible=false;'+change)
    gs=GameState(world)
    assert reason in narrate_great_people(asyncio.run(gs.get_great_people()))
    assert reason in asyncio.run(gs.recruit_great_person(8))
    assert world.lua.globals().writes==0


def test_sponsor_hidden_quote_and_observed_recipient(world):
    world.lua.execute(PEOPLE+'eligible=false')
    gs=GameState(world)
    offer,=asyncio.run(gs.get_great_people())
    assert offer.gold_cost is None and offer.faith_cost==540
    assert 'CANNOT_PATRONIZE' in asyncio.run(gs.patronize_great_person(8))
    world.transition='timeline[1]=nil;past[1]={Individual=8,Claimant=0}'
    assert 'RECEIVED_OBSERVED' in asyncio.run(gs.patronize_great_person(8,'YIELD_FAITH'))
    assert world.lua.globals().writes==1


def test_missing_or_stale_balance_never_retries(world):
    world.lua.execute(PEOPLE)
    world.transition='turn=284;points=707;eligible=false'
    assert 'OUTCOME_UNKNOWN' in asyncio.run(GameState(world).reject_great_person(8))
    assert world.lua.globals().writes==1


def test_t107_merchants_use_visible_highlights_and_here_without_district(world):
    result=asyncio.run(GameState(world).get_gp_advisor(7))
    assert {p.district_x:p.can_activate for p in result.cities}=={0:True,1:None}
    assert 'CAN ACTIVATE' in narrate_gp_advisor(result)
    world.lua.execute('a.GetActivationHighlightPlots=nil;UnitManager.CanStartCommand=no')
    result=asyncio.run(GameState(world).get_gp_advisor(131079))
    assert result.highlights_known is False and result.cities[0].can_activate is False


@pytest.mark.parametrize('typed',[False,True])
def test_t218_zero_generic_charges_real_work(world,typed):
    world.lua.execute("GameInfo.Units[4].GreatPersonClass='GREAT_PERSON_CLASS_WRITER'")
    if typed:
        result=world.order('activate')
        assert result['status']=='NEW_WORK_OBSERVED',result
        assert result['new_works']=={'work_65543_8_1':44}
    else:
        assert 'work_65543_8_1' in asyncio.run(GameState(world).activate_great_person(131079))
    advice=asyncio.run(GameState(world).get_gp_advisor(7))
    assert 'BUILDING_GOV_SCIENCE[1]=44' in narrate_gp_advisor(advice)
    assert world.lua.globals().writes==1
    assert not gp.new_works(dict(works_known=True,work_1=44),dict(works_known=True,work_2=44))


def test_t30_delayed_attack_spent_is_not_damage(world):
    world.transition='hp=4'
    out=world.order('ranged',target_x=1,target_y=0)
    assert out['combat']['target_hp_decreased']=={'1_91':[67,4]},out
    assert out['status']=='ATTACK_SPENT' and out['effect']=='OBSERVED'


def test_t286_replacement_or_fog_is_not_a_kill(world):
    world.transition='enemy.GetID=val(92);hp=4'
    out=world.order('ranged',target_x=1,target_y=0)
    assert out['effect']=='UNCONFIRMED' and not out['combat']['damage_observed']
    assert orders.outcome({'action':'ranged'},{'target_city':1,'local_player':0},{'target_city':0})=='UNCONFIRMED'
    assert orders.outcome({'action':'melee'},{'target_city':1,'local_player':0},{'target_city':0})=='CITY_CAPTURE_OBSERVED'


def test_t164_delayed_city_attack_readback(world):
    world.lua.execute('writes=1')
    world.transition='hp=4'
    answer=asyncio.run(units.verify_attack(world,['TARGET_BEFORE|1|91|67'],'CITY_RANGE_ATTACK',1,0))
    assert '67 -> 4' in answer and 'DAMAGE_OBSERVED' in answer
    assert world.lua.globals().writes==1


def test_outer_ring_repair_and_rejected_repair(world):
    tasks,builders=units.parse_builder_tasks(world.run(units.build_builder_tasks_query()))
    task,=tasks
    assert task.x==4 and task.improvement=='REPAIR' and task.can_repair_here is None
    assert 'OFFSHORE_OIL_RIG' in narrate_builder_tasks(tasks,builders)
    world.lua.execute('''a.GetX=val(4);charges=2;GameInfo.Units[4].UnitType='UNIT_BUILDER'
    UnitManager.GetUnit=val(a);UnitManager.CanStartOperation=no;OperationResultsTypes={NO_TARGETS=1}
    GameInfo.UnitOperations={UNITOPERATION_REPAIR={Hash=8}};UnitOperationTypes.PARAM_IMPROVEMENT_TYPE=4''')
    task,=units.parse_builder_tasks(world.run(units.build_builder_tasks_query()))[0]
    assert task.can_repair_here is False
    assert world.run(units.build_repair_improvement(7))[0].startswith('ERR:CANNOT_REPAIR')
    assert world.lua.globals().writes==0


@pytest.mark.parametrize('change,status',[('', 'OUTCOME_UNKNOWN'),('charges=0;progress=105','PROJECT_PROGRESS_OBSERVED')])
def test_royal_society_single_request(world,change,status):
    world.lua.execute("charges=3;GameInfo.Units[4].UnitType='UNIT_BUILDER'")
    world.transition=change
    result=asyncio.run(GameState(world).sacrifice_builder_charges(131079))
    assert status in result,result
    assert world.lua.globals().writes==1


def test_march_arrived_and_ready(world):
    unit=plus_roster._classify(dict(unit_id=131079,x=4,y=0,queued=True,at_queue_target=True,ready=True,moves=1))
    assert unit['recheck_before_end_turn'] and not unit['exhausted']
    world.lua.execute('''UnitManager.GetReachableMovement=val({2});UnitManager.GetMoveToPathEx=val({plots={0,2},turns={0,1}})
    UnitManager.RequestOperation=function()writes=writes+1;a.GetX=val(2)end;UnitOperationTypes.MOVE_TO=4''')
    out=world.order('march',target_x=2,target_y=0)
    assert out['status']=='ARRIVED' and out['arrival']['recheck_before_end_turn']
