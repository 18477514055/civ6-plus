"""Offline contract + real-Lua (lupa.lua53) simulation tests for plus_world.

No game, HTTP, Tuner or persistent user data is touched. Every query string of
plus_world is executed against a small hand-built Civ 6 API fixture; counters in the
fixture prove that fogged tiles / disabled modes never reach the hazard getters.
"""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
from civ_mcp.plus import luacheck_min, plus_world
from civ_mcp.plus.plus_observe import _BASE
from lupa.lua53 import LuaRuntime

QUERIES = [plus_world._DISASTERS, plus_world._TILE_RISK, plus_world._CITY_RECOVERY,
           plus_world._APOC_ZOMBIES, plus_world._DRAMATIC, plus_world._RESEARCH]
GAME = {"phase": "PLAYER_TURN", "player": 0, "turn": 42, "leader": "LEADER_TRAJAN",
        "boot": "fixture-boot", "ruleset": "RULESET_EXPANSION_2", "run": None,
        "gameSeed": 1, "mapSeed": 2}

FIXTURE = r'''
state = {
  turn=42, w=6, h=6, me=0,
  visible={}, revealed={}, owner={}, terrain={}, feature={}, improvement={},
  pillaged_imp={}, river={}, fresh={}, hazard={}, current_at={}, events={},
  caps={}, calls={atplot=0, climate=0}, trigger_plots={14,28,20},
  era_enabled=true, tech={}, civic={}, era={}, culture={}, climate={},
  cityDefs={}, meUnitDefs={}, zombieDefs={},
}
function state.haz(idx) return state.hazard[idx] or {} end

state.visible[14]=true; state.revealed[14]=true
state.revealed[28]=true
state.revealed[7]=true; state.revealed[8]=true; state.revealed[9]=true

state.owner[7]=0; state.owner[8]=0; state.owner[9]=0; state.owner[14]=0
state.feature[14]=0
state.improvement[14]=1; state.improvement[8]=0; state.improvement[9]=1
state.pillaged_imp[14]=true; state.pillaged_imp[8]=true

state.hazard[14]={volcano=true,active=true,erupting=false,name='Mount Fuji',
  storm=1,drought=-1,drought_turns=0,lowland=1,flooded=true,submerged=false}
state.hazard[28]={volcano=false,active=false,erupting=false,storm=1,drought=1,drought_turns=4,lowland=2}

state.events[38]={RandomEvent=1,CurrentLocation=28,StartLocation=28,FertilityAdded=1,TilesDamaged=1,UnitsLost=0,PopLost=0,Name='LOC_LABEL_38'}
state.events[39]={RandomEvent=1,CurrentLocation=35,StartLocation=35,FertilityAdded=-3,TilesDamaged=2,UnitsLost=1,PopLost=1,Name='LOC_LABEL_39'}
state.events[40]={RandomEvent=1,CurrentLocation=14,StartLocation=14,FertilityAdded=-2,TilesDamaged=3,UnitsLost=0,PopLost=0,Name='LOC_LABEL_40'}
state.events[41]={RandomEvent=2,CurrentLocation=0,StartLocation=0,FertilityAdded=-1,TilesDamaged=0,UnitsLost=0,PopLost=0,Name='LOC_LABEL_41'}
state.events[42]={RandomEvent=1,CurrentLocation=14,StartLocation=14,FertilityAdded=-1,TilesDamaged=1,UnitsLost=0,PopLost=1,Name='LOC_LABEL_42'}
state.current_at[14]=state.events[42]

state.tech={current=0,revealed={[0]=true,[1]=true,[2]=false,[3]=true},has={[3]=true},
  can={[0]=true,[1]=true,[2]=true},turns={[0]=3,[1]=5},cost={[0]=25,[1]=40},
  progress={[0]=5,[1]=0},boosted={[0]=false,[1]=true}}
state.civic={current=0,revealed={[0]=true,[1]=true,[2]=false,[3]=true},has={[3]=true},
  can={[0]=true,[1]=true,[2]=true},turns={[0]=2,[1]=4},cost={[0]=20,[1]=30},
  progress={[0]=4,[1]=0},boosted={[0]=false,[1]=true}}
state.era={current=3,final=8,start=30,min_end=50,max_end=70,golden=false,dark=false,
  score=18,gold_thr=50,dark_thr=25,breakdown={{['Historic Moment']=4},{['Tech completed']=2}}}
state.culture={gov=3,open=1,change_made=false,civic_completed=false,
  slots={{slot=0,policy=5},{slot=2,policy=6},{slot=1,policy=-1}}}
state.climate={level=6,last_sl=6,realism=1,temp_bonus=2,temp_change=1.5,total_co2=100,my_co2=30,
  storm=10,flood=20,eruption=5,drought=15,fire=8,storm_inc=2,flood_inc=3,drought_inc=1,fire_inc=4,
  next_ice=12,next_sl_turn=7,flooded=5,submerged=2,deforestation=1}

state.cityDefs={
  {id=65536,name='LOC_CITY_ROME',x=1,y=1,pop=4,capital=true,plots={7,14,8},
   power={required=4,free=2,temp=0,fully=false,by_project=false,advice='LOC_POWER_ADVICE',
     free_sources={{['Coal Plant']=2}},temporary_sources={},required_sources={{['City Load']=4}},
     generated_sources={{['Coal Plant']=2}}},
   districts={{type=1,x=1,y=1,pillaged=false},{type=2,x=2,y=1,pillaged=true}},
   buildings={[102]=true,[103]=true},pillaged_buildings={[102]=true,[103]=true},
   queue={size=1,hash=103,current_turns=4,type_turns={DISTRICT_INDUSTRIAL_ZONE=5,PROJECT_CONVERT_ZOMBIES_RELIGIOUS=2,PROJECT_CONVERT_ZOMBIES_SCIENCE=9},
     hash_turns={[103]=4,[102]=2},index_turns={[2]=5},
     district_cost={[2]=120},district_progress={[2]=10},
     building_cost={[103]=80,[102]=60},building_progress={[103]=20,[102]=0},
     project_progress={[201]=3,[202]=0},
     can={[12]=true,[103]=true,[102]=false,[201]=true,[202]=false}},
   culture={loyalty=45,per_turn=-3.5,outcome=2,turns=13}},
  {id=65537,name='LOC_CITY_OSTIA',x=3,y=1,pop=2,capital=false,plots={9},
   power={required=0,free=0,temp=0,fully=true,by_project=false,advice='LOC_POWER_ADVICE',
     free_sources={},temporary_sources={},required_sources={},generated_sources={}},
   districts={},buildings={},pillaged_buildings={},
   queue={size=0,hash=0,can={}},culture={loyalty=12,per_turn=-7.5,outcome=2,turns=2}},
}
state.meUnitDefs={{id=11,type=0,x=2,y=2},{id=12,type=5,x=2,y=2}}
state.zombieDefs={{id=9001,type=60,x=2,y=2,damage=10},{id=9002,type=60,x=5,y=5,damage=20}}

local function container(items)
  return { Members=function() return ipairs(items) end }
end

PlayersVisibility={}
PlayersVisibility[0]={
  IsUnitVisible=function(self,u) return not state.hide_units end,
  IsVisible=function(self,x,y)
    local i = (y==nil) and x or (y*state.w+x)
    return state.visible[i]==true
  end,
  IsRevealed=function(self,x,y)
    local i = (y==nil) and x or (y*state.w+x)
    return state.revealed[i]==true
  end,
}

local plots={}
for idx=0,(state.w*state.h-1) do
  local px=idx%state.w
  local py=math.floor(idx/state.w)
  plots[idx]={
    GetIndex=function() return idx end,
    GetX=function() return px end,
    GetY=function() return py end,
    GetOwner=function() return state.owner[idx] or -1 end,
    GetTerrainType=function() return state.terrain[idx] or 1 end,
    GetFeatureType=function() return state.feature[idx] or -1 end,
    GetImprovementType=function() return state.improvement[idx] or -1 end,
    IsImprovementPillaged=function() return state.pillaged_imp[idx]==true end,
    IsRiver=function() return state.river[idx]==true end,
    IsFreshWater=function() return state.fresh[idx]==true end,
  }
end
Map={
  GetGridSize=function() return state.w,state.h end,
  GetPlot=function(x,y) return plots[y*state.w+x] end,
  GetPlotByIndex=function(i) return plots[i] end,
  GetCityPlots=function() return { GetPurchasedPlots=function(self,c) return c._def.plots or {} end } end,
}

MapFeatureManager={
  IsVolcano=function(p) state.calls.atplot=state.calls.atplot+1; return state.haz(p:GetIndex()).volcano==true end,
  IsActiveVolcano=function(p) state.calls.atplot=state.calls.atplot+1; return state.haz(p:GetIndex()).active==true end,
  IsVolcanoErupting=function(p) state.calls.atplot=state.calls.atplot+1; return state.haz(p:GetIndex()).erupting==true end,
  GetVolcanoName=function(p) state.calls.atplot=state.calls.atplot+1; return state.haz(p:GetIndex()).name or '' end,
}
TerrainManager={
  GetCoastalLowlandType=function(p) state.calls.atplot=state.calls.atplot+1; return state.haz(p:GetIndex()).lowland or -1 end,
  IsFlooded=function(p) state.calls.atplot=state.calls.atplot+1; return state.haz(p:GetIndex()).flooded==true end,
  IsSubmerged=function(p) state.calls.atplot=state.calls.atplot+1; return state.haz(p:GetIndex()).submerged==true end,
}

local C=state.climate
GameClimate={
  GetClimateChangeLevel=function() state.calls.climate=state.calls.climate+1; return C.level end,
  GetClimateChangeForLastSeaLevelEvent=function() return C.last_sl end,
  GetClimateChangeFromRealism=function() return C.realism end,
  GetClimateChangeFromTemperature=function() return C.temp_bonus end,
  GetTemperatureChange=function() return C.temp_change end,
  GetTotalCO2Footprint=function() return C.total_co2 end,
  GetPlayerCO2Footprint=function(pid,b) return C.my_co2 end,
  GetStormPercentChance=function() return C.storm end,
  GetFloodPercentChance=function() return C.flood end,
  GetEruptionPercentChance=function() return C.eruption end,
  GetDroughtPercentChance=function() return C.drought end,
  GetFirePercentChance=function() return C.fire end,
  GetStormClimateIncreasedChance=function() return C.storm_inc end,
  GetFloodClimateIncreasedChance=function() return C.flood_inc end,
  GetDroughtClimateIncreasedChance=function() return C.drought_inc end,
  GetFireClimateIncreasedChance=function() return C.fire_inc end,
  GetNextIceLossTurns=function() return C.next_ice end,
  GetNextSeaLevelRiseTurns=function() return C.next_sl_turn end,
  GetTilesFlooded=function() return C.flooded end,
  GetTilesSubmerged=function() return C.submerged end,
  GetDeforestationType=function() return C.deforestation end,
  GetActiveStormTypeAtPlot=function(p) state.calls.atplot=state.calls.atplot+1; return state.haz(p:GetIndex()).storm or -1 end,
  GetActiveDroughtTypeAtPlot=function(p) state.calls.atplot=state.calls.atplot+1; return state.haz(p:GetIndex()).drought or -1 end,
  GetDroughtTurnsAtPlot=function(p) state.calls.atplot=state.calls.atplot+1; return state.haz(p:GetIndex()).drought_turns or 0 end,
  GetLocationsForPossibleTriggerableEvents=function(pid)
    if state.trigger_plots==nil then return nil end
    return state.trigger_plots
  end,
}
GameRandomEvents={
  GetEventsForTurn=function(t) return state.events[t] end,
  GetCurrentTurnEventAtPlot=function(idx) return state.current_at[idx] end,
}
GameCapabilities={ HasCapability=function(n) return state.caps[n]==true end }
Locale={ Lookup=function(s) return s end }

local function rows_iter(rows)
  local i=0
  return function()
    i=i+1
    if rows[i]~=nil then return rows[i] end
  end
end
local function table_of(rows)
  local t={}
  for _,r in ipairs(rows) do if r.Index~=nil then t[r.Index]=r end end
  setmetatable(t,{__call=function() return rows_iter(rows) end})
  return t
end

GameInfo={}
GameInfo.RandomEvents=table_of({
  {Index=1,Name='LOC_EVENT_STORM',RandomEventType='RANDOM_EVENT_STORM',Global=false,ClimateChangePoints=0,EffectOperatorType='DAMAGE'},
  {Index=2,Name='LOC_EVENT_SEA_LEVEL',RandomEventType='RANDOM_EVENT_SEA_LEVEL',Global=true,ClimateChangePoints=3,EffectOperatorType='SEA_LEVEL'},
  {Index=3,Name='LOC_EVENT_SEA_LEVEL_2',RandomEventType='RANDOM_EVENT_SEA_LEVEL',Global=true,ClimateChangePoints=6,EffectOperatorType='SEA_LEVEL'},
  {Index=4,Name='LOC_EVENT_COMET',RandomEventType='RANDOM_EVENT_COMET_STRIKE',Global=false,ClimateChangePoints=1,EffectOperatorType='DAMAGE'},
})
GameInfo.Terrains={[1]={TerrainType='TERRAIN_GRASS'}}
GameInfo.Features={[0]={FeatureType='FEATURE_FOREST'}}
GameInfo.Improvements={[0]={ImprovementType='IMPROVEMENT_FARM'},[1]={ImprovementType='IMPROVEMENT_ANCIENT_TOWER_DEFENSE'}}
GameInfo.Districts=table_of({
  {Index=1,DistrictType='DISTRICT_CAMPUS',Hash=11},
  {Index=2,DistrictType='DISTRICT_INDUSTRIAL_ZONE',Hash=12},
})
GameInfo.Buildings=table_of({
  {Index=101,BuildingType='BUILDING_LIBRARY',Hash=101,Name='LOC_B_LIB'},
  {Index=102,BuildingType='BUILDING_FACTORY',Hash=102,Name='LOC_B_FAC'},
  {Index=103,BuildingType='BUILDING_COAL_POWER_PLANT',Hash=103,Name='LOC_B_COAL'},
})
GameInfo.Buildings_XP2=table_of({
  {Index=201,BuildingType='BUILDING_LIBRARY'},
  {Index=202,BuildingType='BUILDING_FACTORY',RequiredPower=2},
  {Index=203,BuildingType='BUILDING_COAL_POWER_PLANT',ResourceTypeConvertedToPower='RESOURCE_COAL'},
})
GameInfo.GovernmentSlots={[0]={GovernmentSlotType='SLOT_MILITARY'},[1]={GovernmentSlotType='SLOT_ECONOMIC'},[2]={GovernmentSlotType='SLOT_WILDCARD'}}
GameInfo.Policies=table_of({
  {Index=5,PolicyType='POLICY_URBAN_PLANNING',Name='LOC_POLICY_UP'},
  {Index=6,PolicyType='POLICY_DARK_ONE',Name='LOC_POLICY_DARK'},
})
GameInfo.Policies_XP1={POLICY_URBAN_PLANNING={},POLICY_DARK_ONE={RequiresDarkAge=1},POLICY_GOLDEN_ONE={RequiresGoldenAge=1}}
GameInfo.Governments=table_of({{Index=3,GovernmentType='GOVERNMENT_REPUBLIC',Name='LOC_GOV_REPUBLIC'}})
GameInfo.Eras=table_of({{Index=3,EraType='ERA_MEDIEVAL',Name='LOC_ERA_MEDIEVAL'}})
GameInfo.Projects=table_of({
  {Index=201,ProjectType='PROJECT_CONVERT_ZOMBIES_RELIGIOUS',Hash=201,Name='LOC_ZR'},
  {Index=202,ProjectType='PROJECT_CONVERT_ZOMBIES_SCIENCE',Hash=202,Name='LOC_ZS'},
})
GameInfo.Units={[0]={UnitType='UNIT_SOOTHSAYER'},[5]={UnitType='UNIT_WARRIOR'},[60]={UnitType='UNIT_MODE_ZOMBIE'}}
GameInfo.Units_XP2={[0]={CanCauseDisasters=true},[5]={CanCauseDisasters=false}}
GameInfo.Technologies=table_of({
  {Index=0,TechnologyType='TECH_POTTERY',Name='LOC_TECH_POTTERY'},
  {Index=1,TechnologyType='TECH_IRRIGATION',Name='LOC_TECH_IRRIGATION'},
  {Index=2,TechnologyType='TECH_FUTURE',Name='LOC_TECH_FUTURE'},
  {Index=3,TechnologyType='TECH_MINING',Name='LOC_TECH_MINING'},
})
GameInfo.Civics=table_of({
  {Index=0,CivicType='CIVIC_CODE_OF_LAWS',Name='LOC_CIVIC_LAWS'},
  {Index=1,CivicType='CIVIC_CRAFT_LEADER',Name='LOC_CIVIC_CRAFT'},
  {Index=2,CivicType='CIVIC_FUTURE',Name='LOC_CIVIC_FUTURE'},
  {Index=3,CivicType='CIVIC_FOREIGN_TRADE',Name='LOC_CIVIC_TRADE'},
})

techMgr={}
function techMgr:GetResearchingTech() return state.tech.current end
function techMgr:IsTechRevealed(id) return state.tech.revealed[id]==true end
function techMgr:HasTech(id) return state.tech.has[id]==true end
function techMgr:CanResearch(id) return state.tech.can[id]==true end
function techMgr:GetTurnsToResearch(id) return state.tech.turns[id] end
function techMgr:GetResearchCost(id) return state.tech.cost[id] end
function techMgr:GetResearchProgress(id) return state.tech.progress[id] end
function techMgr:HasBoostBeenTriggered(id) return state.tech.boosted[id]==true end

cultureMgr={}
function cultureMgr:GetCurrentGovernment() return state.culture.gov end
function cultureMgr:GetNumPolicySlotsOpen() return state.culture.open end
function cultureMgr:PolicyChangeMade() return state.culture.change_made end
function cultureMgr:CivicCompletedThisTurn() return state.culture.civic_completed end
function cultureMgr:GetNumPolicySlots() return #state.culture.slots end
function cultureMgr:GetSlotType(i) return state.culture.slots[i+1].slot end
function cultureMgr:GetSlotPolicy(i) return state.culture.slots[i+1].policy end
function cultureMgr:GetProgressingCivic() return state.civic.current end
function cultureMgr:IsCivicRevealed(id) return state.civic.revealed[id]==true end
function cultureMgr:HasCivic(id) return state.civic.has[id]==true end
function cultureMgr:CanProgress(id) return state.civic.can[id]==true end
function cultureMgr:GetTurnsToProgressCivic(id) return state.civic.turns[id] end
function cultureMgr:GetCultureCost(id) return state.civic.cost[id] end
function cultureMgr:GetCulturalProgress(id) return state.civic.progress[id] end
function cultureMgr:HasBoostBeenTriggered(id) return state.civic.boosted[id]==true end

eraObj={}
function eraObj:GetCurrentEra() return state.era.current end
function eraObj:GetFinalEra() return state.era.final end
function eraObj:GetCurrentEraStartTurn() return state.era.start end
function eraObj:GetCurrentEraMinimumEndTurn() return state.era.min_end end
function eraObj:GetCurrentEraMaximumEndTurn() return state.era.max_end end
function eraObj:HasGoldenAge(pid) return state.era.golden==true end
function eraObj:HasDarkAge(pid) return state.era.dark==true end
function eraObj:GetPlayerCurrentScore(pid) return state.era.score end
function eraObj:GetPlayerGoldenAgeThreshold(pid) return state.era.gold_thr end
function eraObj:GetPlayerDarkAgeThreshold(pid) return state.era.dark_thr end
function eraObj:GetPlayerCurrentEraScoreBreakdown(pid) return state.era.breakdown end

Game={
  GetLocalPlayer=function() return state.me end,
  GetCurrentGameTurn=function() return state.turn end,
  GetEras=function() if state.era_enabled==false then return nil end; return eraObj end,
}

local function makeCity(def)
  local c={_def=def}
  function c:GetID() return def.id end
  function c:GetName() return def.name end
  function c:GetX() return def.x end
  function c:GetY() return def.y end
  function c:GetPopulation() return def.pop end
  function c:IsCapital() return def.capital==true end
  function c:GetPower()
    if def.no_power then return nil end
    local pw={}
    function pw:GetRequiredPower() return def.power.required end
    function pw:GetFreePower() return def.power.free end
    function pw:GetTemporaryPower() return def.power.temp end
    function pw:IsFullyPowered() return def.power.fully end
    function pw:IsFullyPoweredByActiveProject() return def.power.by_project end
    function pw:GetFreePowerSources() return def.power.free_sources end
    function pw:GetTemporaryPowerSources() return def.power.temporary_sources end
    function pw:GetRequiredPowerSources() return def.power.required_sources end
    function pw:GetGeneratedPowerSources() return def.power.generated_sources end
    return pw
  end
  function c:GetPowerAdvice() return def.power.advice end
  local q={}
  function q:GetSize() return def.queue.size end
  function q:GetCurrentProductionTypeHash() return def.queue.hash end
  function q:GetTurnsLeft(key)
    if key==nil then return def.queue.current_turns end
    if type(key)=='string' then return (def.queue.type_turns or {})[key] end
    local byhash=(def.queue.hash_turns or {})[key]
    if byhash~=nil then return byhash end
    return (def.queue.index_turns or {})[key]
  end
  function q:GetDistrictCost(idx) return (def.queue.district_cost or {})[idx] end
  function q:GetDistrictProgress(idx) return (def.queue.district_progress or {})[idx] end
  function q:GetBuildingCost(idx) return (def.queue.building_cost or {})[idx] end
  function q:GetBuildingProgress(idx) return (def.queue.building_progress or {})[idx] end
  function q:GetProjectCost(idx) return (def.queue.project_cost or {})[idx] end
  function q:GetProjectProgress(idx) return (def.queue.project_progress or {})[idx] end
  function q:CanProduce(hash) return (def.queue.can or {})[hash]==true end
  function c:GetBuildQueue() return q end
  local bs={}
  function bs:HasBuilding(idx) return (def.buildings or {})[idx]==true end
  function bs:IsPillaged(idx) return (def.pillaged_buildings or {})[idx]==true end
  function c:GetBuildings() return bs end
  local districts={}
  for _,dd in ipairs(def.districts or {}) do
    districts[#districts+1]={
      GetType=function() return dd.type end,
      GetX=function() return dd.x end, GetY=function() return dd.y end,
      IsPillaged=function() return dd.pillaged==true end,
    }
  end
  function c:GetDistricts() return container(districts) end
  function c:GetCulturalIdentity()
    if def.no_loyalty then return nil end
    local ci={}
    function ci:GetLoyalty() return def.culture.loyalty end
    function ci:GetLoyaltyPerTurn() return def.culture.per_turn end
    function ci:GetConversionOutcome() return def.culture.outcome end
    function ci:GetTurnsToConversion() return def.culture.turns end
    return ci
  end
  return c
end

local meCities={}
for _,d in ipairs(state.cityDefs) do meCities[#meCities+1]=makeCity(d) end
local meUnits={}
for _,ud in ipairs(state.meUnitDefs) do
  local u={}
  function u:GetID() return ud.id end
  function u:GetType() return ud.type end
  function u:GetX() return ud.x end
  function u:GetY() return ud.y end
  meUnits[#meUnits+1]=u
end
local zombieUnits={}
for _,zd in ipairs(state.zombieDefs) do
  local u={}
  function u:GetID() return zd.id end
  function u:GetOwner() return 63 end
  function u:GetType() return zd.type end
  function u:GetX() return zd.x end
  function u:GetY() return zd.y end
  function u:GetDamage() return zd.damage end
  zombieUnits[#zombieUnits+1]=u
end
MapLayers={ANY=1}
Units={GetUnitsInPlotLayerID=function(x,y)
  assert(PlayersVisibility[0]:IsVisible(x,y))
  local rows={}
  for i,z in ipairs(state.zombieDefs) do if z.x==x and z.y==y then rows[#rows+1]=zombieUnits[i] end end
  return rows
end}
Players={
  [0]={IsAlive=function() return true end,
       GetCities=function() return container(meCities) end,
       GetUnits=function() return container(meUnits) end,
       GetCulture=function() return cultureMgr end,
       GetTechs=function() return techMgr end},
  [63]={IsAlive=function() return #zombieUnits>0 end,
        GetUnits=function() error('foreign roster is not a player view') end},
}
'''


class Contract(unittest.TestCase):
    NAMES = ["get_disaster_history", "get_tile_risk", "get_city_recovery",
             "get_apocalypse_zombies_state", "get_dramatic_ages_status", "get_research_choices"]

    def test_tool_schemas(self):
        self.assertEqual([t["name"] for t in plus_world.TOOLS], self.NAMES)
        for t in plus_world.TOOLS:
            self.assertFalse(t["inputSchema"]["additionalProperties"])
            self.assertEqual(t["inputSchema"]["type"], "object")
        by = {t["name"]: t["inputSchema"] for t in plus_world.TOOLS}
        self.assertEqual(by["get_city_recovery"]["required"], ["city_id"])
        self.assertEqual(set(by["get_tile_risk"]["required"]), {"x", "y"})
        self.assertEqual(by["get_tile_risk"]["properties"]["history_turns"]["maximum"], 60)
        self.assertEqual(by["get_disaster_history"]["properties"]["limit"]["maximum"], 100)
        self.assertEqual(by["get_apocalypse_zombies_state"]["properties"], {})

    def test_static_lua_and_no_write_calls(self):
        for i, script in enumerate(QUERIES):
            code = _BASE + script
            with self.subTest(i=i):
                self.assertNotRegex(code, r"---END---|RemoveAt|RequestAction|RequestOperation|\bSet[A-Z]")
                self.assertEqual(luacheck_min.check(Mock(read_text=Mock(return_value=code))), [])

    def test_input_validation_before_any_api_call(self):
        api = Mock()
        bad = [
            ("get_disaster_history", {"since": -1}), ("get_disaster_history", {"since": True}),
            ("get_disaster_history", {"limit": 0}), ("get_disaster_history", {"limit": 101}),
            ("get_disaster_history", {"since": 1, "limit": "5"}), ("get_disaster_history", {"extra": 1}),
            ("get_tile_risk", {}), ("get_tile_risk", {"x": 1}), ("get_tile_risk", {"x": True, "y": 1}),
            ("get_tile_risk", {"x": 1.0, "y": 1}), ("get_tile_risk", {"x": -1, "y": 1}),
            ("get_tile_risk", {"x": 2 ** 31, "y": 1}), ("get_tile_risk", {"x": 1, "y": 1, "history_turns": 61}),
            ("get_tile_risk", {"x": 1, "y": 1, "history_turns": -1}),
            ("get_city_recovery", {}), ("get_city_recovery", {"city_id": "65536"}),
            ("get_city_recovery", {"city_id": -1}), ("get_city_recovery", {"city_id": 1, "x": 2}),
            ("get_dramatic_ages_status", {"x": 1}), ("get_research_choices", {"turn": 1}),
            ("get_apocalypse_zombies_state", {"force": True}), ("not_a_tool", {}), ("get_tile_risk", None),
        ]
        for name, args in bad:
            with self.subTest(name=name, args=args), self.assertRaises(ValueError):
                plus_world.dispatch(name, args, api)
        self.assertFalse(api.lua.called)
        self.assertFalse(api.session.called)


@unittest.skipIf(LuaRuntime is None, "optional lupa.lua53 not installed")
class Dynamic(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.vm = LuaRuntime()
        self.vm.execute(FIXTURE)
        self.api = Mock()
        self.api.data = Path(tmp.name)
        self.game = dict(GAME)
        self.api.session.side_effect = lambda: dict(self.game)
        self.api.lua.side_effect = self.lua

    def lua(self, code, state="InGame"):
        self.assertEqual(state, "InGame")
        lines = []
        self.vm.globals().print = lines.append
        self.vm.execute(code)
        return lines

    def call(self, name, **args):
        result = plus_world.dispatch(name, args, self.api)
        json.dumps(result, allow_nan=False)
        return result

    def lua_get(self, code):
        return self.vm.execute("return " + code)

    # -- disaster history ---------------------------------------------------
    def test_disaster_history_window_fog_and_fertility(self):
        out = self.call("get_disaster_history")
        self.assertEqual(out["source"], "InGame")
        self.assertEqual(out["perspective"], "player")
        self.assertEqual(out["window"]["from"], 2)
        self.assertEqual(out["window"]["to"], 42)
        self.assertEqual(out["since"], 2)
        self.assertIsNone(out["requested_since"])
        self.assertFalse(out["window_clamped"])
        self.assertEqual(out["eligible_total"], 4)
        self.assertEqual(out["returned"], 4)
        self.assertFalse(out["truncated"])
        turns = [e["turn"] for e in out["events"]]
        self.assertEqual(turns, [42, 41, 40, 38])
        # turn 39 event sits on unrevealed tile 35 and must not appear anywhere
        self.assertNotIn(39, turns)
        self.assertNotIn("LOC_LABEL_39", json.dumps(out, ensure_ascii=False))
        by_turn = {e["turn"]: e for e in out["events"]}
        self.assertEqual(by_turn[42]["event_type"], "RANDOM_EVENT_STORM")
        self.assertEqual(by_turn[42]["x"], 2)
        self.assertEqual(by_turn[42]["y"], 2)
        self.assertEqual(by_turn[42]["fertility_added"], -1)
        self.assertEqual(by_turn[42]["pop_lost"], 1)
        self.assertEqual(by_turn[42]["owner"], 0)
        self.assertTrue(by_turn[42]["visible"])
        self.assertTrue(by_turn[41]["global"])
        self.assertTrue(by_turn[40]["visible"])
        self.assertEqual(by_turn[38]["x"], 4)
        self.assertNotIn('owner',by_turn[38])
        self.assertEqual(by_turn[38]["fertility_added"], 1)
        t = out["totals"]
        self.assertEqual(t["fertility_tiles_lost"], 4)
        self.assertEqual(t["fertility_tiles_gained"], 1)
        self.assertEqual(t["tiles_damaged"], 5)
        self.assertEqual(t["pop_lost"], 1)
        self.assertEqual(t["units_lost"], 0)
        cl = out["climate"]
        self.assertTrue(cl["available"])
        self.assertEqual(cl["storm_percent_chance"], 10)
        self.assertEqual(cl["fire_percent_chance"], 8)
        self.assertEqual(cl["climate_change_level"], 6)

    def test_disaster_history_limit_and_since_validation(self):
        out = self.call("get_disaster_history", limit=2)
        self.assertEqual(out["returned"], 2)
        self.assertEqual([e["turn"] for e in out["events"]], [42, 41])
        self.assertEqual(out["eligible_total"], 4)
        self.assertTrue(out["truncated"])
        self.assertEqual(out["totals"]["fertility_tiles_lost"], 4)  # window totals, not page totals
        before = self.api.lua.call_count
        with self.assertRaises(ValueError):
            self.call("get_disaster_history", since=43)
        self.assertEqual(self.api.lua.call_count, before)
        # explicit since: only 40..42 eligible (38 is before since)
        out2 = self.call("get_disaster_history", since=40)
        self.assertEqual([e["turn"] for e in out2["events"]], [42, 41, 40])
        self.assertFalse(out2["window_clamped"])
        # clamp long lookbacks to 200 turns
        self.vm.execute("state.turn=500")
        self.game["turn"] = 500
        out3 = self.call("get_disaster_history", since=0)
        self.assertTrue(out3["window_clamped"])
        self.assertEqual(out3["since"], 300)
        self.assertEqual(out3["requested_since"], 0)
        self.assertEqual(out3["window"]["from"], 300)
        self.assertEqual(out3["eligible_total"], 0)

    # -- tile risk -----------------------------------------------------------
    def test_tile_risk_visible_full_payload(self):
        out = self.call("get_tile_risk", x=2, y=2)
        self.assertEqual(out["status"], "visible")
        self.assertEqual(out["index"], 14)
        self.assertEqual(out["terrain"], "TERRAIN_GRASS")
        self.assertEqual(out["feature"], "FEATURE_FOREST")
        self.assertEqual(out["improvement"], "IMPROVEMENT_ANCIENT_TOWER_DEFENSE")
        self.assertTrue(out["improvement_pillaged"])
        self.assertEqual(out["owner"], 0)
        self.assertEqual(out["volcano"], {"is_volcano": True, "active": True, "erupting": False,
                                          "name": "Mount Fuji"})
        self.assertEqual(out["storm"], {"type_index": 1, "name": "LOC_EVENT_STORM"})
        self.assertEqual(out["drought"]["type_index"], -1)
        self.assertEqual(out["drought"]["turns_left"], 0)
        self.assertEqual(out["coastal_lowland"], 1)
        self.assertTrue(out["flooded"])
        self.assertFalse(out["submerged"])
        self.assertTrue(out["current_event"]["present"])
        self.assertEqual(out["current_event"]["fertility_added"], -1)
        self.assertEqual(out["current_event"]["event_type"], "RANDOM_EVENT_STORM")
        self.assertEqual(out["history_turns"], 10)
        self.assertEqual(out["history_count"], 2)
        self.assertEqual([h["turn"] for h in out["history"]], [42, 40])
        self.assertEqual(out["history_fertility_lost"], 3)
        self.assertIn("volcano_active", out["risk_flags"])
        self.assertIn("active_storm", out["risk_flags"])
        self.assertIn("flooded_lowland", out["risk_flags"])
        self.assertIn("current_turn_event", out["risk_flags"])
        self.assertIn("fertility_lost_in_window", out["risk_flags"])
        self.assertIn("improvement_pillaged", out["risk_flags"])
        self.assertNotIn("submerged_lowland", out["risk_flags"])
        # history_turns=0 -> only current turn event
        short = self.call("get_tile_risk", x=2, y=2, history_turns=0)
        self.assertEqual(short["history_count"], 1)
        self.assertEqual(short["history"][0]["turn"], 42)

    def test_tile_risk_fog_never_touches_active_getters(self):
        self.vm.execute("state.calls.atplot=0")
        revealed = self.call("get_tile_risk", x=4, y=4)
        self.assertEqual(revealed["status"], "revealed_not_visible")
        self.assertEqual(self.vm.execute("return state.calls.atplot"), 0)
        self.assertNotIn("volcano", revealed)
        self.assertNotIn("storm", revealed)
        self.assertNotIn("history", revealed)
        self.assertNotIn("risk_flags", revealed)
        unexplored = self.call("get_tile_risk", x=5, y=5)
        self.assertEqual(unexplored["status"], "unexplored")
        self.assertEqual(self.vm.execute("return state.calls.atplot"), 0)
        oob = self.call("get_tile_risk", x=9, y=9)
        self.assertEqual(oob["status"], "out_of_bounds")
        self.assertEqual(self.vm.execute("return state.calls.atplot"), 0)
        # negative coords are rejected by schema before Lua
        with self.assertRaises(ValueError):
            self.call("get_tile_risk", x=-1, y=0)

    # -- city recovery -------------------------------------------------------
    def test_city_power_and_repair_priority(self):
        out = self.call("get_city_recovery", city_id=65536)
        p = out["power"]
        self.assertTrue(p["available"])
        self.assertEqual(p["required"], 4)
        self.assertEqual(p["free"], 2)
        self.assertEqual(p["temporary"], 0)
        self.assertFalse(p["fully_powered"])
        self.assertEqual(p["advice"], "LOC_POWER_ADVICE")
        self.assertEqual(p["free_sources"][0], {"source": "Coal Plant", "value": 2})
        self.assertEqual(p["required_sources"][0], {"source": "City Load", "value": 4})
        self.assertEqual(p["generated_sources"][0], {"source": "Coal Plant", "value": 2})
        self.assertEqual(p["temporary_sources_available"], True)
        self.assertEqual(len(p["temporary_sources"]) if isinstance(p.get("temporary_sources"), list) else 0, 0)
        self.assertEqual(out["pillaged_district_count"], 1)
        self.assertEqual(out["pillaged_building_count"], 2)
        self.assertEqual(out["pillaged_improvement_count"], 2)
        d = out["pillaged_districts"][0]
        self.assertEqual(d["type"], "DISTRICT_INDUSTRIAL_ZONE")
        self.assertEqual(d["cost"], 120)
        self.assertEqual(d["progress"], 10)
        self.assertEqual(d["turns"], 5)
        self.assertTrue(d["can_produce"])
        bs = {b["type"]: b for b in out["pillaged_buildings"]}
        self.assertEqual(bs["BUILDING_FACTORY"]["cost"], 60)
        self.assertEqual(bs["BUILDING_FACTORY"]["turns"], 2)
        self.assertFalse(bs["BUILDING_FACTORY"]["can_produce"])
        self.assertEqual(bs["BUILDING_FACTORY"]["required_power"], 2)
        self.assertFalse(bs["BUILDING_FACTORY"]["power_source"])
        self.assertEqual(bs["BUILDING_COAL_POWER_PLANT"]["cost"], 80)
        self.assertEqual(bs["BUILDING_COAL_POWER_PLANT"]["progress"], 20)
        self.assertTrue(bs["BUILDING_COAL_POWER_PLANT"]["power_source"])
        imp = sorted((i["x"], i["y"], i["improvement"]) for i in out["pillaged_improvements"])
        self.assertEqual(imp, [(2, 1, "IMPROVEMENT_FARM"), (2, 2, "IMPROVEMENT_ANCIENT_TOWER_DEFENSE")])
        order = out["repair_order"]["items"]
        self.assertEqual([i["type"] for i in order],
                         ["BUILDING_COAL_POWER_PLANT", "DISTRICT_INDUSTRIAL_ZONE", "BUILDING_FACTORY"])
        self.assertEqual([i["rank"] for i in order], [1, 2, 3])
        self.assertTrue(order[0]["in_progress"])
        self.assertTrue(order[0]["power_first"])
        self.assertFalse(order[1]["power_first"])
        self.assertEqual(out["queue"]["is_repair"], True)
        # no power need -> pure same-kind cost order (district before buildings)
        self.vm.execute("state.cityDefs[1].power.fully=true")
        out2 = self.call("get_city_recovery", city_id=65536)
        self.assertEqual([i["type"] for i in out2["repair_order"]["items"]],
                         ["DISTRICT_INDUSTRIAL_ZONE", "BUILDING_FACTORY", "BUILDING_COAL_POWER_PLANT"])
        self.assertFalse(out2["repair_order"]["items"][0]["power_first"])
        # second local city: no damaged assets
        out3 = self.call("get_city_recovery", city_id=65537)
        self.assertEqual(out3["repair_order"]["count"], 0)
        self.assertEqual(out3["pillaged_district_count"], 0)
        # unknown local city is refused, never silently substituted
        with self.assertRaises(ValueError):
            self.call("get_city_recovery", city_id=12345)

    # -- apocalypse / zombies ------------------------------------------------
    def test_disabled_modes_do_not_read_climate_or_plot_state(self):
        self.vm.execute("state.calls.climate=0; state.calls.atplot=0")
        out = self.call("get_apocalypse_zombies_state")
        self.assertTrue(out["modes"]["available"])
        self.assertFalse(out["modes"]["apocalypse"])
        self.assertFalse(out["modes"]["zombies"])
        self.assertFalse(out["apocalypse"]["applicable"])
        self.assertFalse(out["zombies"]["applicable"])
        self.assertEqual(self.vm.execute("return state.calls.climate"), 0)
        self.assertEqual(self.vm.execute("return state.calls.atplot"), 0)
        self.assertNotIn("climate_change_level", out["apocalypse"])
        self.assertNotIn("visible", out["zombies"])
        self.assertNotIn("unknown_fields", out["zombies"])

    def test_apocalypse_and_zombies_enabled(self):
        self.vm.execute("state.calls.climate=0; state.calls.atplot=0;"
                        "state.caps.CAPABILITY_MEGADISASTERS=true; state.caps.CAPABILITY_TOWERDEFENSE=true")
        out = self.call("get_apocalypse_zombies_state")
        self.assertTrue(out["modes"]["apocalypse"])
        self.assertTrue(out["modes"]["zombies"])
        ap = out["apocalypse"]
        self.assertEqual(ap["climate_change_level"], 6)
        self.assertFalse(ap["imminent"])
        self.assertEqual(ap["climate_change_for_last_sea_level_event"], 6)
        self.assertEqual(ap["sea_level_phase"], 2)
        self.assertEqual(ap["sea_level_phase_total"], 2)
        self.assertEqual(ap["sea_level_event_name"], "LOC_EVENT_SEA_LEVEL_2")
        self.assertEqual(ap["trigger_unit_count"], 1)
        self.assertEqual(ap["trigger_units"][0], {"unit_id": 11, "x": 2, "y": 2, "type": "UNIT_SOOTHSAYER"})
        self.assertEqual(ap["trigger_plots_state"], "ok")
        # Raw targets include a fogged and an unexplored tile; neither is public.
        self.assertEqual(ap["trigger_plot_count"], 1)
        self.assertEqual(ap["trigger_plots"], [{"x": 2, "y": 2}])
        z = out["zombies"]
        self.assertTrue(z['scan_complete'])
        self.assertEqual(z["visible_count"], 1)
        self.assertEqual(z["visible_shown"], 1)
        self.assertEqual(z["visible"], [{"unit_id": 9001, "owner": 63, "x": 2, "y": 2, "damage": 10}])
        self.assertNotIn("9002", json.dumps(out))
        self.assertEqual(z["defense_improvement_count"], 2)
        types = sorted((d["x"], d["y"], d["type"], d["pillaged"]) for d in z["defense_improvements"])
        self.assertEqual(types, [(2, 2, "IMPROVEMENT_ANCIENT_TOWER_DEFENSE", True),
                                 (3, 1, "IMPROVEMENT_ANCIENT_TOWER_DEFENSE", False)])
        rome = z["projects"]["65536"]
        self.assertTrue(rome["PROJECT_CONVERT_ZOMBIES_RELIGIOUS"]["available"])
        self.assertTrue(rome["PROJECT_CONVERT_ZOMBIES_RELIGIOUS"]["can_produce"])
        self.assertEqual(rome["PROJECT_CONVERT_ZOMBIES_RELIGIOUS"]["turns_left"], 2)
        self.assertEqual(rome["PROJECT_CONVERT_ZOMBIES_RELIGIOUS"]["progress"], 3)
        self.assertFalse(rome["PROJECT_CONVERT_ZOMBIES_SCIENCE"]["can_produce"])
        self.assertEqual(rome["PROJECT_CONVERT_ZOMBIES_SCIENCE"]["turns_left"], 9)
        self.assertIn("global_zombie_deaths", z["unknown_fields"])
        self.assertIn("global_zombie_combat_strength", z["unknown_fields"])
        # level >= 8 marks the Apocalypse threshold used by the official tutorial listener
        self.vm.execute("state.climate.level=8")
        out2 = self.call("get_apocalypse_zombies_state")
        self.assertTrue(out2["apocalypse"]["imminent"])
        # no trigger unit -> location getter must not be reported as 'ok'
        self.vm.execute("state.meUnitDefs[1].type=5")
        out3 = self.call("get_apocalypse_zombies_state")
        self.assertEqual(out3["apocalypse"]["trigger_unit_count"], 0)
        self.assertEqual(out3["apocalypse"]["trigger_plots_state"], "no_trigger_unit")

    # -- dramatic ages -------------------------------------------------------
    def test_dramatic_ages_policies_and_city_risk(self):
        self.vm.execute("state.caps.CAPABILITY_DRAMATICAGES=true")
        out = self.call("get_dramatic_ages_status")
        self.assertTrue(out["modes"]["dramatic_ages"])
        era = out["era"]
        self.assertTrue(era["available"])
        self.assertEqual(era["type"], "ERA_MEDIEVAL")
        self.assertEqual(era["era_score"], 18)
        self.assertEqual(era["dark_age_threshold"], 25)
        self.assertEqual(era["golden_age_threshold"], 50)
        self.assertEqual(era["turns_to_min_end"], 8)
        self.assertEqual(era["projected_age_if_era_ended_now"], "dark")
        self.assertEqual(era["score_breakdown"], [{"source": "Historic Moment", "value": 4},
                                                  {"source": "Tech completed", "value": 2}])
        self.assertTrue(out["revolt_possible_at_next_age_change"])
        g = out["government"]
        self.assertEqual(g["type"], "GOVERNMENT_REPUBLIC")
        self.assertEqual(g["row_id"], 3)
        self.assertEqual(g["slot_count"], 3)
        self.assertEqual(g["open_slots"], 1)
        self.assertFalse(g["policy_change_made"])
        pol = out["policies"]
        self.assertEqual(pol["0"]["slot_type"], "SLOT_MILITARY")
        self.assertEqual(pol["0"]["policy"], "POLICY_URBAN_PLANNING")
        self.assertEqual(pol["0"]["name"], "LOC_POLICY_UP")
        self.assertFalse(pol["0"]["requires_golden_age"])
        self.assertFalse(pol["0"]["requires_dark_age"])
        self.assertEqual(pol["1"]["slot_type"], "SLOT_WILDCARD")
        self.assertEqual(pol["1"]["policy"], "POLICY_DARK_ONE")
        self.assertTrue(pol["1"]["requires_dark_age"])
        self.assertEqual(pol["2"]["slot_type"], "SLOT_ECONOMIC")
        self.assertTrue(pol["2"]["empty"])
        self.assertNotIn("policy", pol["2"])
        cities = {c["city_id"]: c for c in out["cities"]}
        self.assertEqual(set(cities), {65536, 65537})
        self.assertTrue(cities[65536]["capital_exempt"])
        self.assertIsNone(cities[65536]["risk_rank"])
        self.assertEqual(cities[65537]["risk_rank"], 1)
        self.assertEqual(cities[65537]["loyalty"], 12)
        self.assertEqual(cities[65537]["loyalty_per_turn"], -7.5)
        self.assertEqual(cities[65537]["turns_to_conversion"], 2)
        self.assertEqual([c["city_id"] for c in out["city_risk"]["candidates"]], [65537])
        # golden-age projection
        self.vm.execute("state.era.score=55")
        out2 = self.call("get_dramatic_ages_status")
        self.assertEqual(out2["era"]["projected_age_if_era_ended_now"], "golden")
        self.assertFalse(out2["revolt_possible_at_next_age_change"])
        # Dramatic ages has no normal age; ordinary rules still do.
        self.vm.execute("state.era.score=30")
        self.assertEqual(self.call("get_dramatic_ages_status")["era"]["projected_age_if_era_ended_now"], "dark")
        self.vm.execute("state.caps.CAPABILITY_DRAMATICAGES=false")
        out3 = self.call("get_dramatic_ages_status")
        self.assertEqual(out3["era"]["projected_age_if_era_ended_now"], "normal")
        self.assertIsNone(out3["revolt_possible_at_next_age_change"])
        # mode off -> no revolt flag; missing era API degrades to era.available=false
        self.vm.execute("state.caps.CAPABILITY_DRAMATICAGES=false; state.era_enabled=false")
        out4 = self.call("get_dramatic_ages_status")
        self.assertIsNone(out4["revolt_possible_at_next_age_change"])
        self.assertFalse(out4["era"]["available"])
        self.assertIn("government", out4)

    # -- randomized research tree -------------------------------------------
    def test_repeatable_visible_after_completion_not_before_reveal(self):
        self.vm.execute('''state.caps.CAPABILITY_TREE_RANDOMIZER=true
            GameInfo.Technologies[2].Repeatable=1; GameInfo.Civics[2].Repeatable=true
            state.tech.has[2]=true; state.civic.has[2]=true
            GameInfo.Technologies[3].Repeatable=0''')
        out = self.call('get_research_choices')
        self.assertNotIn('TECH_FUTURE', json.dumps(out))
        self.assertNotIn('CIVIC_FUTURE', json.dumps(out))
        self.vm.execute('state.tech.revealed[2]=true;state.civic.revealed[2]=true')
        out = self.call('get_research_choices')
        for group,name in [('techs','TECH_FUTURE'),('civics','CIVIC_FUTURE')]:
            self.assertIn(name,out[group]['available'])
            self.assertEqual([name],[item['type'] for item in out[group]['choices'] if item.get('repeatable')])
        self.assertNotIn('TECH_MINING',json.dumps(out))
        self.vm.execute('state.tech.can[2]=false;state.civic.can[2]=false')
        out=self.call('get_research_choices')
        self.assertNotIn('TECH_FUTURE',out['techs']['available'])
        self.assertNotIn('CIVIC_FUTURE',out['civics']['available'])

    def test_research_choices_revealed_only_in_random_tree(self):
        self.vm.execute("state.caps.CAPABILITY_TREE_RANDOMIZER=true")
        out = self.call("get_research_choices")
        self.assertTrue(out["randomized"])
        t = out["techs"]
        self.assertTrue(t["reveal_supported"])
        self.assertEqual(t["current"], "TECH_POTTERY")
        self.assertEqual([c["type"] for c in t["choices"]], ["TECH_POTTERY", "TECH_IRRIGATION"])
        self.assertEqual(t["available"], ["TECH_POTTERY", "TECH_IRRIGATION"])
        self.assertEqual(t["hidden_count"], 1)
        self.assertEqual(t["choices"][1], {"type": "TECH_IRRIGATION", "name": "LOC_TECH_IRRIGATION",
                                           "can_research": True, "turns": 5, "cost": 40,
                                           "progress": 0, "boosted": True})
        self.assertNotIn("TECH_FUTURE", json.dumps(out))
        self.assertNotIn("TECH_MINING", json.dumps(out))   # already researched, never a choice
        c = out["civics"]
        self.assertTrue(c["reveal_supported"])
        self.assertEqual(c["current"], "CIVIC_CODE_OF_LAWS")
        self.assertEqual([x["type"] for x in c["choices"]], ["CIVIC_CODE_OF_LAWS", "CIVIC_CRAFT_LEADER"])
        self.assertEqual(c["available"], ["CIVIC_CODE_OF_LAWS", "CIVIC_CRAFT_LEADER"])
        self.assertEqual(c["hidden_count"], 1)
        self.assertNotIn("CIVIC_FUTURE", json.dumps(out))
        self.assertNotIn("CIVIC_FOREIGN_TRADE", json.dumps(out))
        self.assertEqual(c["choices"][1]["turns"], 4)
        # once revealed, the future tech/civic become visible options
        self.vm.execute("state.tech.revealed[2]=true; state.civic.revealed[2]=true")
        out2 = self.call("get_research_choices")
        self.assertIn("TECH_FUTURE", out2["techs"]["available"])
        self.assertIn("CIVIC_FUTURE", out2["civics"]["available"])
        self.assertEqual(out2["techs"]["hidden_count"], 0)

    def test_random_edges_hide_both_unseen_ends(self):
        self.vm.execute('''state.caps.CAPABILITY_TREE_RANDOMIZER=true
        UITree={GetAvailableTechs=function()return {{Name=1,PrereqTechTypes={0,2}},{Name=2,PrereqTechTypes={0}}}end,
                GetAvailableCivics=function()return {{CivicType=1,PrereqCivicTypes={0,2}}}end}''')
        out=self.call('get_research_choices')
        self.assertEqual(out['techs']['visible_edges'],[{'requires':'TECH_POTTERY','unlocks':'TECH_IRRIGATION'}])
        self.assertEqual(out['civics']['visible_edges'],[{'requires':'CIVIC_CODE_OF_LAWS','unlocks':'CIVIC_CRAFT_LEADER'}])
        self.assertNotIn('FUTURE',json.dumps(out))

    def test_research_fails_closed_when_reveal_api_missing(self):
        self.vm.execute("state.caps.CAPABILITY_TREE_RANDOMIZER=true; techMgr.IsTechRevealed=nil")
        out = self.call("get_research_choices")
        self.assertTrue(out["randomized"])
        self.assertFalse(out["techs"]["reveal_supported"])
        self.assertEqual(out["techs"]["choices"], [])
        self.assertEqual(out["techs"]["available"], [])
        self.assertEqual(out["techs"]["hidden_count"], 4)   # every tech, including researched, fails closed
        self.assertNotIn("TECH_POTTERY", json.dumps(out["techs"]["choices"]))
        # civics API still present -> unchanged behaviour
        self.assertEqual(len(out["civics"]["choices"]), 2)

    def test_non_random_tree_lists_all_revealed_choices(self):
        self.vm.execute("state.caps.CAPABILITY_TREE_RANDOMIZER=false;"
                        "state.tech.revealed[2]=true; state.civic.revealed[2]=true")
        out = self.call("get_research_choices")
        self.assertFalse(out["randomized"])
        self.assertEqual([c["type"] for c in out["techs"]["choices"]],
                         ["TECH_POTTERY", "TECH_IRRIGATION", "TECH_FUTURE"])
        self.assertEqual(out["techs"]["hidden_count"], 0)


if __name__ == "__main__":
    unittest.main()
