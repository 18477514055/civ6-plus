"""Run ordinary player queries in Lua with unreadable fog and unmet players."""

import pytest
from lupa.lua53 import LuaRuntime

from civ_mcp.lua import map as maps
from civ_mcp.lua import overview


@pytest.fixture
def run():
    lua = LuaRuntime()
    lua.execute('''
    function zero() return 0 end
    function no() return false end
    function yes() return true end
    function self(o) return o end
    function neg() return -1 end
    function empty() return ipairs({}) end
    Game={GetLocalPlayer=zero,GetCurrentGameTurn=zero}
    Locale={Lookup=function(x) return x end}
    local p={GetTechs=self,GetCulture=self,GetResources=self,GetDiplomacy=self,
        HasMet=function(_,i) return i==1 end,IsResourceVisible=function(_,h) return h~=3 end,
        HasTech=no,HasCivic=no,GetUnits=self,Members=empty}
    Players={[0]=p,[1]={IsMajor=yes},[2]=setmetatable({},{__index=function()error('unmet')end})}
    PlayersVisibility={[0]={IsVisible=function(_,i) return i==0 or i==4 end,
        IsRevealed=function(_,i) return i~=2 end,IsUnitVisible=no}}
    GameInfo={Technologies={T={Index=0}},Civics={C={Index=0}},
        Terrains={[0]={TerrainType='TERRAIN_GRASS'}},Resources={}}
    for i=0,3 do GameInfo.Resources[i]={Hash=i,ResourceType='RESOURCE_TEST',
        ResourceClassType='RESOURCECLASS_LUXURY',PrereqTech=i==1 and 'T' or nil,
        PrereqCivic=i==2 and 'C' or nil} end
    resource=0
    local candidate={GetIndex=zero,GetX=zero,GetY=zero,IsCity=no,GetOwner=neg,IsWater=no,IsMountain=no,
        GetResourceType=function()return resource end,GetYield=function()return 2 end,
        IsFreshWater=yes,IsCoastalLand=no,IsHills=no,IsRiver=no,GetTerrainType=zero,
        GetFeatureType=neg,GetDistrictType=neg,GetImprovementType=neg,GetRouteType=neg}
    local city={GetIndex=function()return 4 end,GetX=function()return 4 end,GetY=zero,
        IsCity=yes,GetOwner=function()return 1 end,IsCapital=no,GetPopulation=function()return 5 end}
    local plots={[0]=candidate,[4]=city}
    for i=1,3 do plots[i]=setmetatable({GetIndex=function()return i end},
        {__index=function()error('fogged plot '..i)end}) end
    Map={GetPlotCount=function()return 5 end,GetGridSize=function()return 5,1 end,
        GetPlotByIndex=function(i)return plots[i] end,GetPlot=function(x,y)if y==0 then return plots[x] end end,
        GetPlotDistance=function(x,y,a,b)return math.abs(a-x) end}
    Cities={GetCityInPlot=function(x,y)assert(x==4);return city end}
    UnitManager={GetUnit=function()return candidate end}
    MapLayers={ANY=0}; Units={GetUnitsInPlotLayerID=function()return {{}} end}
    ''')

    def execute(code, setup=''):
        lines = []
        lua.globals().print = lines.append
        lua.execute(setup)
        lua.execute(code)
        assert lines.pop() == '---END---'
        return lines

    return execute


@pytest.mark.parametrize('query', [maps.build_global_settle_scan(), maps.build_settle_advisor_query(1)])
@pytest.mark.parametrize('res', [0, 1, 2, 3])
def test_score_only_uses_visible_cities_land_and_unlocked_resources(run, query, res):
    site, = maps.parse_settle_advisor_response(run(query, f'resource={res}'))
    assert (site.x, site.y, site.total_food, site.total_prod) == (0, 0, 2, 2)
    assert site.loyalty_pressure == -13.3
    assert site.resources == (['L:TEST'] if res == 0 else [])
    assert run(query, 'Map.GetPlotDistance=function(x,y,a,b)return a==4 and 3 or math.abs(a-x) end') == ['NONE']
    # Losing sight of the city removes its pressure, even if it remains revealed.
    site, = maps.parse_settle_advisor_response(run(query, 'PlayersVisibility[0].IsVisible=function(_,i)return i==0 end'))
    assert site.loyalty_pressure == 20


def test_area_skips_invisible_units_and_locked_resources(run):
    tile, = maps.parse_map_response(run(maps.build_map_area_query(0, 0, 0), 'resource=2'))
    assert not tile.units and tile.resource is None
    assert tile.yields == (2,) * 6


def test_found_city_does_not_name_a_hidden_obstruction(run):
    assert run(maps.build_found_city(1), 'UnitOperationTypes={FOUND_CITY=1}; UnitManager.CanStartOperation=no') == [
        'ERR:CANNOT_FOUND|Cannot found a city here this turn'
    ]
    assert not maps.parse_verify_city_at(run(maps.build_verify_city_at(1, 0)))


def test_overview_never_checks_unrevealed_land_or_unmet_players(run):
    lines = run(overview.build_overview_query(), '''
    Players[1]=nil
    local p=Players[0];p.IsMajor=yes;p.IsAlive=yes;p.HasMet=no
    p.GetTreasury=self;p.GetReligion=self;p.GetCities=self;p.GetResearchingTech=neg
    p.GetProgressingCivic=neg;p.GetCurrentGovernment=neg;p.GetGoldBalance=zero
    p.GetGoldYield=zero;p.GetTotalMaintenance=zero;p.GetScienceYield=zero
    p.GetCultureYield=zero;p.GetFaithBalance=zero;p.GetReligionTypeCreated=neg
    PlayerConfigurations={[0]={GetCivilizationShortDescription=function()return 'A' end,
        GetLeaderName=function()return 'B' end}}
    Game.GetEras=function()return {GetCurrentEra=zero,GetPlayerCurrentScore=zero,
        GetPlayerDarkAgeThreshold=zero,GetPlayerGoldenAgeThreshold=zero}end
    GameInfo.Eras={}; GameInfo.Victories={}; GameConfiguration={GetValue=zero}
    PlayersVisibility[0].IsRevealed=function(_,i)return i==0 end
    ''')
    result = overview.parse_overview_response(lines)
    assert (result.explored_land, result.total_land) == (1, 0)
    assert not result.rankings and not result.founded_religions


@pytest.mark.parametrize('query', [maps.build_strategic_map_query(), maps.build_stockpile_query(),
    maps.build_empire_resources_query(), maps.build_purchasable_tiles_query(1),
    maps.build_wonder_advisor_query(1, 'BUILDING_TEST')])
def test_all_resource_queries_use_tech_civic_and_player_gates(query):
    LuaRuntime().compile(query)
    assert 'IsResourceVisible' in query and 'HasCivic' in query and 'HasTech' in query


@pytest.mark.parametrize('query,tag', [
    (maps.build_purchasable_tiles_query(1), 'PTILE|'),
    (maps.build_wonder_advisor_query(1, 'BUILDING_TEST'), 'WPLOT|'),
])
def test_placement_does_not_read_hidden_targets_or_rank_locked_resources(run, query, tag):
    setup = '''
    local city = {GetBuildQueue=self, CanProduce=yes, GetGold=self, GetPlotPurchaseCost=function()return 10 end}
    local function targets()return {{1,0}}end
    CityManager={GetCity=function()return city end, GetOperationTargets=targets, GetCommandTargets=targets}
    CityOperationTypes={BUILD=1,PARAM_BUILDING_TYPE=2};CityCommandTypes={PURCHASE=1,PARAM_PLOT_PURCHASE=2}
    GameInfo.Buildings={BUILDING_TEST={Hash=1,IsWonder=true}}
    GameInfo.Terrains[0].Name='grass';GameInfo.Resources[0].Name='TEST'
    resource=2
    '''
    locked, = run(query, setup)
    assert locked.startswith(tag + '0,0|') and 'TEST' not in locked
    unlocked, = run(query, 'resource=0')
    assert 'TEST' in unlocked
