"""Read-only "world" lenses for Civ 6 MCP Plus: disasters, tile hazards, city power/repair,
Apocalypse & Zombies mode state, Dramatic Ages city-loss risk + policies, and randomized-tree
research choices. Same capture/probe contract as plus_observe / plus_lenses.

Player perspective: every query only reports what the local player may know. Events on
non-revealed tiles are dropped; active hazard getters are only called on currently visible
tiles; zombie units are only listed when on a visible tile; random-tree choices are only
listed when the engine's own IsTechRevealed / IsCivicRevealed says the player has seen them.
"""
import re

from .plus_api import tool
from .plus_observe import _capture, _probe

_INT = {"type": "integer", "minimum": 0, "maximum": 2147483647}

TOOLS = [
    tool("get_disaster_history",
         "只读玩家视角：最近的随机/气候灾害事件与肥力损失汇总（Global 事件或已揭示地块才列出），"
         "附气候灾害概率快照。since 默认当前回合-40，最多回看 200 回合；limit 1-100。",
         {"since": _INT, "limit": {"type": "integer", "minimum": 1, "maximum": 100}}),
    tool("get_tile_risk",
         "只读玩家视角：单格灾害风险（火山/风暴/干旱/沿海低地淹没/本回合事件/该格灾害史肥力损失）。"
         "未探索格不返回；仅已揭示但当前不可见的格只返回状态，不调用任何活动灾害读数。",
         {"x": _INT, "y": _INT, "history_turns": {"type": "integer", "minimum": 0, "maximum": 60}},
         ["x", "y"]),
    tool("get_city_recovery",
         "只读玩家视角：本地城市供电详情（需求/供给/临时/分项来源/建议）、被掠夺区域/建筑/改良，"
         "以及启发式修复顺序（非引擎优先级）。仅接受本地城市的完整 city_id。",
         {"city_id": _INT}, ["city_id"]),
    tool("get_apocalypse_zombies_state",
         "只读玩家视角：天启与僵尸之围专题状态。能力开关来自 GameCapabilities；天启给出气候变化等级、"
         "海平面阶段、可触发灾害的己方单位及可行地块；僵尸给出可见的 UNIT_MODE_ZOMBIE、"
         "己方防御改良与城市丧尸控制项目可生产状态。未启用的模式不做对应读取。"),
    tool("get_dramatic_ages_status",
         "只读玩家视角：时代分数/阈值/黄金或黑暗时代、当前政府与已插政策卡（含黄金/黑暗政策标记）、"
         "各城忠诚度与预计叛变回合；按忠诚压力给出戏剧时代失城风险启发式排序（首都豁免）。"),
    tool("get_research_choices",
         "只读玩家视角：当前研究/市政与可选清单，仅包含引擎 IsTechRevealed / IsCivicRevealed 判定为"
         "已揭示的项目；visible_edges 为当前 UITree 中两端均已揭示的前置关系，缺少接口时不拿静态树代替。"),
]

# ---------------------------------------------------------------------------
# 1) Disaster history (+ climate probability snapshot, official ClimateScreen getters)
# ---------------------------------------------------------------------------
_DISASTERS = r'''
local from=__SINCE__
local limit=__LIMIT__
local turn=Game.GetCurrentGameTurn()
put('window.from',from); put('window.to',turn)
put('history_supported',GameRandomEvents~=nil)
local vis=PlayersVisibility[me]
local count=0
local lost,gained,damaged,units_lost,pop_lost=0,0,0,0,0
local truncated=false
for t=turn,from,-1 do
  local ev=safe(function() return GameRandomEvents.GetEventsForTurn(t) end)
  if ev then
    local def=safe(function() return GameInfo.RandomEvents[ev.RandomEvent] end)
    local loc=safe(function() return ev.CurrentLocation end)
    if loc==nil or loc<0 then loc=safe(function() return ev.StartLocation end) end
    local plot=nil
    local px,py=nil,nil
    if loc~=nil and loc>=0 then
      plot=safe(function() return Map.GetPlotByIndex(loc) end)
      if plot then
        px=safe(function() return plot:GetX() end)
        py=safe(function() return plot:GetY() end)
      end
    end
    local is_global = (def~=nil and def.Global==true)
    local revealed=false
    if px~=nil and py~=nil then
      revealed = safe(function() return vis:IsRevealed(px,py) end)==true
    end
    if is_global or revealed then
      count=count+1
      local fa=safe(function() return ev.FertilityAdded end)
      if type(fa)=='number' then
        if fa<0 then lost=lost-fa elseif fa>0 then gained=gained+fa end
      end
      local td=safe(function() return ev.TilesDamaged end)
      if type(td)=='number' then damaged=damaged+td end
      local ul=safe(function() return ev.UnitsLost end)
      if type(ul)=='number' then units_lost=units_lost+ul end
      local pl=safe(function() return ev.PopLost end)
      if type(pl)=='number' then pop_lost=pop_lost+pl end
      if count<=limit then
        local i=count-1
        local k='events.'..i..'.'
        put(k..'turn',t)
        put(k..'random_event_index',ev.RandomEvent)
        read(k..'event_type',function() return def.RandomEventType end)
        read(k..'name',function() if def and def.Name then return Locale.Lookup(def.Name) end end)
        read(k..'label',function() return ev.Name end)
        put(k..'global',is_global)
        if revealed then put(k..'x',px); put(k..'y',py) end
        if plot and revealed then
          local visible=safe(function() return vis:IsVisible(px,py) end)==true
          if visible then read(k..'owner',function() return plot:GetOwner() end) end
          put(k..'visible',visible)
        end
        read(k..'fertility_added',function() return ev.FertilityAdded end)
        read(k..'tiles_damaged',function() return ev.TilesDamaged end)
        read(k..'units_lost',function() return ev.UnitsLost end)
        read(k..'pop_lost',function() return ev.PopLost end)
        read(k..'climate_change_points',function() return def.ClimateChangePoints end)
        read(k..'effect_operator',function() return def.EffectOperatorType end)
      elseif count==limit+1 then
        truncated=true
      end
    end
  end
end
put('returned',math.min(count,limit))
put('eligible_total',count)
put('truncated',truncated)
put('totals.fertility_tiles_lost',lost)
put('totals.fertility_tiles_gained',gained)
put('totals.tiles_damaged',damaged)
put('totals.units_lost',units_lost)
put('totals.pop_lost',pop_lost)
put('climate.available',GameClimate~=nil)
read('climate.climate_change_level',function() return GameClimate.GetClimateChangeLevel() end)
read('climate.temperature_change',function() return GameClimate.GetTemperatureChange() end)
read('climate.total_co2',function() return GameClimate.GetTotalCO2Footprint() end)
read('climate.my_co2',function() return GameClimate.GetPlayerCO2Footprint(me,false) end)
read('climate.storm_percent_chance',function() return GameClimate.GetStormPercentChance() end)
read('climate.flood_percent_chance',function() return GameClimate.GetFloodPercentChance() end)
read('climate.eruption_percent_chance',function() return GameClimate.GetEruptionPercentChance() end)
read('climate.drought_percent_chance',function() return GameClimate.GetDroughtPercentChance() end)
read('climate.fire_percent_chance',function() return GameClimate.GetFirePercentChance() end)
read('climate.storm_increased_chance',function() return GameClimate.GetStormClimateIncreasedChance() end)
read('climate.flood_increased_chance',function() return GameClimate.GetFloodClimateIncreasedChance() end)
read('climate.drought_increased_chance',function() return GameClimate.GetDroughtClimateIncreasedChance() end)
read('climate.fire_increased_chance',function() return GameClimate.GetFireClimateIncreasedChance() end)
read('climate.next_ice_loss_turns',function() return GameClimate.GetNextIceLossTurns() end)
read('climate.next_sea_level_rise_turns',function() return GameClimate.GetNextSeaLevelRiseTurns() end)
read('climate.tiles_flooded',function() return GameClimate.GetTilesFlooded() end)
read('climate.tiles_submerged',function() return GameClimate.GetTilesSubmerged() end)
read('climate.deforestation_type',function() return GameClimate.GetDeforestationType() end)
'''

# ---------------------------------------------------------------------------
# 2) Single tile hazards, visible-only active getters
# ---------------------------------------------------------------------------
_TILE_RISK = r'''
local x=__X__
local y=__Y__
local hist=__HIST__
put('x',x); put('y',y)
local w,h=Map.GetGridSize()
if x>=w or y>=h then put('status','out_of_bounds'); return end
local plot=Map.GetPlot(x,y)
if not plot or plot:GetX()~=x or plot:GetY()~=y then put('status','out_of_bounds'); return end
local index=plot:GetIndex()
put('index',index)
local vis=safe(function() return PlayersVisibility[me] end)
local visible=safe(function() return vis:IsVisible(x,y) end)
local revealed=safe(function() return vis:IsRevealed(x,y) end)
if visible~=true then
  if visible==nil or revealed==nil then put('status','unknown')
  elseif revealed then put('status','revealed_not_visible')
  else put('status','unexplored') end
  return
end
put('status','visible')
put('status_reason','visible_plot')
read('terrain',function() return GameInfo.Terrains[plot:GetTerrainType()].TerrainType end)
read('feature',function()
  local i=plot:GetFeatureType()
  if i<0 then return 'NONE' end
  return GameInfo.Features[i].FeatureType
end)
read('improvement',function()
  local i=plot:GetImprovementType()
  if i<0 then return 'NONE' end
  return GameInfo.Improvements[i].ImprovementType
end)
read('owner',function() return plot:GetOwner() end)
read('improvement_pillaged',function() return plot:IsImprovementPillaged() end)
read('river',function() return plot:IsRiver() end)
read('fresh_water',function() return plot:IsFreshWater() end)
read('volcano.is_volcano',function() return MapFeatureManager.IsVolcano(plot) end)
read('volcano.active',function() return MapFeatureManager.IsActiveVolcano(plot) end)
read('volcano.erupting',function() return MapFeatureManager.IsVolcanoErupting(plot) end)
read('volcano.name',function() return MapFeatureManager.GetVolcanoName(plot) end)
read('storm.type_index',function() return GameClimate.GetActiveStormTypeAtPlot(plot) end)
read('storm.name',function()
  local i=GameClimate.GetActiveStormTypeAtPlot(plot)
  if i and i>=0 then return Locale.Lookup(GameInfo.RandomEvents[i].Name) end
end)
read('drought.type_index',function() return GameClimate.GetActiveDroughtTypeAtPlot(plot) end)
read('drought.name',function()
  local i=GameClimate.GetActiveDroughtTypeAtPlot(plot)
  if i and i>=0 then return Locale.Lookup(GameInfo.RandomEvents[i].Name) end
end)
read('drought.turns_left',function() return GameClimate.GetDroughtTurnsAtPlot(plot) end)
read('coastal_lowland',function() return TerrainManager.GetCoastalLowlandType(plot) end)
read('flooded',function() return TerrainManager.IsFlooded(plot) end)
read('submerged',function() return TerrainManager.IsSubmerged(plot) end)
local cur=safe(function() return GameRandomEvents.GetCurrentTurnEventAtPlot(index) end)
put('current_event.present',cur~=nil)
if cur then
  put('current_event.random_event_index',cur.RandomEvent)
  read('current_event.event_type',function() return GameInfo.RandomEvents[cur.RandomEvent].RandomEventType end)
  read('current_event.name',function() return Locale.Lookup(GameInfo.RandomEvents[cur.RandomEvent].Name) end)
  read('current_event.fertility_added',function() return cur.FertilityAdded end)
  read('current_event.tiles_damaged',function() return cur.TilesDamaged end)
  read('current_event.units_lost',function() return cur.UnitsLost end)
  read('current_event.pop_lost',function() return cur.PopLost end)
end
local turn=Game.GetCurrentGameTurn()
local first=math.max(0,turn-hist)
local evs=0
local lost=0
for t=turn,first,-1 do
  local ev=safe(function() return GameRandomEvents.GetEventsForTurn(t) end)
  if ev then
    local loc=safe(function() return ev.CurrentLocation end)
    if loc==nil or loc<0 then loc=safe(function() return ev.StartLocation end) end
    if loc==index and evs<20 then
      local k='history.'..evs..'.'
      put(k..'turn',t)
      read(k..'event_type',function() return GameInfo.RandomEvents[ev.RandomEvent].RandomEventType end)
      read(k..'name',function() return Locale.Lookup(GameInfo.RandomEvents[ev.RandomEvent].Name) end)
      read(k..'fertility_added',function() return ev.FertilityAdded end)
      read(k..'tiles_damaged',function() return ev.TilesDamaged end)
      read(k..'units_lost',function() return ev.UnitsLost end)
      read(k..'pop_lost',function() return ev.PopLost end)
      local fa=safe(function() return ev.FertilityAdded end)
      if type(fa)=='number' and fa<0 then lost=lost-fa end
      evs=evs+1
    end
  end
end
put('history_turns',hist)
put('history_count',evs)
put('history_fertility_lost',lost)
'''

# ---------------------------------------------------------------------------
# 3) City power + damaged assets (repair candidates)
# ---------------------------------------------------------------------------
_CITY_RECOVERY = r'''
local c=nil
for _,city in player:GetCities():Members() do
  if city:GetID()==__ID__ then c=city; break end
end
put('found',c~=nil)
if not c then return end
put('city_id',c:GetID())
put('name',Locale.Lookup(c:GetName()))
put('x',c:GetX()); put('y',c:GetY()); put('population',c:GetPopulation())
local p=safe(function() return c:GetPower() end)
put('power.available',p~=nil)
if p then
  read('power.required',function() return p:GetRequiredPower() end)
  read('power.free',function() return p:GetFreePower() end)
  read('power.temporary',function() return p:GetTemporaryPower() end)
  read('power.fully_powered',function() return p:IsFullyPowered() end)
  read('power.fully_powered_by_active_project',function() return p:IsFullyPoweredByActiveProject() end)
  read('power.advice',function() return c:GetPowerAdvice() end)
  local groups={
    {'free_sources','GetFreePowerSources'},
    {'temporary_sources','GetTemporaryPowerSources'},
    {'required_sources','GetRequiredPowerSources'},
    {'generated_sources','GetGeneratedPowerSources'}
  }
  for _,g in ipairs(groups) do
    local list=safe(function() return p[g[2]](p) end)
    put('power.'..g[1]..'_available',list~=nil)
    if list then
      local n=0
      for i,item in ipairs(list) do
        if n<20 then
          local source,value=next(item)
          local k='power.'..g[1]..'.'..n..'.'
          put(k..'source',source)
          read(k..'value',function() return value end)
          n=n+1
        end
      end
    end
  end
end
local q=c:GetBuildQueue()
put('queue.size',q:GetSize())
read('queue.current_hash',function() return q:GetCurrentProductionTypeHash() end)
if q:GetSize()>0 then read('queue.turns_left',function() return q:GetTurnsLeft() end) end
local dn=0
for _,d in c:GetDistricts():Members() do
  local pill=safe(function() return d:IsPillaged() end)
  if pill==true then
    local ti=safe(function() return d:GetType() end)
    local row=safe(function() return GameInfo.Districts[ti] end)
    if row and dn<30 then
      local k='pillaged_districts.'..dn..'.'
      put(k..'type',row.DistrictType)
      put(k..'hash',row.Hash)
      put(k..'index',row.Index)
      put(k..'x',d:GetX()); put(k..'y',d:GetY())
      read(k..'cost',function() return q:GetDistrictCost(row.Index) end)
      read(k..'progress',function() return q:GetDistrictProgress(row.Index) end)
      read(k..'turns',function() return q:GetTurnsLeft(row.DistrictType) end)
      read(k..'can_produce',function() return q:CanProduce(row.Hash,true) end)
      dn=dn+1
    end
  end
end
put('pillaged_district_count',dn)
local xp2={}
safe(function()
  for row in GameInfo.Buildings_XP2() do xp2[row.BuildingType]=row end
end)
local b=c:GetBuildings()
local bn=0
for row in GameInfo.Buildings() do
  local built=safe(function() return b:HasBuilding(row.Index) end)
  local pill=safe(function() return b:IsPillaged(row.Hash) end)
  if built==true and pill==true and bn<50 then
    local k='pillaged_buildings.'..bn..'.'
    put(k..'type',row.BuildingType)
    put(k..'hash',row.Hash)
    put(k..'index',row.Index)
    read(k..'cost',function() return q:GetBuildingCost(row.Index) end)
    read(k..'progress',function() return q:GetBuildingProgress(row.Index) end)
    read(k..'turns',function() return q:GetTurnsLeft(row.Hash) end)
    read(k..'can_produce',function() return q:CanProduce(row.Hash,true) end)
    local xr=xp2[row.BuildingType]
    if xr then
      read(k..'required_power',function() return xr.RequiredPower end)
      read(k..'power_source',function() return xr.ResourceTypeConvertedToPower~=nil end)
    end
    bn=bn+1
  end
end
put('pillaged_building_count',bn)
local plots=safe(function() return Map.GetCityPlots():GetPurchasedPlots(c) end)
local im=0
if plots then
  for _,idx in pairs(plots) do
    local pl=safe(function() return Map.GetPlotByIndex(idx) end)
    if pl and safe(function() return pl:GetOwner() end)==me then
      if safe(function() return pl:IsImprovementPillaged() end)==true then
        if im<20 then
          local k='pillaged_improvements.'..im..'.'
          put(k..'x',pl:GetX()); put(k..'y',pl:GetY())
          read(k..'improvement',function() return GameInfo.Improvements[pl:GetImprovementType()].ImprovementType end)
        end
        im=im+1
      end
    end
  end
end
put('pillaged_improvement_count',im)
'''

# ---------------------------------------------------------------------------
# 4) Apocalypse + Zombies thematic state
# ---------------------------------------------------------------------------
_APOC_ZOMBIES = r'''
local capsAvail=safe(function() return GameCapabilities~=nil end)==true
put('modes.available',capsAvail)
local caps={}
for _,n in ipairs({'CAPABILITY_MEGADISASTERS','CAPABILITY_RANDOM_EVENTS','CAPABILITY_TOWERDEFENSE',
                   'CAPABILITY_DRAMATICAGES','CAPABILITY_TREE_RANDOMIZER'}) do
  local v=safe(function() return GameCapabilities.HasCapability(n) end)
  caps[n]=v
end
put('modes.apocalypse',caps['CAPABILITY_MEGADISASTERS'])
put('modes.random_events',caps['CAPABILITY_RANDOM_EVENTS'])
put('modes.zombies',caps['CAPABILITY_TOWERDEFENSE'])
put('modes.dramatic_ages',caps['CAPABILITY_DRAMATICAGES'])
put('modes.tree_randomizer',caps['CAPABILITY_TREE_RANDOMIZER'])
put('apocalypse.applicable',caps['CAPABILITY_MEGADISASTERS']==true)
if caps['CAPABILITY_MEGADISASTERS']==true then
  read('apocalypse.climate_change_level',function() return GameClimate.GetClimateChangeLevel() end)
  read('apocalypse.climate_change_for_last_sea_level_event',function() return GameClimate.GetClimateChangeForLastSeaLevelEvent() end)
  read('apocalypse.from_realism',function() return GameClimate.GetClimateChangeFromRealism() end)
  read('apocalypse.from_temperature',function() return GameClimate.GetClimateChangeFromTemperature() end)
  read('apocalypse.temperature_change',function() return GameClimate.GetTemperatureChange() end)
  read('apocalypse.total_co2',function() return GameClimate.GetTotalCO2Footprint() end)
  read('apocalypse.my_co2',function() return GameClimate.GetPlayerCO2Footprint(me,false) end)
  put('apocalypse.imminent',safe(function() return GameClimate.GetClimateChangeLevel()>=8 end)==true)
  local target=safe(function() return GameClimate.GetClimateChangeForLastSeaLevelEvent() end)
  local total,curIndex,phase=0,nil,0
  safe(function()
    for row in GameInfo.RandomEvents() do
      if row.EffectOperatorType=='SEA_LEVEL' then
        total=total+1
        if target~=nil and target>=0 and row.ClimateChangePoints==target then curIndex=row.Index end
      end
    end
    if curIndex then
      for row in GameInfo.RandomEvents() do
        if row.EffectOperatorType=='SEA_LEVEL' and row.Index<=curIndex then phase=phase+1 end
      end
    end
  end)
  put('apocalypse.sea_level_phase_total',total)
  put('apocalypse.sea_level_phase',phase)
  read('apocalypse.sea_level_event_name',function()
    if curIndex then return Locale.Lookup(GameInfo.RandomEvents[curIndex].Name) end
  end)
  local triggers={}
  for _,u in player:GetUnits():Members() do
    local ut=safe(function() return u:GetType() end)
    local row=safe(function() return GameInfo.Units_XP2[ut] end)
    if row and row.CanCauseDisasters==true then
      triggers[#triggers+1]={id=u:GetID(),x=u:GetX(),y=u:GetY(),type=safe(function() return GameInfo.Units[ut].UnitType end)}
    end
  end
  put('apocalypse.trigger_unit_count',#triggers)
  for i=1,math.min(#triggers,10) do
    local t=triggers[i]
    local k='apocalypse.trigger_units.'..(i-1)..'.'
    put(k..'unit_id',t.id); put(k..'x',t.x); put(k..'y',t.y); put(k..'type',t.type)
  end
  if #triggers>0 then
    local raw=safe(function() return GameClimate.GetLocationsForPossibleTriggerableEvents(me) end)
    if raw~=nil then
      put('apocalypse.trigger_plots_state','ok')
      local count=0
      for i=1,#raw do
        local pl=safe(function() return Map.GetPlotByIndex(raw[i]) end)
        if pl and safe(function() return PlayersVisibility[me]:IsVisible(pl:GetX(),pl:GetY()) end)==true then
          local k='apocalypse.trigger_plots.'..count..'.'
          if count<20 then put(k..'x',pl:GetX()); put(k..'y',pl:GetY()) end
          count=count+1
        end
      end
      put('apocalypse.trigger_plot_count',count)
    else
      put('apocalypse.trigger_plots_state','unavailable')
    end
  else
    put('apocalypse.trigger_plots_state','no_trigger_unit')
  end
end
put('zombies.applicable',caps['CAPABILITY_TOWERDEFENSE']==true)
if caps['CAPABILITY_TOWERDEFENSE']==true then
  local zc,shown=0,0
  local complete=pcall(function()
    local vis=PlayersVisibility[me]
    assert(vis.IsVisible and vis.IsUnitVisible and Units.GetUnitsInPlotLayerID)
    local w,h=Map.GetGridSize()
    for uy=0,h-1 do for ux=0,w-1 do
      if vis:IsVisible(ux,uy)==true then
        for _,u in pairs(Units.GetUnitsInPlotLayerID(ux,uy,MapLayers.ANY) or {}) do
          if vis:IsUnitVisible(u)==true then
            local row=GameInfo.Units[u:GetType()]
            if row and row.UnitType=='UNIT_MODE_ZOMBIE' then
              local i=u:GetOwner()
              zc=zc+1
              if shown<20 then
                local k='zombies.visible.'..shown..'.'
                put(k..'unit_id',u:GetID()); put(k..'owner',i); put(k..'x',ux); put(k..'y',uy)
                read(k..'damage',function() return u:GetDamage() end)
                shown=shown+1
              end
            end
          end
        end
      end
    end end
  end)
  put('zombies.scan_complete',complete)
  if complete then put('zombies.visible_count',zc) end
  put('zombies.visible_shown',shown)
  local defense={}
  for _,t in ipairs({'IMPROVEMENT_ANCIENT_TOWER_DEFENSE','IMPROVEMENT_MODERN_TOWER_DEFENSE',
                     'IMPROVEMENT_ANCIENT_TRAP_DEFENSE','IMPROVEMENT_MODERN_TRAP_DEFENSE'}) do defense[t]=true end
  local seen={}
  local dc,dshow=0,0
  for _,city in player:GetCities():Members() do
    local plots=safe(function() return Map.GetCityPlots():GetPurchasedPlots(city) end)
    if plots then
      for _,idx in pairs(plots) do
        if not seen[idx] then
          seen[idx]=true
          local pl=safe(function() return Map.GetPlotByIndex(idx) end)
          if pl and safe(function() return pl:GetOwner() end)==me then
            local imp=safe(function() return GameInfo.Improvements[pl:GetImprovementType()].ImprovementType end)
            if imp and defense[imp] then
              dc=dc+1
              if dshow<20 then
                local k='zombies.defense_improvements.'..dshow..'.'
                put(k..'x',pl:GetX()); put(k..'y',pl:GetY()); put(k..'type',imp)
                put(k..'pillaged',safe(function() return pl:IsImprovementPillaged() end)==true)
                dshow=dshow+1
              end
            end
          end
        end
      end
    end
  end
  put('zombies.defense_improvement_count',dc)
  local projects={'PROJECT_CONVERT_ZOMBIES_RELIGIOUS','PROJECT_CONVERT_ZOMBIES_SCIENCE'}
  for _,city in player:GetCities():Members() do
    local cid=city:GetID()
    local q=safe(function() return city:GetBuildQueue() end)
    if q then
      for _,pt in ipairs(projects) do
        local row=nil
        for r in GameInfo.Projects() do if r.ProjectType==pt then row=r; break end end
        if row then
          local k='zombies.projects.'..cid..'.'..pt..'.'
          put(k..'available',true)
          read(k..'can_produce',function() return q:CanProduce(row.Hash,true) end)
          read(k..'turns_left',function() return q:GetTurnsLeft(row.ProjectType) end)
          read(k..'progress',function() return q:GetProjectProgress(row.Index) end)
        end
      end
    end
  end
end
'''

# ---------------------------------------------------------------------------
# 5) Dramatic Ages: era, government/policies, city loyalty risk
# ---------------------------------------------------------------------------
_DRAMATIC = r'''
put('modes.available',safe(function() return GameCapabilities~=nil end)==true)
read('modes.dramatic_ages',function() return GameCapabilities.HasCapability('CAPABILITY_DRAMATICAGES') end)
local eras=safe(function() return Game.GetEras() end)
put('era.available',eras~=nil)
put('current_turn',Game.GetCurrentGameTurn())
if eras then
  read('era.index',function() return eras:GetCurrentEra() end)
  read('era.type',function() local i=eras:GetCurrentEra(); if i and i>=0 then return GameInfo.Eras[i].EraType end end)
  read('era.name',function() local i=eras:GetCurrentEra(); if i and i>=0 then return Locale.Lookup(GameInfo.Eras[i].Name) end end)
  read('era.is_final',function() return eras:GetCurrentEra()==eras:GetFinalEra() end)
  read('era.start_turn',function() return eras:GetCurrentEraStartTurn() end)
  read('era.min_end_turn',function() return eras:GetCurrentEraMinimumEndTurn() end)
  read('era.max_end_turn',function() return eras:GetCurrentEraMaximumEndTurn() end)
  read('era.golden_age',function() return eras:HasGoldenAge(me) end)
  read('era.dark_age',function() return eras:HasDarkAge(me) end)
  read('era.era_score',function() return eras:GetPlayerCurrentScore(me) end)
  read('era.golden_age_threshold',function() return eras:GetPlayerGoldenAgeThreshold(me) end)
  read('era.dark_age_threshold',function() return eras:GetPlayerDarkAgeThreshold(me) end)
  local br=safe(function() return eras:GetPlayerCurrentEraScoreBreakdown(me) end)
  if br then
    for i,item in ipairs(br) do
      if i<=20 then
        local src,val=next(item)
        local k='era.score_breakdown.'..(i-1)..'.'
        put(k..'source',src)
        read(k..'value',function() return val end)
      end
    end
  end
end
local cul=player:GetCulture()
read('government.row_id',function() return cul:GetCurrentGovernment() end)
read('government.type',function() local g=cul:GetCurrentGovernment(); if g and g>=0 then return GameInfo.Governments[g].GovernmentType end end)
read('government.name',function() local g=cul:GetCurrentGovernment(); if g and g>=0 then return Locale.Lookup(GameInfo.Governments[g].Name) end end)
read('government.open_slots',function() return cul:GetNumPolicySlotsOpen() end)
read('government.policy_change_made',function() return cul:PolicyChangeMade() end)
read('government.civic_completed_this_turn',function() return cul:CivicCompletedThisTurn() end)
local n=safe(function() return cul:GetNumPolicySlots() end)
put('government.slot_count',n)
if n then
  for i=0,n-1 do
    local k='policies.'..i..'.'
    local st=safe(function() return cul:GetSlotType(i) end)
    if st~=nil then
      put(k..'slot_type',safe(function() return GameInfo.GovernmentSlots[st].GovernmentSlotType end))
    else
      put(k..'slot_type',nil)
    end
    local pid=safe(function() return cul:GetSlotPolicy(i) end)
    put(k..'empty',pid==-1)
    if type(pid)=='number' and pid>=0 then
      local ptype=safe(function() return GameInfo.Policies[pid].PolicyType end)
      put(k..'policy',ptype)
      put(k..'name',safe(function() return Locale.Lookup(GameInfo.Policies[pid].Name) end))
      if ptype then
        put(k..'requires_golden_age',safe(function()
          local e=GameInfo.Policies_XP1[ptype]; return e~=nil and e.RequiresGoldenAge==1
        end)==true)
        put(k..'requires_dark_age',safe(function()
          local e=GameInfo.Policies_XP1[ptype]; return e~=nil and e.RequiresDarkAge==1
        end)==true)
      end
    end
  end
end
for _,c in player:GetCities():Members() do
  local ci=safe(function() return c:GetCulturalIdentity() end)
  local k='cities.'..c:GetID()..'.'
  put(k..'name',Locale.Lookup(c:GetName()))
  put(k..'x',c:GetX()); put(k..'y',c:GetY()); put(k..'population',c:GetPopulation())
  put(k..'is_capital',safe(function() return c:IsCapital() end)==true)
  put(k..'capital_known',safe(function() return c:IsCapital() end)~=nil)
  read(k..'loyalty',function() return ci:GetLoyalty() end)
  read(k..'loyalty_per_turn',function() return ci:GetLoyaltyPerTurn() end)
  read(k..'conversion_outcome',function() return ci:GetConversionOutcome() end)
  read(k..'turns_to_conversion',function() return ci:GetTurnsToConversion() end)
end
'''

# ---------------------------------------------------------------------------
# 6) Research choices restricted to revealed techs / civics
# ---------------------------------------------------------------------------
_RESEARCH = r'''
local randomized=safe(function() return GameCapabilities.HasCapability('CAPABILITY_TREE_RANDOMIZER') end)
local switch=safe(function()return GameConfiguration.GetValue('GAMEMODE_TREE_RANDOMIZER')end)
if switch==true or switch==1 or switch=='1' then randomized=true end
local knownTech,knownCivic={},{}
local function repeatable(row) return row.Repeatable==true or row.Repeatable==1 end
put('randomized',randomized)
local pt=player:GetTechs()
local pc=player:GetCulture()
put('techs.reveal_supported',safe(function() return type(pt.IsTechRevealed)=='function' end)==true)
put('civics.reveal_supported',safe(function() return type(pc.IsCivicRevealed)=='function' end)==true)
read('techs.current',function()
  local i=pt:GetResearchingTech()
  if i==nil or i<0 then return 'NONE' end
  return GameInfo.Technologies[i].TechnologyType
end)
local tn,th,ttr=0,0,false
for row in GameInfo.Technologies() do
  local id=row.Index
  local revealed=safe(function() return pt:IsTechRevealed(id) end)
  if revealed==true or (revealed==nil and randomized==false) then knownTech[id]=row.TechnologyType end
  if not knownTech[id] then
    th=th+1
  elseif repeatable(row) or safe(function() return pt:HasTech(id) end)~=true then
    if tn<192 then
      local k='techs.choice_list.'..tn..'.'
      local can=safe(function() return pt:CanResearch(id) end)
      put(k..'type',row.TechnologyType)
      if repeatable(row) then put(k..'repeatable',true) end
      put(k..'name',safe(function() return Locale.Lookup(row.Name) end))
      put(k..'can_research',can==true)
      if can==true then
        read(k..'turns',function() return pt:GetTurnsToResearch(id) end)
        read(k..'cost',function() return pt:GetResearchCost(id) end)
        read(k..'progress',function() return pt:GetResearchProgress(id) end)
        read(k..'boosted',function() return pt:HasBoostBeenTriggered(id) end)
      end
      tn=tn+1
    else
      ttr=true
    end
  end
end
put('techs.choice_count',tn); put('techs.hidden_count',th); put('techs.truncated',ttr)
read('civics.current',function()
  local i=pc:GetProgressingCivic()
  if i==nil or i<0 then return 'NONE' end
  return GameInfo.Civics[i].CivicType
end)
local cn,ch,ctr=0,0,false
for row in GameInfo.Civics() do
  local id=row.Index
  local revealed=safe(function() return pc:IsCivicRevealed(id) end)
  if revealed==true or (revealed==nil and randomized==false) then knownCivic[id]=row.CivicType end
  if not knownCivic[id] then
    ch=ch+1
  elseif repeatable(row) or safe(function() return pc:HasCivic(id) end)~=true then
    if cn<192 then
      local k='civics.choice_list.'..cn..'.'
      local can=safe(function() return pc:CanProgress(id) end)
      put(k..'type',row.CivicType)
      if repeatable(row) then put(k..'repeatable',true) end
      put(k..'name',safe(function() return Locale.Lookup(row.Name) end))
      put(k..'can_progress',can==true)
      if can==true then
        read(k..'turns',function() return pc:GetTurnsToProgressCivic(id) end)
        read(k..'cost',function() return pc:GetCultureCost(id) end)
        read(k..'progress',function() return pc:GetCulturalProgress(id) end)
        read(k..'boosted',function() return pc:HasBoostBeenTriggered(id) end)
      end
      cn=cn+1
    else
      ctr=true
    end
  end
end
put('civics.choice_count',cn); put('civics.hidden_count',ch); put('civics.truncated',ctr)
-- Official TechTree.lua and CivicsTree.lua use these per-game UI nodes.
local function edges(key,nodes,defs,seen,field,links)
  local count=0
  if type(nodes)~='table' then put(key..'.tree_available',false);return end
  for _,node in ipairs(nodes) do
    local dest=safe(function()return seen[defs[node[field]].Index]end)
    if dest then
      for _,ref in ipairs(node[links] or {}) do
        local source=safe(function()return seen[defs[ref].Index]end)
        if source then
          count=count+1;local k=key..'.visible_edges.'..count..'.'
          put(k..'requires',source);put(k..'unlocks',dest)
        end
      end
    end
  end
  put(key..'.tree_available',true)
end
edges('techs',safe(function()return UITree.GetAvailableTechs()end),GameInfo.Technologies,knownTech,'Name','PrereqTechTypes')
edges('civics',safe(function()return UITree.GetAvailableCivics()end),GameInfo.Civics,knownCivic,'CivicType','PrereqCivicTypes')
'''


def _valid(spec, value):
    if spec["type"] == "integer":
        return type(value) is int and spec["minimum"] <= value <= spec["maximum"]
    if not isinstance(value, str) or len(value) > spec.get("maxLength", 240):
        return False
    if "pattern" in spec and not re.fullmatch(spec["pattern"], value):
        return False
    return "enum" not in spec or value in spec["enum"]


def _validate(name, args):
    schema = next((t["inputSchema"] for t in TOOLS if t["name"] == name), None)
    if not schema or not isinstance(args, dict) or not set(schema["required"]) <= args.keys():
        raise ValueError(f"{name}: 未知工具或缺少必要参数")
    for key, value in args.items():
        spec = schema["properties"].get(key)
        if not spec or not _valid(spec, value):
            raise ValueError(f"{name}: 无效参数 {key}")


def _wrap(out):
    out["source"] = "InGame"
    out["perspective"] = "player"
    return out


def _entries(section, limit=None):
    """Nested numeric dict from _parse -> ordered list."""
    rows = []
    for key, value in sorted((section or {}).items(), key=lambda kv: int(kv[0])):
        rows.append(dict(value))
        if limit is not None and len(rows) >= limit:
            break
    return rows


# --- tool implementations ---------------------------------------------------

def _history(api, args):
    limit = args.get("limit", 30)
    meta = {}

    def collect(s):
        turn = s["turn"]
        requested = args.get("since")
        if requested is None:
            since = max(0, turn - 40)
        else:
            if requested > turn:
                raise ValueError("since 不能晚于当前回合")
            since = requested
        clamped = turn - since > 200
        if clamped:
            since = turn - 200
        query = _DISASTERS.replace("__SINCE__", str(since)).replace("__LIMIT__", str(limit))
        row = _probe(api, s, query)
        row["since"] = since
        row["requested_since"] = requested
        row["window_clamped"] = clamped
        meta['ok'] = True
        return row

    out = _capture(api, collect)
    events = _entries(out.pop("events", None))
    events.sort(key=lambda e: (-e.get("turn", 0), e.get("random_event_index", 0)))
    out["events"] = events
    out["totals"] = out.get("totals", {})
    return _wrap(out)


def _tile_risk(api, args):
    hist = args.get("history_turns", 10)
    query = (_TILE_RISK.replace("__X__", str(args["x"])).replace("__Y__", str(args["y"]))
             .replace("__HIST__", str(hist)))

    def collect(s):
        row = _probe(api, s, query)
        row["history_turns"] = hist
        if row.get("status") == "visible":
            row["risk_flags"] = _flags(row)
            row["history"] = _entries(row.pop("history", None))
        return row

    return _wrap(_capture(api, collect))


def _flags(d):
    flags = []
    vol = d.get("volcano") or {}
    if vol.get("erupting") is True:
        flags.append("volcano_erupting")
    elif vol.get("active") is True:
        flags.append("volcano_active")
    storm = (d.get("storm") or {}).get("type_index")
    if isinstance(storm, int) and storm >= 0:
        flags.append("active_storm")
    drought = (d.get("drought") or {}).get("type_index")
    if isinstance(drought, int) and drought >= 0:
        flags.append("active_drought")
    low = d.get("coastal_lowland")
    if isinstance(low, int) and low >= 0:
        flags.append("coastal_lowland")
    if d.get("flooded") is True:
        flags.append("flooded_lowland")
    if d.get("submerged") is True:
        flags.append("submerged_lowland")
    if (d.get("current_event") or {}).get("present") is True:
        flags.append("current_turn_event")
    lost = d.get("history_fertility_lost")
    if isinstance(lost, (int, float)) and lost > 0:
        flags.append("fertility_lost_in_window")
    if d.get("improvement_pillaged") is True:
        flags.append("improvement_pillaged")
    return flags


def _repair_order(d):
    power = d.get("power") or {}
    under = (power.get("available") is True and power.get("fully_powered") is False
             and isinstance(power.get("required"), (int, float)) and power["required"] > 0)
    items = []
    for kind, key in (("district", "pillaged_districts"), ("building", "pillaged_buildings")):
        for it in _entries(d.get(key)):
            items.append({
                "kind": kind, "type": it.get("type"), "hash": it.get("hash"),
                "cost": it.get("cost"), "progress": it.get("progress"), "turns": it.get("turns"),
                "can_produce": it.get("can_produce"), "required_power": it.get("required_power"),
                "power_first": bool(under and it.get("power_source") is True),
            })

    def key(it):
        cost = it.get("cost") if isinstance(it.get("cost"), (int, float)) else float("inf")
        return (0 if it["power_first"] else 1, 0 if it["kind"] == "district" else 1, cost, it.get("type") or "")

    items.sort(key=key)
    current = (d.get("queue") or {}).get("current_hash")
    for i, it in enumerate(items, 1):
        it["rank"] = i
        it["in_progress"] = current is not None and it.get("hash") == current
    return {"rule": "启发式（非引擎优先级）：断电城市优先补发电建筑，其次区域，再建筑；同类按生产花费升序",
            "count": len(items), "items": items}


def _city_recovery(api, args):
    cid = args["city_id"]
    query = _CITY_RECOVERY.replace("__ID__", str(cid))

    def collect(s):
        row = _probe(api, s, query)
        if not row.get("found") or row.get("city_id") != cid:
            raise ValueError("未找到该本地城市，请使用完整 city_id")
        plan = _repair_order(row)
        row["repair_order"] = plan
        row["queue"]["is_repair"] = any(it["in_progress"] for it in plan["items"])
        power = row.get("power") or {}
        for group in ("free_sources", "temporary_sources", "required_sources", "generated_sources"):
            power[group] = _entries(power.get(group))
        for key in ("pillaged_districts", "pillaged_buildings", "pillaged_improvements"):
            row[key] = _entries(row.get(key))
        return row

    return _wrap(_capture(api, collect))


def _apoc(api, args):
    def collect(s):
        row = _probe(api, s, _APOC_ZOMBIES)
        ap = row.get("apocalypse")
        if isinstance(ap, dict):
            for key in ("trigger_units", "trigger_plots"):
                if isinstance(ap.get(key), dict):
                    ap[key] = _entries(ap.get(key))
        z = row.get("zombies")
        if isinstance(z, dict) and (row.get("modes") or {}).get("zombies") is True:
            z["unknown_fields"] = {
                "global_zombie_deaths": "未知：官方 Lua 脚本未使用可读 getter（引擎内部为游戏属性 GAME_NUMBER_OF_ZOMBIE_DEATHS）",
                "global_zombie_combat_strength": "未知：未找到可核实的 Lua getter",
            }
            z["visible"] = _entries(z.get("visible"))
            z["defense_improvements"] = _entries(z.get("defense_improvements"))
        return row

    return _wrap(_capture(api, collect))


def _dramatic(api, args):
    def collect(s):
        row = _probe(api, s, _DRAMATIC)
        era = row.get("era") or {}
        turn = row.get("current_turn")
        if isinstance(era.get("min_end_turn"), int) and isinstance(turn, int):
            era["turns_to_min_end"] = era["min_end_turn"] - turn
        score, dark_t, gold_t = era.get("era_score"), era.get("dark_age_threshold"), era.get("golden_age_threshold")
        projected = None
        dramatic = (row.get("modes") or {}).get("dramatic_ages") is True
        if dramatic and isinstance(score, (int, float)) and isinstance(gold_t, (int, float)):
            projected = "golden" if score >= gold_t else "dark"
        elif not dramatic and isinstance(score, (int, float)) and isinstance(dark_t, (int, float)):
            if score < dark_t:
                projected = "dark"
            elif isinstance(gold_t, (int, float)) and score >= gold_t:
                projected = "golden"
            else:
                projected = "normal"
        era["projected_age_if_era_ended_now"] = projected
        if "era" in row and isinstance(era.get("score_breakdown"), dict):
            era["score_breakdown"] = _entries(era.get("score_breakdown"))
        row["revolt_possible_at_next_age_change"] = (True if dramatic and projected == "dark"
                                                     else False if dramatic and projected in ("golden", "normal") else None)
        cities = []
        for cid, c in (row.get("cities") or {}).items():
            item = dict(c)
            item["city_id"] = int(cid)
            item["capital_exempt"] = c.get("is_capital") is True
            cities.append(item)
        candidates = [c for c in cities if not c["capital_exempt"]]

        def key(c):
            lpt, ttc, loy = c.get("loyalty_per_turn"), c.get("turns_to_conversion"), c.get("loyalty")
            return (lpt if isinstance(lpt, (int, float)) else float("inf"),
                    ttc if isinstance(ttc, (int, float)) else float("inf"),
                    loy if isinstance(loy, (int, float)) else float("inf"))
        candidates.sort(key=key)
        for i, c in enumerate(candidates, 1):
            c["risk_rank"] = i
        for c in cities:
            if c["capital_exempt"]:
                c["risk_rank"] = None
                c["risk_note"] = "首都：戏剧时代黑暗时代即时叛乱豁免（Civilopedia）"
        row["cities"] = cities
        row["city_risk"] = {
            "rule": "启发式排序：非首都城市按 GetLoyaltyPerTurn 升序，其次预计叛变回合、当前忠诚；不是引擎在时代切换时的实际挑选结果",
            "candidates": candidates,
        }
        return row

    return _wrap(_capture(api, collect))


def _research(api, args):
    def collect(s):
        row = _probe(api, s, _RESEARCH)
        for fam, can in (("techs", "can_research"), ("civics", "can_progress")):
            sec = row.get(fam) or {}
            choices = _entries(sec.pop("choice_list", None))
            for c in choices:
                c[can] = c.get(can) is True
            sec["choices"] = choices
            sec['visible_edges'] = _entries(sec.get('visible_edges')) if sec.get('tree_available') else None
            sec["available"] = [c.get("type") for c in choices if c.get(can)]
        return row

    return _wrap(_capture(api, collect))


def dispatch(name, args, api) -> dict:
    _validate(name, args)
    if name == "get_disaster_history":
        return _history(api, args)
    if name == "get_tile_risk":
        return _tile_risk(api, args)
    if name == "get_city_recovery":
        return _city_recovery(api, args)
    if name == "get_apocalypse_zombies_state":
        return _apoc(api, args)
    if name == "get_dramatic_ages_status":
        return _dramatic(api, args)
    if name == "get_research_choices":
        return _research(api, args)
    raise ValueError("未知工具")
