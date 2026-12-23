"""Execute the legacy unit/city builders in an offline Lua 5.3 player view."""

import pytest

from civ_mcp.lua import cities, units


@pytest.fixture
def vm():
    lua = pytest.importorskip("lupa.lua53").LuaRuntime(unpack_returned_tuples=True)
    # Count even reads inside pcall: an empty result alone doesn't prove no leak.
    lua.execute("""
    function val(v) return function() return v end end
    function forbidden() leaks=leaks+1; error('hidden read') end
    function collection(list) return {Members=function() return ipairs(list) end} end
    function rows(t) return setmetatable(t, {__call=function() return function() end end}) end
    leaks, requests, paths, reach = 0, 0, 0, 0
    visible = {[0]=true, [1]=true}
    function shown(x,y) return y==0 and visible[x]==true end
    Game={GetLocalPlayer=val(0)}; Locale={Lookup=function(s) return s end}
    local hidden=setmetatable({}, {__index=forbidden})
    view={IsVisible=function(_,x,y) return shown(x,y) end, IsRevealed=val(true),
          IsUnitVisible=function(_,u) return u~=hidden and not vanished end}
    PlayersVisibility={[0]=view}
    local zero, no, yes = val(0), val(false), val(true)
    local soldier={GetMaxDamage=val(100),GetDamage=zero,GetExperience=val({}),
                   GetType=zero,IsDelayedDeath=no,GetY=zero,GetFortifyTurns=zero}
    own=setmetatable({GetX=zero,GetID=val(7),GetOwner=zero,GetName=val('Scout'),
        GetMovesRemaining=val(2),GetMaxMoves=val(2),HasMovedIntoZOC=no,
        GetBuildCharges=zero,GetGreatPerson=val(nil)}, {__index=soldier})
    enemy=setmetatable({GetX=val(1),GetOwner=val(1),GetID=val(9),GetDamage=function()
        if vanished then forbidden() end; return 20 end}, {__index=soldier})
    stacks={[0]={own},[1]={hidden,enemy},[2]={hidden}}
    local center={GetType=zero,GetDefenseStrength=val(10),GetMaxDamage=val(100),
        GetDamage=zero,IsPillaged=no}
    local districts=collection({center}); districts.GetDistrict=val(center)
    city={GetID=val(3),GetName=val('Home'),GetX=zero,GetY=zero,GetDistricts=val(districts),
        GetBuildQueue=val({GetSize=zero}),GetGrowth=val({GetAmenitiesNeeded=zero,
        GetAmenities=zero,GetHousing=zero,GetTurnsUntilGrowth=zero,GetFoodSurplus=zero,
        GetFood=zero,GetGrowthThreshold=zero}),GetBuildings=val({}),GetCulturalIdentity=val(nil),
        GetPopulation=val(1),GetYield=zero}
    local roster=collection({own}); roster.FindID=val(own)
    dip={HasMet=yes,IsAtWarWith=yes}; resources={IsResourceVisible=yes}
    Players={[0]={GetUnits=val(roster),GetCities=val(collection({city})),GetDiplomacy=val(dip),
        GetResources=val(resources),GetTechs=val({HasTech=yes}),GetCulture=val({HasCivic=yes})},
        [1]={IsMajor=yes,GetCities=forbidden,GetUnits=forbidden}}
    PlayerConfigurations={[1]={GetCivilizationShortDescription=val('Rival')}}
    GameInfo={Units=rows({[0]={UnitType='UNIT_SCOUT',Combat=10,FormationClass='FORMATION_CLASS_LAND_COMBAT'}}),
        Districts=rows({DISTRICT_CITY_CENTER={Index=0}}),Buildings=rows({}),Projects=rows({}),
        Terrains={[0]={TerrainType='TERRAIN_GRASS'}},Resources={[1]={ResourceType='RESOURCE_IRON',
        ResourceClassType='RESOURCECLASS_STRATEGIC',Hash=8,PrereqTech='IRON',PrereqCivic='LAW'}},
        Technologies={IRON={Index=1}},Civics={LAW={Index=2}},Improvements={}}
    function plot(x,y)
        if y~=0 or x<0 or x>2 then return nil end
        local function live(v) return function() if not shown(x,y) then forbidden() end; return v end end
        return {GetIndex=val(x),GetX=val(x),GetY=val(y),GetTerrainType=zero,IsHills=no,
          IsMountain=live(false),IsWater=live(false),IsImpassable=live(false),IsCity=live(false),
          GetFeatureType=live(-1),GetImprovementType=live(-1),GetOwner=live(0),
          IsRiverCrossingToPlot=no,GetDistrictType=live(-1),GetResourceType=live(1)}
    end
    Map={GetGridSize=function() return 3,1 end,GetPlot=plot,GetPlotByIndex=function(i) return plot(i,0) end,
        GetPlotDistance=function(x,y,a,b) return math.abs(x-a)+math.abs(y-b) end,
        GetAdjacentPlot=function(x,y,d) if d<2 then return plot(d*2,0) end end,
        GetUnitsAt=function(x,y)
            if not shown(x,y) then forbidden() end
            return {Units=function() local i=0; return function() i=i+1;return stacks[x][i] end end}
        end}
    Cities={GetCityInPlot=function(x,y) if not shown(x,y) then forbidden() end; return city end}
    UnitOperationTypes={MOVE_TO=1,RANGE_ATTACK=2,AIR_ATTACK=3,PARAM_X='x',PARAM_Y='y',PARAM_MODIFIERS='flags'}
    UnitOperationMoveModifiers={ATTACK=42}; DefenseTypes={DISTRICT_OUTER=1,DISTRICT_GARRISON=2}
    function dispatch(_,op,p) requests=requests+1; flags=p.flags; vanished=hideOnDispatch end
    path={1}; UnitManager={GetUnit=val(own),CanStartOperation=function(_,op) return op==1 end,
        RequestOperation=dispatch,GetMoveToPath=function() paths=paths+1;return path end,
        GetReachableMovement=function() reach=reach+1;return {1} end}
    CityCommandTypes=UnitOperationTypes
    CityManager={GetCity=val(city),GetCommandTargets=val({{1}}),CanStartCommand=yes,RequestCommand=dispatch}
    """)
    return lua


def run(vm, code):
    lines = []
    vm.globals().print = lines.append
    vm.execute(code)
    assert vm.globals().leaks == 0
    assert lines.pop() == "---END---"
    return lines


@pytest.mark.parametrize("setup", [
    "visible[1]=false", "PlayersVisibility=nil", "view.IsVisible=val(0)",
    "view.IsVisible=function() error('unsupported') end", "view.IsVisible=nil",
])
def test_fog_blocks_reads_not_exploration(vm, setup):
    vm.execute(setup)
    for query in (units.build_attack_unit(7, 1, 0), units.build_attack_followup_query(1, 0),
                  units.build_combat_estimate_query(7, 1, 0), cities.build_city_attack(3, 1, 0)):
        assert run(vm, query) == ["ERR:TARGET_NOT_VISIBLE"]
    assert run(vm, units.build_unit_position_query(7, 1, 0)) == [
        "POS|0|0", "DIAG|UNKNOWN|target not currently visible"]
    assert run(vm, units.build_move_unit(7, 1, 0)) == ["OK:MOVING_TO|1,0|from:0,0"]
    assert vm.globals().requests == 1 and vm.globals().flags is None


@pytest.mark.parametrize("setup", [
    "stacks[1][2]=nil", "view.IsUnitVisible=nil", "view.IsUnitVisible=val(0)",
    "view.IsUnitVisible=function() error('unsupported') end",
])
def test_concealed_units_cannot_affect_attacks_or_move_flags(vm, setup):
    vm.execute(setup)
    for query in (units.build_attack_unit(7, 1, 0), units.build_combat_estimate_query(7, 1, 0),
                  cities.build_city_attack(3, 1, 0)):
        assert run(vm, query)[0].startswith("ERR:NO_ENEMY|")
    assert not any(s.startswith("UNIT|") for s in run(vm, units.build_attack_followup_query(1, 0)))
    assert run(vm, units.build_move_unit(7, 1, 0))[0].startswith("OK:MOVING_TO|")
    assert not vm.globals().flags and vm.globals().requests == 1
    assert run(vm, units.build_threat_scan_query()) == ["NO_THREATS"]
    assert not units.parse_units_response(run(vm, units.build_units_query()))[0].targets
    assert not cities.parse_cities_response(run(vm, cities.build_cities_query()))[0][0].attack_targets


def test_visible_stacks_and_post_dispatch_visibility(vm):
    assert units.parse_units_response(run(vm, units.build_units_query()))[0].targets == ["UNIT_SCOUT@1,0(80hp)"]
    city = cities.parse_cities_response(run(vm, cities.build_cities_query()))[0][0]
    assert city.attack_targets == ["UNIT_SCOUT@1,0(80hp)"] and city.garrison_unit == "UNIT_SCOUT"
    assert units.parse_threat_scan_response(run(vm, units.build_threat_scan_query()))[0].unit_id == 9
    assert run(vm, units.build_attack_followup_query(1, 0)) == [
        "UNIT|UNIT_SCOUT|80/100|owner:1", "CITY_DEF|wall:100/100|garrison:100/100"]
    assert run(vm, units.build_move_unit(7, 1, 0))[0].startswith("OK:CAPTURE_MOVE|")
    assert vm.globals().flags == 42
    assert run(vm, cities.build_city_attack(3, 1, 0))[0].endswith("pre_hp:80/100")
    vm.execute("hideOnDispatch=true")
    assert "enemy HP:80 -> UNKNOWN" in run(vm, units.build_attack_unit(7, 1, 0))[0]
    assert vm.globals().requests == 3


def test_support_counts_only_visible_neighbors(vm):
    query = units.build_combat_estimate_query(7, 1, 0)
    before = run(vm, query)
    vm.execute("visible[2]=true")  # hidden unit on a visible plot
    assert run(vm, query) == before
    vm.execute("stacks[2][2]=enemy")
    assert "support +2" in run(vm, query)[0]


def test_purchase_checks_only_the_players_visible_stack(vm):
    vm.execute("""
    GameInfo.Units.UNIT_SCOUT=GameInfo.Units[0]; GameInfo.Yields={YIELD_GOLD={Index=1}}
    CityCommandTypes.PARAM_UNIT_TYPE='unit'; CityCommandTypes.PARAM_YIELD_TYPE='yield'
    CityCommandTypes.PARAM_MILITARY_FORMATION_TYPE='formation'; MilitaryFormationTypes={}
    stacks[0]={stacks[1][1],own}
    """)
    assert run(vm, cities.build_purchase_item(3, "UNIT", "UNIT_SCOUT"))[0].startswith("ERR:STACKING_CONFLICT|")


def test_no_path_geometry_or_counts_through_fog(vm):
    query = units.build_pathing_estimate_query(7, 1, 0)
    vm.execute("visible[1]=false")
    masked = run(vm, query)
    assert masked == ["PATH|-1|0|0", "WAYPOINTS|"] and vm.globals().paths == 0
    vm.execute("visible[1]=true; path={0,2,1}")
    assert run(vm, query) == masked and vm.globals().reach == 0
    assert units.parse_pathing_estimate(masked).waypoints == []
    vm.execute("visible[2]=true")
    assert run(vm, query) == ["PATH|2|3|1", "WAYPOINTS|(0,0);(2,0);(1,0)"]


def test_unmet_identity_not_read_and_no_live_fogged_tile(vm):
    vm.execute("dip.HasMet=val(false); PlayerConfigurations=setmetatable({}, {__index=forbidden})")
    tiles = units.parse_post_move_visibility(run(vm, units.build_post_move_visibility_query(1, 0, 1)))
    assert [(x, y) for x, y, _ in tiles] == [(0, 0), (1, 0)]
    assert tiles[1][2]["units"] == ["UNKNOWN SCOUT"]
    assert run(vm, units.build_threat_scan_query()) == ["NO_THREATS"]


def test_stack_accessor_failure_still_permits_ordinary_move(vm):
    vm.execute("Map.GetUnitsAt=function() error('unavailable') end")
    assert run(vm, units.build_move_unit(7, 1, 0))[0].startswith("OK:MOVING_TO|")
    assert vm.globals().requests == 1 and vm.globals().flags is None


@pytest.mark.parametrize("setup", [
    "resources.IsResourceVisible=val(false)", "resources.IsResourceVisible=nil",
    "resources.IsResourceVisible=val(0)", "Players[0].GetCulture=val({HasCivic=val(0)})",
    "Players[0].GetTechs=nil", "Players[0].GetCulture=nil",
    "Players[0].GetTechs=val({HasTech=val(false)})", "Players[0].GetCulture=val({HasCivic=val(false)})",
])
def test_resources_never_bypass_player_unlocks(vm, setup):
    for query in (cities.build_cities_query(), units.build_builder_tasks_query(),
                  units.build_post_move_visibility_query(1, 0, 1)):
        assert "IRON" in "\n".join(run(vm, query))
    vm.execute(setup)
    for query in (cities.build_cities_query(), units.build_builder_tasks_query(),
                  units.build_post_move_visibility_query(1, 0, 1)):
        assert "IRON" not in "\n".join(run(vm, query))
