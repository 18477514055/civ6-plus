from lupa.lua53 import LuaRuntime
from civ_mcp.plus.plus_observe import _BASE, _CITY_QUERY, _POLICY_AUDIT, _parse

SETUP='''
Game={GetLocalPlayer=function()return 0 end,GetCurrentGameTurn=function()return 287 end}
Locale={Lookup=function(x)return x end}
local function list(...)local a={...};return {Members=function()return ipairs(a)end}end
local function self(o)return o end
local function id()return 9 end
local function empty()return function()end end
GameInfo={Buildings=empty,Projects={[777]={ProjectType='PROJECT_MOON',Index=37}},
 Yields={[1]={YieldType='YIELD_PRODUCTION'}},Policies={[4]={PolicyType='POLICY_TEST'}}}
local c={GetID=id,GetName=function()return 'A' end,GetX=id,GetY=id,GetPopulation=id,
 GetGrowth=self,GetBuildings=self,GetBuildQueue=self,GetReligion=self,GetTrade=self,
 GetDistricts=function()return list()end,GetSize=function()return 1 end,
 GetMajorityReligion=function()return -1 end,GetReligionsInCity=function()return {{Religion=0},{Religion=2,Followers=0,Pressure=12}}end,
 GetTotalPressureOnCity=function(_,r)assert(r==2);return 0.5 end,GetPressureFromCity=id,
 GetCurrentProductionTypeHash=function()return 777 end,GetProjectProgress=function(_,i)assert(i==37);return 22 end,
 GetProjectCost=function(_,i)assert(i==37);return 120 end,GetTurnsLeft=function(_,k)assert(k=='PROJECT_MOON');return 5 end,
 GetOutgoingRoutes=function()return {{OriginCityPlayer=0,TraderUnitID=42,DestinationCityPlayer=1,DestinationCityID=1234,OriginYields={{YieldIndex=1,Amount=8}}}}end}
Players={[0]={GetCities=function()return list(c)end,GetUnits=function()return list({GetID=id,GetMaxMoves=id})end,
 GetCulture=self,GetNumPolicySlots=function()return 1 end,GetSlotPolicy=function()return 4 end}}
'''

def test_religion_and_production_compare():
    vm=LuaRuntime();lines=[];vm.globals().print=lines.append
    vm.execute(SETUP+_BASE+_CITY_QUERY.replace('CITY_ID','9')+_POLICY_AUDIT)
    got=_parse(lines)
    assert got['production_detail']=={'item':'PROJECT_MOON','progress':22,'cost':120,'remaining':98}
    assert got['turns_left']==5 and got['religion']['has_majority'] is False
    assert got['religion']['by_id']=={'2':{'name':None,'followers':0,'lifetime_pressure':12,'pressure_per_turn':0.5}}
    assert got['overview']['policies']=={'0':'POLICY_TEST'} and got['overview']['movement_caps']=={'9':9}
    assert got['overview']['routes']=={'42':{'origin_id':9,'YIELD_PRODUCTION':8}}

def test_invalid_trade_mode_not_a_send():
    import asyncio
    from civ_mcp.server import propose_trade
    assert 'No proposal sent' in asyncio.run(propose_trade(None,1,offer_gold=1,mode='TEST'))
