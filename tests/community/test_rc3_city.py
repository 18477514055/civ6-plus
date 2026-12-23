"""Offline Lua and queue receipts for the RC3 city regressions."""
import asyncio
from unittest.mock import AsyncMock

import pytest
from lupa.lua53 import LuaRuntime

from civ_mcp.advisor import terrain
from civ_mcp.game_state import GameState
from civ_mcp.lua import cities, map as maps
from civ_mcp.narrate import narrate_empire_resources


@pytest.fixture
def vm():
    lua = LuaRuntime()
    lua.execute('''
    function val(x) return function() return x end end
    function roster(t) return {Members=function() return ipairs(t) end} end
    function db(t) return setmetatable(t,{__call=function() local i=0;return function() i=i+1;return t[i] end end}) end
    zero,yes,no,neg=val(0),val(true),val(false),val(-1)
    Game={GetLocalPlayer=zero}; Locale={Lookup=function(s) return s end}
    city={GetID=val(3),GetName=val('Test'),GetX=zero,GetY=zero,GetOwner=zero}
    queue={CanProduce=yes,GetTurnsLeft=val(3),GetSize=zero};city.GetBuildQueue=val(queue)
    player={GetCities=val(roster({city})),GetUnits=val(roster({})),GetTechs=val({}),
        GetResources=val({IsResourceVisible=yes}),GetDiplomacy=val({HasMet=yes,IsAtWarWith=function()return war end})}
    Players={[0]=player}; PlayersVisibility={[0]={IsVisible=function(_,x)return x~=2 end,IsUnitVisible=yes}}
    GameInfo={Units=db({}),Buildings=db({}),Projects=db({}),Districts=db({DISTRICT_CITY_CENTER={Index=0}}),
        Terrains={[0]={TerrainType='TERRAIN_GRASS_MOUNTAIN'}},Resources=db({}),Improvements={}}
    function tile(x) return {GetIndex=val(x),GetX=val(x),GetY=zero,GetOwner=zero,GetResourceType=neg,
        GetImprovementType=neg,GetFeatureType=neg,GetTerrainType=zero,IsHills=no,IsRiver=no,IsCoastalLand=no} end
    tiles={[0]=tile(0),[1]=tile(1),[2]=tile(2),[4]=tile(4)}
    Map={GetPlotByIndex=function(i)return tiles[i]end,GetPlot=function(x,y)if y==0 then return tiles[x] end end,
         GetPlotDistance=function(x,y,a,b)return math.abs(x-a)end,GetGridSize=function()return 5,1 end,
         GetCityPlots=val({GetPurchasedPlots=val({0,2,4})})}
    CityOperationTypes={PARAM_UNIT_TYPE='u',PARAM_BUILDING_TYPE='b',PARAM_X='x',PARAM_Y='y',BUILD=1,
        PARAM_INSERT_MODE='mode',VALUE_EXCLUSIVE=9};CityOperationResults={PLOTS=5}
    CityCommandTypes={RANGE_ATTACK=7,PARAM_X='x',PARAM_Y='y'};CityCommandResults={PLOTS=5}
    requests=0; function send() requests=requests+1 end
    CityManager={GetCity=val(city),CanStartOperation=yes,RequestOperation=send,RequestCommand=send,
        CanStartCommand=yes,GetCommandTargets=val({[5]={1},[6]={4}})}
    ''')
    return lua


def run(vm, query):
    lines = []
    vm.globals().print = lines.append
    vm.execute(query)
    assert lines.pop() == '---END---'
    return lines


def test_horseman_listing_only_and_explicit_build_denial_never_send(vm):
    vm.execute('''
    horse={UnitType='UNIT_HORSEMAN',Hash=101,Cost=80};GameInfo.Units=db({horse,UNIT_HORSEMAN=horse})
    MilitaryFormationTypes={STANDARD_MILITARY_FORMATION=0}; GameInfo.Yields={YIELD_GOLD={Index=2}}
    city.GetBuildings=val({});city.GetDistricts=val(roster({}))
    city.GetGold=val({});player.GetTrade=val({GetOutgoingRouteCapacity=val(1)})
    function queue:CanProduce(spec,listed,results)
      assert(spec.UnitType==101 and spec.MilitaryFormationType==0)
      return listed or (results and ready==true)
    end
    ''')
    query = cities.build_city_production_query(3)
    order = cities.build_produce_item(3, 'UNIT', 'UNIT_HORSEMAN')
    assert not cities.parse_city_production_response(run(vm, query))
    assert 'queue_eligible=false' in run(vm, order)[0]
    vm.execute('ready=true;CityManager.CanStartOperation=no')
    assert 'requested=false' in run(vm, order)[0] and vm.globals().requests == 0
    vm.execute('CityManager.CanStartOperation=yes')
    assert cities.parse_city_production_response(run(vm, query))[0].item_name == 'UNIT_HORSEMAN'
    assert 'requested=true' in run(vm, order)[0] and vm.globals().requests == 1


def test_wonder_uses_only_visible_build_plots_and_respects_special_mountains(vm):
    vm.execute('''
    GameInfo.Buildings.BUILDING_TEST={Hash=10,Index=3,IsWonder=true}
    CityManager.GetOperationTargets=val({[5]={0,1,2,1,4},[6]={3}})
    tiles[0].CanHaveWonder=no;tiles[1].CanHaveWonder=function(_,i,p,c)return i==3 and p==0 and c==3 end
    tiles[2].CanHaveWonder=function() error('fog') end;tiles[4].CanHaveWonder=yes
    CityManager.CanStartOperation=function(_,_,params)return params.x~=4 end
    ''')
    query = maps.build_wonder_advisor_query(3,'BUILDING_TEST')
    assert [r.x for r in maps.parse_wonder_advisor_response(run(vm,query))] == [1]
    vm.execute('CityManager.GetOperationTargets=val({[6]={1}})')
    assert run(vm,query)[0].startswith('ERR:NO_TILES')


def test_city_fire_and_fourth_ring(vm):
    vm.execute('''
    DefenseTypes={DISTRICT_OUTER=1,DISTRICT_GARRISON=2}
    city.GetDistricts=val(roster({{GetType=zero,GetDefenseStrength=zero,GetMaxDamage=val(100),GetDamage=zero,IsPillaged=no}}))
    city.GetBuildings=val({});city.GetPopulation=val(1);city.GetYield=zero;city.GetCulturalIdentity=val(nil)
    city.GetGrowth=val({GetAmenities=zero,GetHousing=zero,GetFood=zero,GetFoodSurplus=zero,GetGrowthThreshold=zero,GetTurnsUntilGrowth=zero})
    GameInfo.Units[0]={UnitType='UNIT_ARCHER'};GameInfo.Improvements[0]={ImprovementType='IMPROVEMENT_OIL_WELL'}
    tiles[4].GetImprovementType=zero;tiles[4].IsImprovementPillaged=yes;tiles[2].GetOwner=function()error('fog')end
    enemy={GetOwner=val(1),GetType=zero,GetID=val(19),GetMaxDamage=val(100),GetDamage=val(20)}
    Map.GetUnitsAt=function(x) return {Units=function()local once=x>0;return function()if once then once=false;return enemy end end end} end
    war=false
    ''')
    def snapshot():
        return cities.parse_cities_response(run(vm,cities.build_cities_query()))[0][0]
    assert snapshot().pillaged_improvements == ['OIL_WELL@4,0']
    assert not snapshot().attack_targets
    order = cities.build_city_attack(3,1,0)
    assert run(vm,order)[0].startswith('ERR:NO_ENEMY') and vm.globals().requests == 0
    vm.execute('war=true')
    assert snapshot().attack_targets == ['UNIT_ARCHER@1,0(80hp)']
    assert run(vm,order)[1] == 'TARGET_BEFORE|1|19|80'
    vm.execute('CityManager.CanStartCommand=no')
    assert not snapshot().attack_targets
    assert run(vm,order)[0].startswith('ERR:CANNOT_ATTACK') and vm.globals().requests == 1


def test_resource_condition_unknown_not_improved(vm):
    vm.execute('''
    GameInfo.Resources[0]={ResourceType='RESOURCE_OIL',ResourceClassType='RESOURCECLASS_STRATEGIC',Hash=15}
    for _,x in ipairs({0,1,2,4}) do tiles[x].GetResourceType=zero;tiles[x].GetImprovementType=zero end
    tiles[0].IsImprovementPillaged=no;tiles[4].IsImprovementPillaged=yes;tiles[2].GetOwner=function()error('fog')end
    ''')
    data = maps.parse_empire_resources_response(run(vm,maps.build_empire_resources_query()))
    assert [(r.x,r.improved,r.pillaged) for r in data[1]] == [(0,True,False),(1,None,None),(4,False,True)]
    text = narrate_empire_resources(*data)
    assert 'PILLAGED at (4,0)' in text and 'UNKNOWN at (1,0)' in text


def test_found_city_uses_full_check_not_exclusion(vm):
    vm.execute('''
    UnitOperationTypes={FOUND_CITY=11};UnitManager={GetUnit=val(city),CanStartOperation=function(_,op,_,exclusion)
       assert(op==11);return exclusion end}; Map.GetPlotCount=val(0);Map.GetPlot=function(x,y)if x==0 and y==0 then return tiles[0] end end
    tiles[0].IsWater=no;tiles[0].IsMountain=no
    ''')
    assert run(vm,maps.build_settle_advisor_query(3)) == ['NONE']
    assert 'UnitOperationTypes.FOUND_CITY, nil, false' in terrain._EXPANSION_QUERY


def test_delayed_queue_reads_again_without_replaying_build():
    state = GameState.__new__(GameState)
    state.conn = AsyncMock()
    state.conn.execute_write.return_value = ['OK:PRODUCING|UNIT_HORSEMAN|requested=true']
    state.conn.execute_read.side_effect = [['NOT_SET|current=nil'],['CONFIRMED|7 turns']]
    result = asyncio.run(state.set_city_production(3,'UNIT','UNIT_HORSEMAN'))
    assert 'queue_confirmed=true' in result and '7 turns' in result
    assert state.conn.execute_write.await_count == 1 and state.conn.execute_read.await_count == 2


def test_unknown_request_is_not_resent_or_claimed_sent():
    state = GameState.__new__(GameState)
    state.conn = AsyncMock()
    state.conn.execute_write.side_effect = TimeoutError()
    result = asyncio.run(state.set_city_production(3,'UNIT','UNIT_HORSEMAN'))
    assert result.startswith('UNKNOWN|UNIT_HORSEMAN|requested=unknown|queue_confirmed=unknown')
    assert state.conn.execute_write.await_count == 1


def test_readback_matches_complete_city_identity(vm):
    vm.execute("queue.CurrentlyBuilding=val('UNIT_HORSEMAN')")
    assert run(vm, cities.build_verify_production(3, 'UNIT_HORSEMAN')) == ['CONFIRMED|3 turns']
    assert run(vm, cities.build_verify_production(65539, 'UNIT_HORSEMAN')) == ['NOT_FOUND']
    assert run(vm, cities.build_produce_item(65539, 'UNIT', 'UNIT_HORSEMAN')) == ['ERR:CITY_NOT_FOUND']
    assert vm.globals().requests == 0
