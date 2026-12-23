"""Read-only late-game lenses using the same snapshot checks as turn briefs."""
from .plus_api import tool
from .plus_observe import _capture, _probe

TOOLS=[
    tool('get_legal_actions','按完整单位 ID 查询引擎的无参数动作判定。需指定目标的动作仍要单独校验，不执行。',
         {'unit_id':{'type':'integer','minimum':0}},['unit_id']),
    tool('get_great_works','列出本国所有城市巨作建筑、槽型、作品索引、空槽及主题化状态。'),
    tool('get_climate_state','风云变幻气候面板：全球与本国排放、温升、灾害概率、海平面预计变化和燃料消耗。'),
    tool('get_space_race_details','风云变幻：本国和已遇主要文明的远征光年、速度及按当前速度的预计剩余回合。')]

# Base/UI/Panels/UnitPanel.lua:407–475,548–677,3870–3878
ACTIONS='''
local unit=nil
for _,u in player:GetUnits():Members() do if u:GetID()==__ID__ then unit=u;break end end
assert(unit,'unknown local unit ID')
put('x',unit:GetX());put('y',unit:GetY());put('moves',unit:GetMovesRemaining())
for row in GameInfo.UnitCommands() do
 if row.VisibleInUI then
  read('commands.'..row.CommandType,function()return UnitManager.CanStartCommand(unit,row.Hash,false,true)end)
 end
end
for row in GameInfo.UnitOperations() do
 read('operations.'..row.OperationType,function()return UnitManager.CanStartOperation(unit,row.Hash,nil,false,false)end)
end
'''

# Base/UI/GreatWorksOverview.lua:195–210,267
WORKS='''
local count=0
for _,city in player:GetCities():Members() do
 local b=city:GetBuildings()
 for row in GameInfo.Buildings() do
  local id=row.Index
  if b:HasBuilding(id) then
   local slots=safe(function()return b:GetNumGreatWorkSlots(id)end)
   if slots==nil then count=count+1 elseif slots>0 then
    local k='cities.'..city:GetID()..'.'..row.BuildingType..'.'
    put(k..'capacity',slots)
    read(k..'themed',function()return b:IsBuildingThemedCorrectly(id)end)
    for i=0,slots-1 do
     local h=k..'slots.'..i..'.'
     local work=safe(function()return b:GetGreatWorkInSlot(id,i)end)
     put(h..'index',work)
     read(h..'slot_type',function()return GameInfo.GreatWorkSlotTypes[b:GetGreatWorkSlotType(id,i)].GreatWorkSlotType end)
     if work and work>=0 then
      read(h..'work',function()return GameInfo.GreatWorks[b:GetGreatWorkTypeFromIndex(work)].GreatWorkType end)
     end
    end
   end
  end
 end
end
put('unknown_buildings',count)
'''

# Expansion2/UI/Additions/ClimateScreen.lua:398–447,765–771
CLIMATE='''
put('available',GameClimate~=nil)
for _,metric in ipairs({'TotalCO2Footprint','TemperatureChange','DeforestationType','StormPercentChance',
 'FloodPercentChance','EruptionPercentChance','DroughtPercentChance','NextIceLossTurns',
 'TilesFlooded','TilesSubmerged','NextSeaLevelRiseTurns','ClimateChangeLevel'}) do
 read(metric,function()return GameClimate['Get'..metric]()end)
end
read('my_CO2',function()return GameClimate.GetPlayerCO2Footprint(me,false)end)
for _,key in ipairs({'RESOURCE_COAL','RESOURCE_OIL','RESOURCE_URANIUM'}) do
 read('last_turn_consumption.'..key,function()return GameClimate.GetPlayerRawResourceConsumption(me,GameInfo.Resources[key].Index,true)end)
end
'''

# Expansion2/UI/Replacements/WorldRankings_Expansion2.lua:587–597
SPACE='''
for i=0,62 do
 local other=Players[i]
 if other and other:IsAlive() and other:IsMajor() and (i==me or safe(function()return player:GetDiplomacy():HasMet(i)end)) then
  local k='players.'..i..'.';local st=other:GetStats()
  local n=safe(function()return st:GetScienceVictoryPoints()end)
  local v=safe(function()return st:GetScienceVictoryPointsPerTurn()end)
  local goal=safe(function()return st:GetScienceVictoryPointsTotalNeeded()end)
  put(k..'points',n);put(k..'speed',v);put(k..'needed',goal)
  read(k..'eta_if_unchanged',function()
   if goal>0 and v>0 then return math.max(0,math.ceil((goal-n)/v)) end
  end)
 end
end
'''
QUERIES={'get_legal_actions':ACTIONS,'get_great_works':WORKS,'get_climate_state':CLIMATE,'get_space_race_details':SPACE}


def dispatch(name,args,api):
    query=QUERIES[name]
    if name=='get_legal_actions':
        uid=args['unit_id']
        if type(uid) is not int or not 0<=uid<=2147483647: raise ValueError('invalid unit ID')
        query=query.replace('__ID__',str(uid))
    def collect(s):
        data=_probe(api,s,query)
        if name=='get_legal_actions':
            data['unit_id']=uid
            data['candidates']=[k for group in ('commands','operations') for k,v in data.get(group,{}).items() if v is True]
            data['target_validated']=False
        return {'source':'InGame','data':data}
    return _capture(api,collect)
