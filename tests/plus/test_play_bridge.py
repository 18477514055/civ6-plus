"""Real Plus MCP dispatch -> Expanded ASGI -> resident order runner -> Lua 5.3."""
import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_plus_contract import BOOT, World, Resident, plus, LuaRuntime
if LuaRuntime is None:
    pytest.skip('requires Lua 5.3 and Expanded',allow_module_level=True)
from fastapi.testclient import TestClient as Client
from civ_mcp.web_api import create_app
from civ_mcp import play_orders as po

SCENE=r'''
cityName='维也纳'; cityId=65537; qsize=1; moves=2; run=0
local city={GetName=function()return cityName end,GetID=function()return cityId end,GetOwner=function()return 0 end}
function city:GetBuildQueue()return self end
function city:GetSize()return qsize end
function city:GetAt(i) if i==0 and qsize>0 then return {UnitType=1} end end
local p=Players[0]
function p:GetCities()return {Members=function()return ipairs({city})end}end
CityCommandTypes={NAME_CITY=5,PARAM_NAME=99}
CityOperationTypes={BUILD=7,PARAM_INSERT_MODE=8,VALUE_REMOVE_AT=9,PARAM_QUEUE_LOCATION=10}
CityManager={CanStartCommand=function()return true end,CanStartOperation=function()return true end,
 RequestCommand=function(c,k,t)assert(c==city and k==5);writes=writes+1;if not noop then cityName=t[99] end end,
 RequestOperation=function(c,k,t)assert(c==city and k==7 and t[8]==9 and t[10]==0); writes=writes+1;qsize=0 end}
local u={GetID=function()return 131071 end,GetOwner=function()return 0 end,GetX=function()return 4 end,
 GetY=function()return 5 end,GetMovesRemaining=function()return moves end,GetType=function()return 1 end,GetHeroClassType=function()return 3 end}
function p:GetUnits() return {Members=function()return ipairs({u})end}end
Map={GetPlot=function()return {GetX=u.GetX,GetY=u.GetY,GetImprovementType=function()return 6 end}end}
GameInfo={Units={[1]={UnitType='UNIT_HERO'}},HeroClasses={[3]={UnitType='UNIT_HERO',HeroClassType='HEROCLASS_H'}},
 HeroClassUnitCommands=function() local done=false;return function()if not done then done=true;return {HeroClassType='HEROCLASS_H',UnitCommandType='UNITCOMMAND_GRANT_ENVOY'} end end end,
 Improvements={IMPROVEMENT_BARBARIAN_CAMP={Index=6}},UnitCommands={UNITCOMMAND_GRANT_ENVOY={Hash=9},UNITCOMMAND_TREAT_WITH_CLAN_RAID={Hash=10}}}
UnitManager={CanStartCommand=function()return moves>0 end,RequestCommand=function(v,k)assert(v==u and (k==9 or k==10));moves=0;writes=writes+1 end}
function p:GetFavor()return 15 end
DB={MakeHash=function(k)return k end}; Game.GetCurrentTurnSegment=function()return 'TURNSEG_WORLDCONGRESS_2' end
Game.GetWorldCongress=function()return {IsInSession=function()return true end, GetVotesandFavorCost=function()return {MaxVotes=1,[0]=0} end,
 GetProposals=function()return {Proposals={{ProposalsOfType={{Sender=3,Target=4,Type=10,TypeName='DISCUSSION_TEST'}}}}} end}end
PlayerOperations={WORLD_CONGRESS_DISCUSSION_VOTE=1,WORLD_CONGRESS_SUBMIT_TURN=2,PARAM_PLAYER_ONE=3,PARAM_PLAYER_TWO=4,PARAM_WORLD_CONGRESS_VOTES=5}
UI.RequestPlayerOperation=function(id,op,t)assert(id==0 and (op==2 or (op==1 and t[3]==3 and t[4]==4 and t[5]==1)));writes=writes+1 end
UI.RequestAction=function(act)assert(act==11);ends=(ends or 0)+1 end
'''

@pytest.fixture
def scene(monkeypatch):
    w=World();w.lua.execute(SCENE)
    gs=SimpleNamespace(conn=w)
    api=Resident('.',lambda:True)
    with Client(create_app(gs),client=('127.0.0.1',1122)) as http:
        def request(path,body=None,timeout=25):
            response=http.get(path) if body is None else http.post(path,json=body)
            if response.status_code!=200:raise RuntimeError(response.text)
            return response.json()
        api.request=request;monkeypatch.setattr(plus,'API',api)
        def call(name,**kw):
            r=plus.handle(dict(method='tools/call',id=4,params=dict(name=name,arguments=kw)))['result']
            text=r['content'][0]['text'];assert not text.startswith('ERROR:'),text
            return json.loads(text)
        def preview(action='rename_city',**params):
            if action=='rename_city' and not params:params=dict(city_id=65537,name='王城"\\西')
            return call('preview_play_action',action=action,boot=BOOT,turn=71,params=params)
        def send(t):return call('execute_play_action',ticket=t,confirm=True)
        yield SimpleNamespace(**locals(),g=w.lua.globals())

def test_catalog_and_compilation(scene):
    rows=scene.call('play_action_catalog')['actions']
    assert set(rows)==set(po.modules())
    assert {r['group'] for r in rows.values()}=={'actions','decisions','heroes','economies','common','council','ballot'}
    for action,(group,spec,body) in po.modules().items():
        a=dict(boot=BOOT,turn=71,action=action,**{k:{'int':1,'text':'南城','type':'TYPE_X'}[t] for k,t in spec.items()})
        po.validate(a,po.modules())
        for options in ({},{'reading':True},{'expected':{'actor.x':'number|1'}}):
            code=po.script(a,(group,spec,body),**options)
            assert len(code.encode())<64000
            scene.w.lua.compile(code)
    assert scene.g.writes==0

def test_send_once_and_local_only(scene):
    s=scene
    assert s.http.post('/api/plus/play',json={'mode':'catalog'},headers={'origin':'null'}).status_code==403
    pre=s.preview();assert pre['before']['name']=='维也纳' and s.g.writes==0
    t=pre['ticket']
    for value in (False,1,'true'):
        assert s.http.post('/api/plus/play',json=dict(mode='execute',ticket=t,confirm=value)).status_code==400
    result=s.send(t);assert result['status']=='CHANGE_OBSERVED' and result['after']['name']=='王城"\\西',result
    assert s.call('get_play_receipt',ticket=t)==result
    assert s.send(t)['duplicate'] and s.g.writes==1
    assert 'ticket' not in s.preview()

@pytest.mark.parametrize('change',["cityName='新城'",'turn=72','boot="another"','hotseat=true','victory=0'])
def test_recheck(scene,change):
    t=scene.preview()['ticket'];scene.w.lua.execute(change)
    assert scene.send(t)['status']=='BLOCKED' and scene.g.writes==0
    assert scene.send(t)['duplicate']

def test_expiry(scene,monkeypatch):
    t=scene.preview()['ticket'];later=po.time.monotonic()+181
    monkeypatch.setattr(po,'time',SimpleNamespace(monotonic=lambda:later))
    assert scene.send(t)['reason']=='PREVIEW_EXPIRED' and scene.g.writes==0

def test_timeout_and_no_effect(scene):
    s=scene;s.g.noop=True
    assert s.send(s.preview()['ticket'])['status']=='UNCONFIRMED'
    t=s.preview()['ticket'];normal=s.w.execute_in_state_once
    async def lost(*args,**kwargs):
        output=await normal(*args,**kwargs)
        if s.g.writes==2:raise TimeoutError('receipt lost')
        return output
    s.w.execute_in_state_once=lost
    assert s.send(t)['status']=='OUTCOME_UNKNOWN'
    assert s.send(t)['duplicate'] and s.g.writes==2

def test_cancelled_during_dispatch_has_single_receipt(scene):
    async def run():
        w=scene.w;runner=po.PlayOrders()
        pre=await runner.handle(w,dict(mode='preview',order=dict(action='rename_city',boot=BOOT,turn=71,city_id=65537,name='莱茵')))
        sent=asyncio.Event();normal=w.execute_in_state_once
        async def interrupted(*args,**kwargs):
            out=await normal(*args,**kwargs)
            if scene.g.writes:
                sent.set();await asyncio.Future()
            return out
        w.execute_in_state_once=interrupted
        order=dict(mode='execute',ticket=pre['ticket'],confirm=True)
        task=asyncio.create_task(runner.handle(w,order))
        await asyncio.wait_for(sent.wait(),1)
        assert (await runner.handle(w,order))['status']=='DISPATCHING'
        task.cancel()
        with pytest.raises(asyncio.CancelledError):await task
        r=await runner.handle(w,order)
        assert r['status']=='OUTCOME_UNKNOWN' and r['duplicate'] and scene.g.writes==1
    asyncio.run(run())

def test_standard_size_map_through_lua_http_and_mcp(scene):
    scene.w.lua.execute('''
    local function no()return -1 end
    local plot={GetOwner=no,GetRouteType=no,GetFeatureType=no,GetDistrictType=no,GetImprovementType=no,
        GetResourceType=no,GetTerrainType=function()return 0 end,IsRiver=function()return false end}
    Map.GetGridSize=function()return 84,54 end;Map.GetPlot=function()return plot end
    PlayersVisibility={[0]={IsRevealed=function(self,x,y)return x<83 end,IsVisible=function(self,x,y)return x<82 end}}
    MapLayers={ANY=1};Units={GetUnitsInPlotLayerID=function(x,y)assert(x<82);return {} end}
    Cities={GetCityInPlot=function(x,y)assert(x<82)end}
    ''')
    reply=plus.handle({'method':'tools/call','id':1,'params':{'name':'get_map_view','arguments':{}}})['result']
    assert not reply['isError'],reply['content'][0]['text']
    result=json.loads(reply['content'][0]['text'])
    assert result['visibility']==dict(visible=4428,revealed=54,unknown=54)
    assert result['width']==84 and result['height']==54 and 'tiles' not in result
    assert reply['content'][1]['data'].startswith('iVBOR') and not scene.g.writes

@pytest.mark.parametrize('action,params',[('queue_remove',dict(city_id=65537,index=0)),('grant_envoy',dict(unit_id=131071)),('raid_clan',dict(unit_id=131071))])
def test_cross_group(scene,action,params):
    p=scene.preview(action,**params);assert p['ok'],p
    assert scene.g.writes==0
    r=scene.send(p['ticket']);assert r['status']=='CHANGE_OBSERVED',r
    assert scene.g.writes==1

def test_special_session(scene):
    s=scene
    assert s.preview('submit_special_session')['status']=='BLOCKED'
    abstain=s.preview('submit_with_abstentions');assert abstain['before']['unrequested']==1
    p=s.preview('support_discussion',sender_id=3,target_id=4,discussion_type='DISCUSSION_TEST',votes=1)
    assert p['ok'],p
    r=s.send(p['ticket']);assert r['status']=='UNCONFIRMED',r
    assert s.send(abstain['ticket'])['status']=='BLOCKED'
    t=s.preview('submit_special_session')['ticket'];assert s.send(t)['end_requested']
    assert s.gs._pending_end_turn and s.gs._pending_end_turn_from==71
    assert s.send(t)['duplicate'] and s.g.writes==2 and s.g.ends==1
    assert s.preview('submit_special_session')['status']=='BLOCKED'


def test_queries_to_orders(scene):
    s=scene
    s.w.lua.execute('''
    local p=Players[0];local c;for _,v in p:GetCities():Members() do c=v end;local d={}
    function d:GetID()return 101 end;function d:GetCity()return c end
    function d:GetX()return 3 end;function d:GetY()return 4 end
    function p:GetDistricts()return {Members=function()return ipairs({d})end}end
    function c:CanProduce(h)return h==1 end
    function GameInfo.Projects() local n=0;return function() n=n+1;if n<=2 then return {Hash=n,ProjectType='PROJECT_CREATE_HERO_'..n} end end end
    CityCommandResults={PLOTS=1,MODIFIERS=2,MODIFIER_IS_TARGET=5}
    function CityManager.GetCommandTargets()return {{10,11,12},{5,5,5}}end
    function UnitManager.GetCommandTargets()return {{10,11}}end
    CityCommandTypes.RANGE_ATTACK=7
    UnitCommandTypes={PARAM_X=1,PARAM_Y=2};UnitOperationTypes=UnitCommandTypes
    function GameInfo.HeroClassUnitCommands()local done=false;return function()if not done then done=true;return {HeroClassType='HEROCLASS_H',UnitCommandType='UNITCOMMAND_TRANSFORM_UNIT'}end end end
    GameInfo.UnitCommands.UNITCOMMAND_TRANSFORM_UNIT={Hash=9,InterfaceMode='MODE'}
    PlayersVisibility={[0]={IsVisible=function(self,x,y)return x~=11 end,IsUnitVisible=function(self,u)return u.x==10 end}}
    Map.GetGridSize=function()return 84,54 end
    Map.GetPlotByIndex=function(i)return {GetX=function()return i end,GetY=function()return 8 end}end
    MapLayers={ANY=1};damage=0
    Units={GetUnitsInPlotLayerID=function(x,y)assert(x~=11);return {{x=x,GetID=function()return 7 end,GetOwner=function()return 63 end,GetDamage=function()return damage end}}end}
    CityManager.RequestCommand=function(obj,h,t)assert(obj==d and h==7 and t[1]==10 and t[2]==8);damage=35;writes=writes+1 end
    ''')
    hero=s.call('get_hero_targets',unit_id=131071)
    assert set(hero['commands'][0]['targets'])=={'10'}
    city=s.call('get_mode_city_options',city_id=65537)
    assert [p['item'] for p in city['projects']]==['PROJECT_CREATE_HERO_1']
    options=city['districts'][0]['targets'];assert set(options)=={'10'} and s.g.writes==0
    t=s.preview('district_strike',**options['10'])['ticket']
    assert s.send(t)['status']=='CHANGE_OBSERVED' and s.g.writes==1

def test_district_price_guard(scene):
    s=scene
    s.w.lua.execute('''
    local p=Players[0];local c;for _,v in p:GetCities():Members() do c=v end
    local row={Index=4,Hash=5,DistrictType='DISTRICT_TEST',RequiresPlacement=true}
    GameInfo.Districts=setmetatable({DISTRICT_TEST=row},{__call=function()local nextRow=row;return function()local v=nextRow;nextRow=nil;return v end end})
    GameInfo.Projects=function()return function()end end;GameInfo.Yields={YIELD_GOLD={Index=1},YIELD_FAITH={Index=2}}
    function c:HasBeenPlaced()return false end;function c:GetGold()return self end
    cost=50;function c:GetPurchaseCost(y,h)assert(y==1 and h==5);return cost end
    function p:CanAfford(id,h)return id==65537 and h==5 end
    Map.GetGridSize=function()return 84,54 end;district=-1
    Map.GetPlot=function()return {GetDistrictType=function()return district end,GetOwner=function()return 0 end,
        GetFeatureType=function()return -1 end,CanHaveDistrict=function()return true end}end
    PlayersVisibility={[0]={IsVisible=function()return true end}}
    CityOperationTypes={PARAM_X=1,PARAM_Y=2,PARAM_DISTRICT_TYPE=3};CityOperationResults={SUCCESS_CONDITIONS=7}
    CityCommandTypes={PURCHASE=8,PARAM_YIELD_TYPE=4,PARAM_DISTRICT_TYPE=3}
    CityManager.CanStartCommand=function(c,h,a,b)local t=type(a)=='table' and a or b;return t[4]==1 end
    CityManager.RequestCommand=function(obj,h,t)assert(obj==c and h==8 and t[1]==4 and t[2]==8 and t[3]==5 and t[4]==1);writes=writes+1;district=4;balance=balance-cost end
    ''')
    items=s.call('get_mode_city_options',city_id=65537)['purchases'];assert len(items)==1 and items[0]['cost']==50
    def quote():return s.preview('purchase_district',city_id=65537,district='DISTRICT_TEST',yield_type='YIELD_GOLD',x=4,y=8)
    t=quote()['ticket'];s.g.cost=60
    assert s.send(t)['status']=='BLOCKED' and s.g.writes==0
    assert s.send(quote()['ticket'])['after']['balance']==40 and s.g.writes==1


def test_escape_only_on_current_notification(scene):
    s=scene
    s.w.lua.execute('''
    local p=Players[0];escapeReads=0;first=0;dismissed=false
    EndTurnBlockingTypes={ENDTURN_BLOCKING_SPY_CHOOSE_ESCAPE_ROUTE=1}
    NotificationManager={GetFirstEndTurnBlocking=function()return first end,
      Find=function()return {IsDismissed=function()return dismissed end,GetEndTurnBlocking=function()return 1 end,GetMessage=function()return 'escape' end}end}
    function p:GetDiplomacy()return self end
    function p:GetNextEscapingSpyID()escapeReads=escapeReads+1;return 131071 end
    Cities={GetPlotPurchaseCity=function()return {} end};GameInfo.Districts={DISTRICT_CITY_CENTER={Index=8}}
    PlayerOperations={SET_ESCAPE_ROUTE=9,PARAM_DISTRICT_TYPE=10}
    UI.RequestPlayerOperation=function(me,k,t)assert(k==9 and t[10]==8);dismissed=true;writes=writes+1 end
    ''')
    def plan():return s.preview('spy_escape',notification_id=101,district='DISTRICT_CITY_CENTER')
    assert plan()['status']=='BLOCKED' and s.g.escapeReads==0
    s.g.first=1;t=plan()['ticket'];assert s.g.escapeReads==1
    assert s.send(t)['after']['active'] is False and s.g.escapeReads==2
    assert plan()['status']=='BLOCKED' and s.g.escapeReads==2 and s.g.writes==1
