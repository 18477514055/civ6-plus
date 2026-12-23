"""MCP -> resident FastAPI -> in-memory Lua 5.3. No live game or input."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_plus_contract import World, LuaRuntime, BOOT, plus, Resident
from civ_mcp.plus import plus_units
if LuaRuntime:
    from test_plus_contract import TestClient,create_app
    from civ_mcp import plus_orders

MOVE={'boot':BOOT,'turn':71,'unit_id':65536,'from_x':0,'from_y':0,'target_x':1,'target_y':0}
FIXTURE='''
run=''; IsMulti=false;visible=true;ready=true;stop=false;allow=true;combat=false;foreign=false
GameConfiguration.IsAnyMultiplayer=function()return IsMulti end
local p=Players[0];function p:IsTurnActive()return ready end
function p:GetDiplomacy() return self end;function p:IsAtWarWith(i)return combat and i==1 end
function UI.IsGameCoreBusy() return false end
local function plot(x,y)
 return {GetX=function()return x end,GetY=function()return y end,GetIndex=function()return x+y*5 end,
         GetFeatureType=function()return feature or -1 end,GetResourceType=function()return -1 end}
end
Map={GetGridSize=function()return 5,2 end,GetPlot=plot,GetPlotByIndex=function(i)return plot(i%5,i//5)end,
     GetPlotDistance=function(x,y,a,b)return math.abs(x-a)+math.abs(y-b) end}
local vis={IsVisible=function(self,x,y)return visible end,IsUnitVisible=function()return visible end}
PlayersVisibility={[0]=vis}; GameInfo={Units={[1]={UnitType='UNIT_WARRIOR'}},UnitCommands={},
    UnitOperations={UNITOPERATION_FORTIFY={Hash=11}}}
actor={moves=2,attacks=1,x=0,y=0,id=65536,activity=0}
function actor:GetX()return self.x end;function actor:GetY()return self.y end
function actor:GetID()return self.id end;function actor:GetOwner()return 0 end
function actor:GetComponentID()return {id=self.id,player=0} end
function actor:GetUnitType()return 1 end;function actor:GetMovesRemaining()return self.moves end
function actor:GetAttacksRemaining()return self.attacks end;function actor:HasMovedIntoZOC()return zoc or false end
function actor:IsReadyToMove()return self.moves>0 end
function p:GetUnits()return {Members=function()return ipairs({actor})end}end
local enemy={GetID=function()return 88 end,GetOwner=function()return 1 end,GetMaxDamage=function()return 100 end,
             GetDamage=function()return damage or 0 end}
Units={GetUnitsInPlotLayerID=function()if foreign then return {enemy} end;return {} end}
Cities={GetCityInPlot=function()return nil end};MapLayers={ANY=1}
CombatManager={IsAttackChangeWarState=function()if war then return {2} end return {} end}
UnitOperationTypes={MOVE_TO=6,SWAP_UNITS=7,RANGE_ATTACK=8,AIR_ATTACK=9,PARAM_X=1,PARAM_Y=2,PARAM_MODIFIERS=3}
UnitOperationMoveModifiers={NONE=0,ATTACK=1};UnitCommandTypes={WAKE=10}; ActivityTypes={ACTIVITY_AWAKE=0}
UnitManager={GetActivityType=function(u)return u.activity end,GetQueuedDestination=function()return queue end,
    GetReachableMovement=function()return {0,1,2} end,GetReachableTargets=function()return {1} end,
    GetMoveToPathEx=function(u,t) if t==3 then return {plots={0,1,2,3},turns={0,1,1,2}} end
        return {plots={0,t},turns={0,1}} end,
    CanStartOperation=function()return allow end,CanStartCommand=function()return allow end,
    RequestCommand=function(u,k)writes=writes+1;u.activity=5 end,
    RequestOperation=function(u,k,a)
        writes=writes+1
        if stop then return end
        if k==11 then u.activity=4;return end
        if foreign then u.attacks=0;damage=34;return end
        assert(a[3]==0 and not war);u.x=math.min(2,a[1]);u.y=a[2];u.moves=u.moves-u.x
        if a[1]==3 then queue=3 end
    end}
'''


TACTICAL='''
actor.x=6;actor.y=6;actor.moves=3
GameInfo.Units[1].UnitType='UNIT_SCOUT'
function Map.GetGridSize()return 13,13 end
function Map.GetPlot(x,y)
 local q={};function q:GetIndex()return x+y*13 end;function q:GetX()return x end;function q:GetY()return y end
 function q:GetTerrainType()
  if x<3 and y<7 then return 15 end
  if y==8 and x>5 and x<9 then return 5 end
  if x==8 and y==6 then return 4 end
  return (x+y)%5==0 and 1 or (y>6 and 3 or 0)
 end
 function q:GetFeatureType()return -1 end;function q:GetDistrictType()return -1 end
 function q:GetImprovementType()return -1 end;function q:IsRiver()return false end
 function q:GetOwner()return -1 end;function q:GetRouteType()return -1 end
 return q
end
function Map.GetPlotByIndex(i)return Map.GetPlot(i%13,i//13)end
local vision=PlayersVisibility[0]
function vision:IsRevealed(x,y)return true end
function vision:IsVisible(x,y)return x>=2 and y>=2 and y<11 end
function UnitManager.GetReachableMovement()
 local out={}; for y=3,9 do for x=3,9 do
  local dx=x-y//2-3;local dy=y-6;local t=Map.GetPlot(x,y)
  if math.max(math.abs(dx),math.abs(dy),math.abs(dx+dy))<=3 and t:GetTerrainType()~=5 and x<9 then table.insert(out,t:GetIndex())end
 end end;return out
end
function UnitManager.GetMoveToPathEx()return {plots={84,85,86,87,88},turns={0,1,1,2,2}} end
'''


@unittest.skipIf(LuaRuntime is None,'requires Expanded venv and local Lua 5.3 fixture')
class Orders(unittest.TestCase):
    def setUp(self):
        self.world=World();self.vm=self.world.lua;self.vm.execute(FIXTURE)
        self.app=create_app(SimpleNamespace(conn=self.world))
        self.client=TestClient(self.app,client=('127.0.0.1',111))
        self.addCleanup(self.client.close)
        self.api=Resident('.',lambda:True)
        def request(path,payload=None,timeout=25):
            r=self.client.get(path) if payload is None else self.client.post(path,json=payload)
            r.raise_for_status();return r.json()
        self.api.request=request
        ctx=patch.object(plus,'API',self.api);ctx.start();self.addCleanup(ctx.stop)

    def call(self,name,**args):
        out=plus.handle({'method':'tools/call','id':1,'params':{'name':name,'arguments':args}})['result']
        raw=out['content'][0]['text'];self.assertFalse(raw.startswith('ERROR:'),raw)
        return json.loads(raw)

    def test_pick_reach_move_and_verify(self):
        roster=self.call('get_movable_units',ready_only=True)
        unit=roster['units'][0]
        reach=self.call('get_unit_reach',unit_id=unit['unit_id'],target_x=1,target_y=0)
        self.assertTrue(reach['target_reachable']);self.assertEqual(reach['landing'],{'x':1,'y':0})
        result=self.call('move_unit',boot=roster['boot'],turn=roster['turn'],unit_id=unit['unit_id'],from_x=unit['x'],from_y=unit['y'],target_x=1,target_y=0,confirm=True)
        self.assertEqual(result['status'],'ARRIVED',result)
        self.assertEqual(result['after']['moves'],1)
        self.assertEqual(self.call('get_movable_units')['units'][0]['x'],1)
        self.assertEqual(self.vm.eval('writes'),1)

    def test_preview_and_dedup(self):
        plan=self.call('move_unit',**MOVE);self.assertEqual(plan['status'],'PREVIEW',plan)
        self.assertEqual(self.vm.eval('writes'),0)
        args=dict(ticket=plan['ticket'],confirm=True)
        r=self.call('execute_unit_order',**args);self.assertEqual(r['status'],'ARRIVED')
        self.assertTrue(self.call('execute_unit_order',**args)['duplicate'])
        self.assertEqual(self.call('get_unit_order_receipt',ticket=plan['ticket']),r)
        self.assertEqual(self.vm.eval('writes'),1)

    def test_tactical_overlay(self):
        self.vm.execute(TACTICAL)
        t=plus.DISPATCH['get_unit_reach'](dict(unit_id=65536,target_x=10,target_y=6,include_map=True))
        self.assertTrue(t['_png'].startswith(b'\x89PNG'))
        self.assertEqual(t['landing'],{'x':8,'y':6})
        self.assertEqual(t['map']['clipped_reach'],0)
        self.assertFalse(t['target_reachable'])
        self.assertEqual(self.vm.eval('writes'),0)

    def test_refuse_stale(self):
        for change in ["turn=72","actor.x=2","actor.moves=1","actor.id=131072","boot='other'",'hotseat=true','IsMulti=true','ready=false','allow=false','feature=2','visible=false','victory=0','war=true','zoc=true']:
            with self.subTest(change=change):
                self.vm.execute(FIXTURE+"turn=71;boot='"+BOOT+"';hotseat=false;victory=-1;feature=nil;war=false;zoc=false")
                plan=self.call('preview_unit_order',action='move',**MOVE)
                self.vm.execute(change)
                r=self.call('execute_unit_order',ticket=plan['ticket'],confirm=True)
                self.assertEqual(r['status'],'BLOCKED',r);self.assertTrue(r['reason'])
                self.assertEqual(self.vm.eval('writes'),0)

    def test_attack_and_move_are_separate(self):
        self.vm.execute('foreign=true')
        self.assertEqual(self.call('move_unit',**MOVE,confirm=True)['reason'],'NOT_AT_WAR')
        self.vm.execute('combat=true')
        options=self.call('get_unit_targets',unit_id=65536)['candidates']
        self.assertIn(dict(action='melee',target_x=1,target_y=0),options)
        self.assertEqual(self.call('move_unit',**MOVE,confirm=True)['reason'],'MOVE_IS_NOT_ATTACK')
        self.assertEqual(self.vm.eval('writes'),0)
        plan=self.call('preview_unit_order',action='melee',**MOVE)
        result=self.call('execute_unit_order',ticket=plan['ticket'],confirm=True)
        self.assertEqual(result['status'],'ATTACK_SPENT',result)
        self.assertEqual(result['after']['target_hp_1_88'],66)

    def test_partial_not_arrived(self):
        move=dict(MOVE,target_x=3,confirm=True)
        self.assertEqual(self.call('move_unit',**move)['reason'],'NOT_REACHABLE_THIS_TURN')
        r=self.call('move_unit',**move,march=True)
        self.assertEqual(r['status'],'PARTIAL',r);self.assertEqual(r['after']['x'],2)
        self.assertEqual(r['after']['queued'],3);self.assertEqual(self.vm.eval('writes'),1)

    def test_no_movement_not_success(self):
        self.vm.execute('stop=true')
        r=self.call('move_unit',**MOVE,confirm=True)
        self.assertFalse(r['ok']);self.assertEqual(r['status'],'UNCONFIRMED');self.assertEqual(self.vm.eval('writes'),1)

    def test_lost_response_no_replay(self):
        plan=self.call('move_unit',**MOVE); original=self.world.execute_in_state_once
        async def lost(index,code,timeout):
            lines=await original(index,code,timeout)
            if index==13:raise ConnectionError('lost after send')
            return lines
        self.world.execute_in_state_once=lost
        for i in range(2):
            r=self.call('execute_unit_order',ticket=plan['ticket'],confirm=True)
            self.assertEqual(r['status'],'OUTCOME_UNKNOWN')
        self.assertEqual(self.vm.eval('writes'),1)

    def test_postures(self):
        for action in ('fortify','wake'):
            plan=self.call('preview_unit_order',action=action,**{k:MOVE[k] for k in plus_units.BASE})
            r=self.call('execute_unit_order',ticket=plan['ticket'],confirm=True)
            self.assertEqual(r['status'],'STATE_CHANGED',r)

    def test_route_validation(self):
        route=plus_units.ROUTE
        for patch_args in [{'turn':True},{'action':'delete'},{'code':'bad'},{'from_y':-1},{'target_y':'0;bad'}]:
            r=self.client.post(route,json={'mode':'preview','order':dict({'action':'move',**MOVE},**patch_args)})
            self.assertEqual(r.status_code,400)
        self.assertEqual(self.client.post(route,json={},headers={'origin':'http://localhost'}).status_code,403)
        self.assertEqual(self.vm.eval('writes'),0)

    def test_all_fragments_compile(self):
        self.assertEqual(plus_units.SPECS,plus_orders.SPECS)
        for action,names in plus_orders.SPECS.items():
            order={k:MOVE[k] for k in plus_units.BASE};order['action']=action
            params=dict(key='PROMOTION_BATTLECRY' if action=='promote' else 'IMPROVEMENT_FARM',other_unit_id=65537,**MOVE)
            order.update({k:params[k] for k in names})
            for mode in ['preview','execute','read']:
                self.vm.compile(plus_orders.lua(order,mode))

    def test_city_tile(self):
        self.vm.execute('''
        local a={GetOwner=function()return 0 end,GetID=function()return 65539 end}
        local b={GetOwner=function()return 0 end,GetID=function()return 65540 end}
        function PlayersDummy() return {Members=function()return ipairs({a,b})end} end
        Players[0].GetCities=PlayersDummy;local current=a;local locked=0
        Map.GetPlot=function(x,y)return {GetX=function()return x end,GetY=function()return y end,
            GetOwner=function()return 0 end,GetIndex=function()return x+5*y end}end
        Cities.GetPlotPurchaseCity=function()return current end
        CityCommandTypes={MANAGE=1,SWAP_TILE_OWNER=2,PARAM_MANAGE_CITIZEN=3,PARAM_SWAP_TILE_OWNER=4,PARAM_X=5,PARAM_Y=6}
        CityCommandResults={PLOTS=1,CITIZENS=2,LOCKED_CITIZENS=3,MAX_CITIZENS=4}
        CityManager={GetCommandTargets=function(c,h,q)return {{1},{1},{locked},{1}}end,
        RequestCommand=function(c,h,q)assert(q[5]==1 and q[6]==0);writes=writes+1
        if h==1 then assert(q[3]);locked=1 else assert(h==2 and q[4]);current=c end end}
        ''')
        args=dict(turn=71,boot=BOOT,target_x=1,target_y=0,confirm=True)
        a=self.call('manage_city_tile',action='citizen_click',city_id=65539,**args)
        self.assertEqual(a['status'],'CITIZENS_CHANGED',a)
        self.assertEqual(a['after']['locked'],1)
        b=self.call('manage_city_tile',action='transfer_tile',city_id=65540,**args)
        self.assertEqual(b['status'],'TILE_TRANSFERRED',b)
        self.assertEqual(self.vm.eval('writes'),2)

    def test_move_work(self):
        self.vm.execute('''
        local b={works={12,-1}};local city={GetID=function()return 15 end,GetOwner=function()return 0 end,GetBuildings=function()return b end}
        Players[0].GetCities=function()return {Members=function()return ipairs({city})end}end
        function b:HasBuilding(i)return true end;function b:GetNumGreatWorkSlots(i)return 2 end
        function b:GetGreatWorkInSlot(id,i)return self.works[i+1]end
        function b:GetGreatWorkSlotType()return 3 end;function b:GetGreatWorkTypeFromIndex()return 4 end
        GameInfo.Buildings={BUILDING_PALACE={Index=7}};GameInfo.GreatWorkSlotTypes={[3]={GreatWorkSlotType='SLOT'}}
        GameInfo.GreatWorks={[4]={GreatWorkObjectType='BOOK'}}
        GameInfo.GreatWork_ValidSubTypes=function()local done=false;return function()
        if not done then done=true;return {GreatWorkObjectType='BOOK',GreatWorkSlotType='SLOT'} end end end
        PlayerOperations={MOVE_GREAT_WORK=1,PARAM_PLAYER_ONE=2,PARAM_CITY_SRC=3,PARAM_CITY_DEST=4,
        PARAM_BUILDING_SRC=5,PARAM_BUILDING_DEST=6,PARAM_GREAT_WORK_INDEX=7,PARAM_SLOT=8}
        UI.RequestPlayerOperation=function(id,k,params)assert(k==1 and params[7]==12 and params[8]==1)
        writes=writes+1;b.works={-1,12} end
        ''')
        args=dict(boot=BOOT,turn=71,city_id=15,to_city_id=15,building='BUILDING_PALACE',to_building='BUILDING_PALACE',slot=0,to_slot=1,work_index=12)
        self.assertEqual(self.call('move_great_work',**args)['status'],'PREVIEW')
        self.assertEqual(self.vm.eval('writes'),0)
        r=self.call('move_great_work',**args,confirm=True)
        self.assertEqual(r['status'],'WORK_MOVED',r)
        self.assertEqual(self.call('move_great_work',**args,confirm=True)['status'],'BLOCKED')
        self.assertEqual(self.vm.eval('writes'),1)
