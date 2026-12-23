"""Choices from the official city production and WorldInput target APIs."""
from .plus_api import tool
from .plus_observe import _capture, _probe

ID={'type':'integer','minimum':0,'maximum':2147483647}
TOOLS=[
    tool('get_mode_city_options','本城可生产的英雄探索、召唤、公司产品、控制僵尸等项目；区域金币/信仰购买报价、区域 ID 和引擎允许射击的可见敌军格。购买位置须另作预检。',{'city_id':ID},['city_id']),
    tool('get_hero_targets','查询本地英雄单位的实际可用指令及目标（贝奥武夫、亚瑟、希波吕忒、辛巴达等）；仅当前可见格。',{'unit_id':ID},['unit_id'])]

CITY=r'''
local c=nil
for _,v in player:GetCities():Members() do if v:GetID()==id and v:GetOwner()==me then c=v end end
put('found',c~=nil)
if not c then return end
local q=c:GetBuildQueue()
local n,unknown=0,0
for row in GameInfo.Projects() do
  local t=row.ProjectType
  if t=='PROJECT_DISCOVER_NEXT_HERO' or t:find('^PROJECT_CREATE_HERO_') or t:find('^PROJECT_CREATE_CORPORATION_PRODUCT_') or t:find('^PROJECT_CONVERT_ZOMBIES_') then
    local ok=safe(function() return q:CanProduce(row.Hash,true) end)
    if ok==nil then unknown=unknown+1 end
    if ok==true then
      n=n+1;local k='projects.'..n..'.'
      put(k..'item',t);put(k..'city_id',id)
      read(k..'label',function()return Locale.Lookup(row.Name)end)
      read(k..'turns',function()return q:GetTurnsLeft(row.Hash)end)
    end
  end
end
put('unknown_project_checks',unknown)
local priced=pcall(function()
  for row in GameInfo.Districts() do
    if row.RequiresPlacement and not q:HasBeenPlaced(row.Hash) then
      for _,key in ipairs({'YIELD_GOLD','YIELD_FAITH'}) do
        local y=GameInfo.Yields[key].Index
        local args={[CityCommandTypes.PARAM_DISTRICT_TYPE]=row.Hash,[CityCommandTypes.PARAM_YIELD_TYPE]=y}
        if CityManager.CanStartCommand(c,CityCommandTypes.PURCHASE,true,args,false) then
          local k='purchases.'..row.Index..'_'..key..'.'
          local fund=key=='YIELD_GOLD' and player:GetTreasury() or player:GetReligion()
          put(k..'district',row.DistrictType);put(k..'yield_type',key);put(k..'city_id',id)
          read(k..'cost',function()return c:GetGold():GetPurchaseCost(y,row.Hash)end)
          read(k..'affordable',function()return fund:CanAfford(id,row.Hash)end)
          read(k..'can_start',function()return CityManager.CanStartCommand(c,CityCommandTypes.PURCHASE,false,args,true)end)
        end
      end
    end
  end
end)
put('purchase_list_known',priced)
local vis=PlayersVisibility[me]
local function district(d)
    local k='districts.'..d:GetID()..'.'
    put(k..'x',d:GetX());put(k..'y',d:GetY());put(k..'district_id',d:GetID())
    read(k..'type',function()return GameInfo.Districts[d:GetType()].DistrictType end)
    local can=safe(function()return CityManager.CanStartCommand(d,CityCommandTypes.RANGE_ATTACK) end)
    put(k..'can_fire',can)
    if can~=true then return end
    local ok=pcall(function()
      local r=CityManager.GetCommandTargets(d,CityCommandTypes.RANGE_ATTACK,{})
      for i,idx in ipairs(r[CityCommandResults.PLOTS] or {}) do
        if r[CityCommandResults.MODIFIERS][i]==CityCommandResults.MODIFIER_IS_TARGET then
          local plot=Map.GetPlotByIndex(idx);local x,y=plot:GetX(),plot:GetY()
          if vis:IsVisible(x,y)==true then
            for _,u in pairs(Units.GetUnitsInPlotLayerID(x,y,MapLayers.ANY) or {}) do
              if vis:IsUnitVisible(u)==true and u:GetOwner()~=me and (u:GetOwner()==63 or player:GetDiplomacy():IsAtWarWith(u:GetOwner())==true) then
                local p={[UnitOperationTypes.PARAM_X]=x,[UnitOperationTypes.PARAM_Y]=y}
                if CityManager.CanStartCommand(d,CityCommandTypes.RANGE_ATTACK,p)==true then
                  local f=k..'targets.'..idx..'.';put(f..'city_id',id);put(f..'district_id',d:GetID());put(f..'x',x);put(f..'y',y)
                  local e=k..'target_evidence.'..idx..'.'
                  put(e..'visible_unit_id',u:GetID());put(e..'owner',u:GetOwner())
                  read(e..'hp',function()return u:GetMaxDamage()-u:GetDamage()end)
                end
                break
              end
            end
          end
        end
      end
    end)
    put(k..'targets_known',ok)
end
local known=pcall(function()
  for _,d in player:GetDistricts():Members() do
    local parent=d:GetCity();if parent and parent:GetID()==id then district(d) end
  end
end)
put('district_list_known',known)
'''

HERO=r'''
local u=nil
for _,v in player:GetUnits():Members() do if v:GetID()==id and v:GetOwner()==me then u=v end end
local hero=safe(function()return GameInfo.HeroClasses[u:GetHeroClassType()]end)
put('found',hero~=nil)
if not hero then return end
put('hero_class',hero.HeroClassType)
for rel in GameInfo.HeroClassUnitCommands() do
 if rel.HeroClassType==hero.HeroClassType then
  local cmd=GameInfo.UnitCommands[rel.UnitCommandType]
  if cmd and cmd.Hash then
   local action=rel.UnitCommandType:gsub('^UNITCOMMAND_',''):lower()
   local k='commands.'..action..'.';put(k..'action',action);put(k..'unit_id',id)
   if not cmd.InterfaceMode or cmd.InterfaceMode=='' then
     read(k..'can_start',function()return UnitManager.CanStartCommand(u,cmd.Hash,false,true)end)
   else
     local count=0
     local known=pcall(function()
       local r=UnitManager.GetCommandTargets(u,cmd.Hash)
       for _,idx in ipairs(r[CityCommandResults.PLOTS] or {}) do
         local p=Map.GetPlotByIndex(idx);local x,y=p:GetX(),p:GetY()
         if PlayersVisibility[me]:IsVisible(x,y) and UnitManager.CanStartCommand(u,cmd.Hash,{[UnitCommandTypes.PARAM_X]=x,[UnitCommandTypes.PARAM_Y]=y}) then
           local f=k..'targets.'..idx..'.';put(f..'unit_id',id);put(f..'target_x',x);put(f..'target_y',y);count=count+1
         end
       end
     end)
     put(k..'targets_known',known);if known then put(k..'can_start',count>0) end
   end
  end
 end
end
'''

def dispatch(name,args,api):
    key,body={'get_mode_city_options':('city_id',CITY),'get_hero_targets':('unit_id',HERO)}[name]
    if set(args)!={key} or type(args[key]) is not int or not 0<=args[key]<=2147483647:
        raise ValueError('需要本地完整 '+key)
    def collect(s):
        row=_probe(api,s,'local id='+str(args[key])+'\n'+body)
        if row.get('found') is not True:raise ValueError('未找到本地城市或英雄单位')
        row[key]=args[key]
        if key=='city_id':
            row['projects']=list(row.get('projects',{}).values())
            row['districts']=list(row.get('districts',{}).values())
            row['purchases']=list(row.get('purchases',{}).values())
            row['actions']={'projects':'queue_append (city_id,item)','districts':'district_strike (city_id,district_id,x,y)',
                            'purchases':'purchase_district (city_id,district,yield_type,x,y)'}
        else:
            row['commands']=list(row.get('commands',{}).values())
        return row
    return _capture(api,collect)
