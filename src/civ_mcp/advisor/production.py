"""只读城市生产顾问：``advisor_city``（civ6-plus advisor.production）。

只读取 *本地玩家自己* 的 InGame 城市与 *当前可见* 地块（``_capture`` + ``_probe``），
不发送任何游戏指令、不写队列、不落盘、不读取未遇对手或迷雾内的单位。

输出 = 读数证据 + 按证据评分的具体生产候选 + 短中期取舍 + 退出条件 + 未知降级。
所有评分都是可解释的启发式排序，**只是建议，不是操作**，也不是引擎预测。
"""
import math as _math

from civ_mcp.lua.cities import _BUILD_ELIGIBILITY
from civ_mcp.plus.plus_api import tool
from civ_mcp.plus.plus_observe import _capture, _probe

__all__ = ["TOOLS", "dispatch"]

_FOCUS = ("auto", "science", "culture", "domination", "religion", "diplomacy", "score")
_MAX_TOP = 24
_SUMMARY_TOP = 6
_RADIUS = 3

TOOLS = [tool(
    "advisor_city",
    "只读城市生产顾问（InGame）：读取本地城市的粮食、住房、宜居度、忠诚度、供电与生产队列，"
    "按原版/本地城市生产工具同源的引擎 API 枚举合法可生产项目（含特色替换），区分能造、待选址与可修复；"
    "可选按 focus 给出带证据的中文生产候选排序、短中期取舍与退出条件。"
    "危险状态默认自读当前可见 {r} 格内敌军，也可用 danger 明确输入。"
    "仅为建议，不是操作：不修改队列、不发送任何游戏命令；读不到的数据显式标未知并降级。".format(r=_RADIUS),
    {"city_id": {"type": "integer", "minimum": 0, "maximum": 2147483647,
                 "description": "本地城市的完整 city_id（来自本地玩家自己的城市列表，不取模）。"},
     "focus": {"type": "string", "enum": list(_FOCUS), "default": "auto",
               "description": "排序焦点：auto/science/culture/domination/religion/diplomacy/score。"},
     "danger": {"type": "boolean",
                "description": "明确输入是否处于危险状态；省略时自读当前可见 3 格内敌军。"}},
    ["city_id"],
)]
# 模块只导出 TOOLS 与 dispatch；构造完成后不保留 tool 这个公开名字。
del tool


# ---------------------------------------------------------------------------
# 1) Lua 探针（只读；InGame；本地城市 + 当前可见格）
# ---------------------------------------------------------------------------

_QUERY = _BUILD_ELIGIBILITY + r'''
local c=nil
for _,v in player:GetCities():Members() do
  if v~=nil and v:GetID()==__CITY_ID__ and v:GetOwner()==me then c=v; break end
end
put("found", c~=nil)
if not c then return end
put("city_id", c:GetID())
read("name", function() return Locale.Lookup(c:GetName()) end)
read("population", function() return c:GetPopulation() end)
put("is_capital", safe(function() return c:IsCapital() end))
local cx,cy=c:GetX(),c:GetY()
put("x",cx); put("y",cy)

-- 每回合产出（YIELD_* 索引来自 GameInfo.Yields）
for _,yn in ipairs({"FOOD","PRODUCTION","GOLD","SCIENCE","CULTURE","FAITH"}) do
  local ok,id=pcall(function() return GameInfo.Yields["YIELD_"..yn].Index end)
  if ok and id~=nil then
    read("yields."..string.lower(yn), function() return c:GetYield(id) end)
  end
end

-- 粮食 / 住房 / 宜居度：与本地 inspect_city 同源的 CityGrowth getter
local g=safe(function() return c:GetGrowth() end)
put("growth_available", g~=nil)
if g~=nil then
  for _,name in ipairs({"Food","FoodSurplus","GrowthThreshold","TurnsUntilGrowth",
    "Housing","HousingFromWater","HousingFromBuildings","HousingFromImprovements","HousingFromDistricts","HousingFromCivics",
    "Amenities","AmenitiesNeeded","AmenitiesFromLuxuries","AmenitiesFromEntertainment","AmenitiesFromReligion","AmenitiesFromCivics","AmenitiesFromDistricts","AmenitiesFromImprovements"}) do
    read("growth."..name, function() return g["Get"..name](g) end)
  end
end

-- 忠诚度
local ci=safe(function() return c:GetCulturalIdentity() end)
put("loyalty.available", ci~=nil)
if ci~=nil then
  read("loyalty.value", function() return ci:GetLoyalty() end)
  read("loyalty.max", function() return ci:GetMaxLoyalty() end)
  read("loyalty.per_turn", function() return ci:GetLoyaltyPerTurn() end)
  read("loyalty.turns_to_conversion", function() return ci:GetTurnsToConversion() end)
end

-- 供电
local pw=safe(function() return c:GetPower() end)
put("power.available", pw~=nil)
if pw~=nil then
  read("power.required", function() return pw:GetRequiredPower() end)
  read("power.free", function() return pw:GetFreePower() end)
  read("power.temporary", function() return pw:GetTemporaryPower() end)
  read("power.fully_powered", function() return pw:IsFullyPowered() end)
end

-- 生产队列（只读；不修改、不弹出任何条目）
local bq=safe(function() return c:GetBuildQueue() end)
put("production_available", bq~=nil)
local q=safe(function() return bq and bq end)
put("queue.available", q~=nil)
if q~=nil then
  local size=safe(function() return q:GetSize() end)
  put("queue.size", size)
  read("queue.current_hash", function() return q:GetCurrentProductionTypeHash() end)
  if type(size)=="number" and size>0 then
    read("queue.turns_left", function() return q:GetTurnsLeft() end)
    local n=size
    if n>12 then n=12 end
    for i=0,n-1 do
      local e=safe(function() return q:GetAt(i) end)
      local k="queue.items."..(i+1).."."
      put(k.."index", i)
      local kind,item=nil,nil
      if e~=nil then
        local ut=safe(function() return e.UnitType end)
        local bt=safe(function() return e.BuildingType end)
        local dt=safe(function() return e.DistrictType end)
        local pt=safe(function() return e.ProjectType end)
        if ut~=nil then kind="unit"; item=tostring(ut)
        elseif bt~=nil then kind="building"; item=tostring(bt)
        elseif dt~=nil then kind="district"; item=tostring(dt)
        elseif pt~=nil then kind="project"; item=tostring(pt) end
      end
      put(k.."known", kind~=nil and item~=nil)
      put(k.."kind", kind)
      put(k.."item", item)
    end
  end
end

-- 引擎侧“特色替换”映射。真实表列名（官方 schema / 本项目 advisor.districts 同源）：
--   UnitReplaces(CivUniqueUnitType, ReplacesUnitType)
--   BuildingReplaces(CivUniqueBuildingType, ReplacesBuildingType)
--   DistrictReplaces(CivUniqueDistrictType, ReplacesDistrictType)
-- 表不存在或字段缺失时保持为空，不影响主流程。
local unitRepl={}
pcall(function()
  for row in GameInfo.UnitReplaces() do
    if row.CivUniqueUnitType~=nil and row.ReplacesUnitType~=nil then unitRepl[row.CivUniqueUnitType]=row.ReplacesUnitType end
  end
end)
local bldgRepl={}
pcall(function()
  for row in GameInfo.BuildingReplaces() do
    if row.CivUniqueBuildingType~=nil and row.ReplacesBuildingType~=nil then bldgRepl[row.CivUniqueBuildingType]=row.ReplacesBuildingType end
  end
end)
local distRepl={}
pcall(function()
  for row in GameInfo.DistrictReplaces() do
    if row.CivUniqueDistrictType~=nil and row.ReplacesDistrictType~=nil then distRepl[row.CivUniqueDistrictType]=row.ReplacesDistrictType end
  end
end)

local MAXI=80
local utrunc,btrunc,dtrunc,ptrunc=false,false,false,false

local function read_cost_turns(row)
  local cost=safe(function() return row.Cost end)
  if bq~=nil then
    local okc,v=pcall(function() return bq:GetProductionCost(row.Hash) end)
    if okc and type(v)=="number" and v>0 then cost=math.floor(v) end
  end
  local turns=nil
  if bq~=nil then
    local okt,t=pcall(function() return bq:GetTurnsLeft(row.Hash) end)
    if okt and type(t)=="number" and t>=0 then turns=t end
  end
  return cost,turns
end

-- 只认 CityOperationResults.PLOTS 的 plot id 列表，并用本地可见性逐个校验：
-- 读不到结果键/可见性接口 → "unavailable"（未知，不当作 0 也不当作可用）。
local function target_count(hash,param_key,wonder)
  local chk={}
  chk[param_key]=hash
  local ok,targets=pcall(function() return CityManager.GetOperationTargets(c,CityOperationTypes.BUILD,chk) end)
  if not ok or type(targets)~="table" then return 0,"unavailable" end
  local ok_lots,lots=pcall(function() return targets[CityOperationResults.PLOTS] end)
  if not ok_lots or type(lots)~="table" then return 0,"unavailable" end
  local vis=safe(function() return PlayersVisibility[me] end)
  if vis==nil then return 0,"unavailable" end
  local n,seen=0,{}
  for _,pid in ipairs(lots) do
    if type(pid)=="number" and not seen[pid] then
      seen[pid]=true
      local plot=safe(function() return Map.GetPlotByIndex(pid) end)
      if plot~=nil then
        local px=safe(function() return plot:GetX() end)
        local py=safe(function() return plot:GetY() end)
        if px~=nil and py~=nil then
          local visible=safe(function() return vis:IsVisible(px,py) end)
          if visible==true then
            local valid=true
            if wonder and plot.CanHaveWonder then
              valid=safe(function() return plot:CanHaveWonder(wonder.Index,me,c:GetID()) end)
              if valid==nil then return 0,"unavailable" end
            end
            if valid and wonder then
              local site={[param_key]=hash,[CityOperationTypes.PARAM_X]=px,[CityOperationTypes.PARAM_Y]=py}
              if CityOperationTypes.PARAM_INSERT_MODE then site[CityOperationTypes.PARAM_INSERT_MODE]=CityOperationTypes.VALUE_EXCLUSIVE end
              valid=safe(function() return CityManager.CanStartOperation(c,CityOperationTypes.BUILD,site,true) end)
              if valid==nil then return 0,"unavailable" end
            end
            if valid==true then n=n+1 end
          end
        end
      end
    end
  end
  return n,"ok"
end

-- 合法可生产项目：与本地 get_city_production 同源的真实引擎 API
--   每项均需通过列表和可排产检查；单位/建筑另核 BUILD，区域/奇观另查选址。
local function eligible(row,isUnit)
  local ok,listed,ready=pcall(buildEligibility,bq,row,isUnit)
  return ok and listed and ready
end
local un=0
if bq~=nil then
  for row in GameInfo.Units() do
    local h=row.Hash
    if eligible(row,true) then
      local chk={}
      chk[CityOperationTypes.PARAM_UNIT_TYPE]=h
      if CityOperationTypes.PARAM_INSERT_MODE then chk[CityOperationTypes.PARAM_INSERT_MODE]=CityOperationTypes.VALUE_EXCLUSIVE end
      local ok2,start=pcall(function() return CityManager.CanStartOperation(c,CityOperationTypes.BUILD,chk,true) end)
      if ok2 and start==true then
        if un<MAXI then
          un=un+1
          local k="producible.units."..un.."."
          put(k.."item",row.UnitType)
          read(k.."name",function() return Locale.Lookup(row.Name) end)
          local cost,turns=read_cost_turns(row)
          put(k.."cost",cost); put(k.."turns",turns)
          read(k.."formation",function() return row.FormationClass end)
          read(k.."religious_strength",function() return row.ReligiousStrength end)
          local rep=row.Replaces
          if rep==nil then rep=unitRepl[row.UnitType] end
          put(k.."replaces",rep)
          put(k.."unique_replacement", rep~=nil)
        else utrunc=true end
      end
    end
  end
end

local bn=0
if bq~=nil then
  for row in GameInfo.Buildings() do
    local h=row.Hash
    if eligible(row,false) then
      local chk={}
      chk[CityOperationTypes.PARAM_BUILDING_TYPE]=h
      local ok2,start=pcall(function() return CityManager.CanStartOperation(c,CityOperationTypes.BUILD,chk,true) end)
      if ok2 and start==true then
        if bn<MAXI then
          bn=bn+1
          local k="producible.buildings."..bn.."."
          put(k.."item",row.BuildingType)
          read(k.."name",function() return Locale.Lookup(row.Name) end)
          local cost,turns=read_cost_turns(row)
          put(k.."cost",cost); put(k.."turns",turns)
          local wonder=safe(function() return row.IsWonder==true end)
          put(k.."is_wonder", wonder==true)
          read(k.."prereq_district",function() return row.PrereqDistrict end)
          local rep=row.Replaces
          if rep==nil then rep=bldgRepl[row.BuildingType] end
          put(k.."replaces",rep)
          put(k.."unique_replacement", rep~=nil)
          if wonder==true then
            local n,st=target_count(h,CityOperationTypes.PARAM_BUILDING_TYPE,row)
            if st=="ok" then put(k.."placement_check","ok"); put(k.."available_tiles",n)
            else put(k.."placement_check","unavailable") end
          end
        else btrunc=true end
      end
    end
  end
end

local dn=0
if bq~=nil then
  for row in GameInfo.Districts() do
    local h=row.Hash
    if eligible(row,false) then
      local placed=safe(function() return bq:HasBeenPlaced(h) end)
      if placed~=true then
        if dn<MAXI then
          dn=dn+1
          local k="producible.districts."..dn.."."
          put(k.."item",row.DistrictType)
          read(k.."name",function() return Locale.Lookup(row.Name) end)
          local cost,turns=read_cost_turns(row)
          put(k.."cost",cost); put(k.."turns",turns)
          read(k.."requires_placement",function() return row.RequiresPlacement==true end)
          local rep=row.Replaces
          if rep==nil then rep=distRepl[row.DistrictType] end
          put(k.."replaces",rep)
          put(k.."unique_replacement", rep~=nil)
          local n,st=target_count(h,CityOperationTypes.PARAM_DISTRICT_TYPE)
          if st=="ok" then put(k.."placement_check","ok"); put(k.."available_tiles",n)
          else put(k.."placement_check","unavailable") end
        else dtrunc=true end
      end
    end
  end
end

local pn=0
if bq~=nil then
  for row in GameInfo.Projects() do
    local h=row.Hash
    if eligible(row,false) then
      if pn<MAXI then
        pn=pn+1
        local k="producible.projects."..pn.."."
        put(k.."item",row.ProjectType)
        read(k.."name",function() return Locale.Lookup(row.Name) end)
        local cost,turns=read_cost_turns(row)
        put(k.."cost",cost); put(k.."turns",turns)
        local rep=safe(function() return row.Replaces end)
        put(k.."replaces",rep)
        put(k.."unique_replacement", rep~=nil)
      else ptrunc=true end
    end
  end
end
put("producible.truncated", (utrunc or btrunc or dtrunc or ptrunc)==true)

-- 可修复（受损）的区域与建筑：IsPillaged + CanStartOperation(BUILD) 通过
local rn=0
for _,d in c:GetDistricts():Members() do
  local pill=safe(function() return d:IsPillaged() end)
  if pill==true and rn<MAXI then
    local ti=safe(function() return d:GetType() end)
    local row=nil
    if ti~=nil then row=safe(function() return GameInfo.Districts[ti] end) end
    if row~=nil and row.DistrictType~="DISTRICT_CITY_CENTER" then
      local dx,dy=d:GetX(),d:GetY()
      local chk={}
      chk[CityOperationTypes.PARAM_DISTRICT_TYPE]=row.Hash
      chk[CityOperationTypes.PARAM_X]=dx
      chk[CityOperationTypes.PARAM_Y]=dy
      local ok,can=pcall(function() return CityManager.CanStartOperation(c,CityOperationTypes.BUILD,chk,true) end)
      if ok and can==true then
        rn=rn+1
        local k="repairs."..rn.."."
        put(k.."kind","district")
        put(k.."item",row.DistrictType)
        read(k.."name",function() return Locale.Lookup(row.Name) end)
        local cost,turns=read_cost_turns(row)
        put(k.."cost",cost); put(k.."turns",turns)
        put(k.."x",dx); put(k.."y",dy)
        local rep=row.Replaces
        if rep==nil then rep=distRepl[row.DistrictType] end
        put(k.."replaces",rep)
      end
    end
  end
end
local pb=safe(function() return c:GetBuildings() end)
if pb~=nil then
  for row in GameInfo.Buildings() do
    local built=safe(function() return pb:HasBuilding(row.Index) end)
    if built==true then
      local pill=safe(function() return pb:IsPillaged(row.Index) end)
      if pill==true and rn<MAXI then
        local chk={}
        chk[CityOperationTypes.PARAM_BUILDING_TYPE]=row.Hash
        local ok,can=pcall(function() return CityManager.CanStartOperation(c,CityOperationTypes.BUILD,chk,true) end)
        if ok and can==true then
          rn=rn+1
          local k="repairs."..rn.."."
          put(k.."kind","building")
          put(k.."item",row.BuildingType)
          read(k.."name",function() return Locale.Lookup(row.Name) end)
          local cost,turns=read_cost_turns(row)
          put(k.."cost",cost); put(k.."turns",turns)
          read(k.."prereq_district",function() return row.PrereqDistrict end)
          local rep=row.Replaces
          if rep==nil then rep=bldgRepl[row.BuildingType] end
          put(k.."replaces",rep)
        end
      end
    end
  end
end
put("repairs_truncated", rn>=MAXI)

-- 商队路线容量（与本地生产工具一致：达到上限时引擎会静默拒绝）
local trade=safe(function() return player:GetTrade() end)
if trade~=nil then
  read("trader_cap",function() return trade:GetOutgoingRouteCapacity() end)
end
local traders=0
for _,u in player:GetUnits():Members() do
  local ut=safe(function() return GameInfo.Units[u:GetType()] end)
  if ut~=nil and ut.UnitType=="UNIT_TRADER" then traders=traders+1 end
end
put("trader_count",traders)

-- 敌情：只扫描当前可见（PlayersVisibility[me]:IsVisible）的城市周围 __RADIUS__ 格。
-- 真实 API：Units.GetUnitsInPlotLayerID(px, py, MapLayers.ANY) + vis:IsUnitVisible(other)==true。
-- * 可见性/单位可见性/单位枚举接口缺失 → visibility_available=false → 敌情未知（不推断安全）。
-- * 对枚举到的每个单位先做 IsUnitVisible 检查；只有明确 ==true 才读取其归属/类型，绝不读取隐藏单位的字段。
-- * 任一可见格或单位无法确认（接口报错、返回非 true）→ scan_complete=false → 未确认敌军的结论降级为未知。
-- 不读取迷雾内单位，也不访问其他玩家的城市/单位列表。
local vis=safe(function() return PlayersVisibility[me] end)
local vis_ok = vis~=nil
  and safe(function() return type(vis.IsVisible)=="function" end)==true
  and safe(function() return type(vis.IsUnitVisible)=="function" end)==true
  and safe(function() return Units~=nil and type(Units.GetUnitsInPlotLayerID)=="function" end)==true
  and safe(function() return MapLayers~=nil and MapLayers.ANY~=nil end)==true
put("danger.radius", __RADIUS__)
local enemies=0
local checked=0
local scan_complete=vis_ok
if vis_ok then
  local center_visible=safe(function() return vis:IsVisible(cx,cy) end)
  if center_visible==nil then vis_ok=false; scan_complete=false end
end
put("danger.visibility_available", vis_ok)
if vis_ok then
  local diplo=safe(function() return player:GetDiplomacy() end)
  local function at_war(owner)
    if owner==63 then return true end
    if diplo==nil then return nil end
    return safe(function() return diplo:IsAtWarWith(owner) end)
  end
  for dx=-(__RADIUS__),__RADIUS__ do
    for dy=-(__RADIUS__),__RADIUS__ do
      local px,py=cx+dx,cy+dy
      local plot=safe(function() return Map.GetPlot(px,py) end)
      if plot~=nil then
        local dist=safe(function() return Map.GetPlotDistance(cx,cy,px,py) end)
        if dist~=nil and dist<=__RADIUS__ then
          local visible=safe(function() return vis:IsVisible(px,py) end)
          if visible==true then
            checked=checked+1
            local ok_units,list=pcall(function() return Units.GetUnitsInPlotLayerID(px,py,MapLayers.ANY) end)
            if ok_units and (list==nil or type(list)=="table") then
              for _,other in pairs(list or {}) do
                if enemies<24 then
                  local uv=safe(function() return vis:IsUnitVisible(other) end)
                  if uv==true then
                    local owner=safe(function() return other:GetOwner() end)
                    if owner~=nil and owner~=me then
                      local war=at_war(owner)
                      if war==true then
                        enemies=enemies+1
                        local k="danger.units."..enemies.."."
                        local ut=safe(function() return other:GetType() end)
                        local ui=nil
                        if ut~=nil then ui=safe(function() return GameInfo.Units[ut] end) end
                        put(k.."type",(ui and ui.UnitType) or nil)
                        read(k.."name",function() return Locale.Lookup(ui.Name) end)
                        read(k.."formation",function() return ui.FormationClass end)
                        put(k.."owner",owner)
                        read(k.."x",function() return other:GetX() end)
                        read(k.."y",function() return other:GetY() end)
                        put(k.."distance",dist)
                        read(k.."hp",function() return other:GetMaxDamage()-other:GetDamage() end)
                        read(k.."max_hp",function() return other:GetMaxDamage() end)
                      elseif war==nil then
                        scan_complete=false
                      end
                    end
                  else
                    scan_complete=false
                  end
                end
              end
            else
              scan_complete=false
            end
          elseif visible==nil then
            scan_complete=false
          end
        end
      end
    end
  end
end
put("danger.scan_complete", scan_complete)
put("danger.checked_plots", checked)
put("danger.count", enemies)
'''


# ---------------------------------------------------------------------------
# 2) 小工具
# ---------------------------------------------------------------------------

def _num(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value if _math.isfinite(value) else None


def _fmt(value, nd=1):
    v = _num(value)
    if v is None:
        return "未知"
    if isinstance(v, float):
        v = round(v, nd)
    if abs(v - round(v)) < 1e-9:
        return str(int(round(v)))
    return f"{v:.{nd}f}".rstrip("0").rstrip(".")


def _sign(value):
    v = _num(value)
    if v is None:
        return "未知"
    return ("+" if v > 0 else "") + _fmt(v)


def _as_dict(node):
    return node if isinstance(node, dict) else {}


def _values(node):
    if not isinstance(node, dict) or not node:
        return []
    if any(not (isinstance(k, str) and k.isdigit()) for k in node):
        return []
    return [node[k] for k in sorted(node, key=int)]


def _rows(node):
    return [v for v in _values(node) if isinstance(v, dict)]


def _text(value):
    return value if isinstance(value, str) and value else None


# ---------------------------------------------------------------------------
# 3) 分类与评分（可解释启发式）
# ---------------------------------------------------------------------------

_CATEGORY_LABELS = {
    "growth": "粮食/住房", "amenity": "宜居/稳定", "science": "科技", "culture": "文化",
    "faith": "信仰/宗教", "gold": "金币/贸易", "production": "产能/工业", "infra": "基础设施",
    "expansion": "扩张", "diplomacy": "外交", "military": "军事", "defense": "城防",
    "wonder": "奇观", "generic": "通用",
}

_PROFILE_LABELS = {
    "balanced": "稳健发展（生存→增长→产能→设施）", "defense": "防御优先",
    "domination": "征服/军事", "science": "科技领先", "culture": "文化领先",
    "religion": "宗教发展", "diplomacy": "外交/贸易", "score": "分数/综合",
}

_FOCUS_LABELS = {"auto": "自动判断", "science": "科技", "culture": "文化", "domination": "征服/军事",
                 "religion": "宗教", "diplomacy": "外交", "score": "分数/综合"}

_WEIGHTS = {
    "balanced": {"growth": 6, "amenity": 5, "science": 5, "culture": 4, "faith": 3, "gold": 4,
                 "production": 5, "infra": 5, "expansion": 3, "diplomacy": 2, "military": 4,
                 "defense": 3, "wonder": 3, "generic": 2},
    "defense": {"growth": 3, "amenity": 2, "science": 2, "culture": 1, "faith": 1, "gold": 3,
                "production": 4, "infra": 2, "expansion": 0, "diplomacy": 1, "military": 10,
                "defense": 10, "wonder": 0, "generic": 1},
    "domination": {"growth": 3, "amenity": 2, "science": 4, "culture": 2, "faith": 1, "gold": 5,
                   "production": 6, "infra": 3, "expansion": 2, "diplomacy": 2, "military": 10,
                   "defense": 6, "wonder": 1, "generic": 1},
    "science": {"growth": 6, "amenity": 4, "science": 10, "culture": 3, "faith": 2, "gold": 4,
                "production": 6, "infra": 3, "expansion": 2, "diplomacy": 2, "military": 2,
                "defense": 1, "wonder": 3, "generic": 1},
    "culture": {"growth": 5, "amenity": 5, "science": 4, "culture": 10, "faith": 3, "gold": 4,
                "production": 4, "infra": 3, "expansion": 3, "diplomacy": 2, "military": 2,
                "defense": 1, "wonder": 3, "generic": 1},
    "religion": {"growth": 4, "amenity": 4, "science": 3, "culture": 3, "faith": 10, "gold": 3,
                 "production": 3, "infra": 2, "expansion": 2, "diplomacy": 3, "military": 2,
                 "defense": 1, "wonder": 3, "generic": 1},
    "diplomacy": {"growth": 4, "amenity": 3, "science": 4, "culture": 4, "faith": 2, "gold": 6,
                  "production": 4, "infra": 2, "expansion": 3, "diplomacy": 10, "military": 2,
                  "defense": 1, "wonder": 3, "generic": 1},
    "score": {"growth": 4, "amenity": 3, "science": 7, "culture": 7, "faith": 4, "gold": 5,
              "production": 5, "infra": 2, "expansion": 2, "diplomacy": 3, "military": 3,
              "defense": 2, "wonder": 5, "generic": 2},
}

_DISTRICT_TOKENS = (
    ("CAMPUS", "science"), ("THEATER", "culture"), ("HOLY_SITE", "faith"),
    ("COMMERCIAL_HUB", "gold"), ("HARBOR", "gold"), ("INDUSTRIAL_ZONE", "production"),
    ("ENTERTAINMENT_COMPLEX", "amenity"), ("WATER_PARK", "amenity"),
    ("AQUEDUCT", "growth"), ("NEIGHBORHOOD", "growth"), ("DAM", "growth"), ("CANAL", "growth"),
    ("ENCAMPMENT", "military"), ("AERODROME", "military"),
    ("DIPLOMATIC_QUARTER", "diplomacy"), ("SPACEPORT", "science"),
)

# 仅为引擎未提供 DistrictReplaces 映射时的常识兜底（原版特色区域）。
_KNOWN_UNIQUE_DISTRICTS = {
    "DISTRICT_ACROPOLIS": "culture", "DISTRICT_LAVRA": "faith", "DISTRICT_OPPIDUM": "production",
    "DISTRICT_HIPPODROME": "amenity", "DISTRICT_STREET_CARNIVAL": "amenity",
    "DISTRICT_THERMAL_BATH": "growth", "DISTRICT_ROYAL_NAVY_DOCKYARD": "gold",
    "DISTRICT_COTHON": "gold", "DISTRICT_SEOWON": "science",
}

_WALL_TOKENS = ("WALLS", "CASTLE", "STAR_FORT")

_BUILDING_DIRECT_TOKENS = (
    ("GRANARY", "growth"), ("WATER_MILL", "growth"), ("SEWER", "growth"),
    ("NEIGHBORHOOD", "growth"), ("MONUMENT", "culture"),
)

_PROJECT_TOKENS = (
    ("SATELLITE", "science"), ("MOON", "science"), ("MARS", "science"), ("EXOPLANET", "science"),
    ("TERRESTRIAL_LASER", "science"), ("SPACE", "science"), ("ORBITAL", "science"),
    ("BROADCAST", "culture"), ("FILM", "culture"), ("CULTURE", "culture"),
    ("CRUSADE", "faith"), ("RELIGION", "faith"), ("FAITH", "faith"),
    ("TREASURE", "gold"), ("TRADE", "gold"), ("GOLD", "gold"),
    ("MANHATTAN", "military"), ("NUCLEAR", "military"),
    ("LOYALTY", "amenity"), ("AMENIT", "amenity"),
)

_RELIGIOUS_UNIT_TOKENS = ("MISSIONARY", "APOSTLE", "INQUISITOR", "GURU")


def _district_category(type_name, replaces=None):
    for candidate in (replaces, type_name):
        if not isinstance(candidate, str) or not candidate:
            continue
        up = candidate.upper()
        for token, cat in _DISTRICT_TOKENS:
            if token in up:
                return cat
        if up in _KNOWN_UNIQUE_DISTRICTS:
            return _KNOWN_UNIQUE_DISTRICTS[up]
    return "generic"


def _building_category(type_name, is_wonder, prereq_district=None, replaces=None):
    t = (type_name or "").upper()
    if is_wonder is True:
        return "wonder"
    if any(tok in t for tok in _WALL_TOKENS):
        return "defense"
    if isinstance(prereq_district, str) and prereq_district:
        cat = _district_category(prereq_district)
        if cat != "generic":
            return cat
    for candidate in (t, (replaces or "").upper()):
        for tok, cat in _BUILDING_DIRECT_TOKENS:
            if tok in candidate:
                return cat
        if candidate and any(tok in candidate for tok in _WALL_TOKENS):
            return "defense"
    return "generic"


def _unit_category(type_name, formation=None, religious_strength=None):
    t = (type_name or "").upper()
    f = (formation or "").upper()
    if "SETTLER" in t:
        return "expansion"
    if "TRADER" in t:
        return "gold"
    if "BUILDER" in t:
        return "infra"
    if any(tok in t for tok in _RELIGIOUS_UNIT_TOKENS) or (_num(religious_strength) or 0) > 0:
        return "faith"
    if "COMBAT" in f or "SUPPORT" in f:
        return "military"
    return "generic"


def _project_category(type_name):
    t = (type_name or "").upper()
    for tok, cat in _PROJECT_TOKENS:
        if tok in t:
            return cat
    return "generic"


_KIND_LABELS = {"unit": "单位", "building": "建筑", "district": "区域", "project": "项目"}
_STATUS_LABELS = {"ready": "能造", "needs_placement": "待选址", "repair": "可修复"}


def _base_candidate(kind, item, row, category, status, available_tiles=None):
    turns = _num(row.get("turns"))
    turns = turns if turns is not None and turns >= 0 else None
    cost = _num(row.get("cost"))
    cost = cost if cost is not None and cost >= 0 else None
    replaces = _text(row.get("replaces"))
    return {
        "item": item, "kind": kind, "kind_label": _KIND_LABELS[kind],
        "name": _text(row.get("name")) or item,
        "category": category, "category_label": _CATEGORY_LABELS[category],
        "status": status, "status_label": _STATUS_LABELS[status],
        "available_tiles": available_tiles if status == "needs_placement" else None,
        "turns": turns, "cost": cost, "replaces": replaces,
        "unique_replacement": bool(replaces) or row.get("unique_replacement") is True,
        "horizon": "未知" if turns is None else ("短期" if turns <= 8 else "中长期"),
    }


def _candidates_from_raw(raw):
    """Build candidate skeletons from engine-checked probe rows. Returns (list, blocked, notes)."""
    prod = _as_dict(raw.get("producible"))
    blocked, notes, picked, ordered = [], [], {}, []

    # Repairs first: they win over a same-key producible entry.
    for r in _rows(raw.get("repairs")):
        kind, item = r.get("kind"), r.get("item")
        if kind not in ("district", "building") or not isinstance(item, str) or not item:
            continue
        key = (kind, item)
        if key in picked:
            continue
        replaces = _text(r.get("replaces"))
        if kind == "district":
            cat = _district_category(item, replaces)
        else:
            cat = _building_category(item, False, _text(r.get("prereq_district")), replaces)
        cand = _base_candidate(kind, item, r, cat, "repair")
        picked[key] = cand
        ordered.append(cand)

    for list_key, kind in (("units", "unit"), ("buildings", "building"),
                           ("districts", "district"), ("projects", "project")):
        for r in _rows(prod.get(list_key)):
            item = r.get("item")
            if not isinstance(item, str) or not item:
                continue
            key = (kind, item)
            if key in picked:
                continue
            label = _text(r.get("name")) or item
            replaces = _text(r.get("replaces"))
            tiles = None
            if kind == "unit":
                cat = _unit_category(item, _text(r.get("formation")), _num(r.get("religious_strength")))
                status = "ready"
                if item == "UNIT_TRADER":
                    cap, cnt = _num(raw.get("trader_cap")), _num(raw.get("trader_count"))
                    if cap is not None and cnt is not None and cnt >= cap:
                        blocked.append({"item": item, "name": label, "kind": kind,
                                        "reason": f"商队数量 {_fmt(cnt)} 已达路线容量 {_fmt(cap)}，引擎会拒绝"})
                        continue
            elif kind == "building":
                is_wonder = r.get("is_wonder") is True
                cat = _building_category(item, is_wonder, _text(r.get("prereq_district")), replaces)
                status = "needs_placement" if is_wonder else "ready"
            elif kind == "district":
                cat = _district_category(item, replaces)
                status = "needs_placement"
            else:
                cat = _project_category(item)
                status = "ready"
            if status == "needs_placement":
                check = r.get("placement_check")
                if check == "ok":
                    tv = _num(r.get("available_tiles"))
                    if tv is None or tv <= 0:
                        blocked.append({"item": item, "name": label, "kind": kind, "status": "no_site",
                                        "reason": "引擎未返回合法可放置地块（可放置地块 0），暂不可开工"})
                        continue
                    tiles = int(tv)
                else:
                    notes.append(f"选址目标查询不可用：「{label}」可用地块数未知，仍按待选址列出")
            cand = _base_candidate(kind, item, r, cat, status, tiles)
            picked[key] = cand
            ordered.append(cand)
    return ordered, blocked, notes


def _score_candidate(cand, profile, boosts):
    cat = cand["category"]
    base = _WEIGHTS[profile].get(cat, 0)
    score = base
    reasons = [f"{_CATEGORY_LABELS[cat]}方向：{_PROFILE_LABELS[profile]}权重 {base}"]
    status, kind = cand["status"], cand["kind"]
    if status == "repair":
        score += 3
        reasons.append("受损对象可修复（IsPillaged 为真且 CanStartOperation 通过）：修复后恢复原有产出/效果")
    if cand.get("replaces"):
        reasons.append(f"引擎可生产的特色替换项（替代 {cand['replaces']}）")
    elif cand.get("unique_replacement"):
        reasons.append("引擎可生产的特色项")
    if status == "ready":
        if kind in ("unit", "building"):
            reasons.append("合法可生产：CanProduce 与 CanStartOperation(BUILD) 均通过")
        else:
            reasons.append("合法可生产：CanProduce 通过")
    elif status == "needs_placement":
        tiles = cand.get("available_tiles")
        if tiles is not None:
            reasons.append(f"待选址：CanProduce 通过，引擎返回 {tiles} 个合法可放置地块（需先选址才能开工）")
        else:
            reasons.append("待选址：CanProduce 通过；合法地块数未知（选址目标查询不可用）")
    turns = cand.get("turns")
    if turns is not None:
        if turns <= 3:
            score += 2
            reasons.append(f"约 {_fmt(turns)} 回合即可落地（短期兑现快）")
        elif turns >= 25:
            score -= 2
            reasons.append(f"约 {_fmt(turns)} 回合，回收期偏长（中期投入）")
    for delta, reason, cats in boosts:
        if cat in cats:
            score += delta
            reasons.append(reason)
    return score, reasons


# ---------------------------------------------------------------------------
# 4) 敌情、城市视图、风险
# ---------------------------------------------------------------------------

def _assess_danger(raw, explicit):
    d = _as_dict(raw.get("danger"))
    vis_ok = d.get("visibility_available") is True
    scan_complete = d.get("scan_complete") is True
    checked = _num(d.get("checked_plots"))
    radius = _num(d.get("radius"))
    radius = int(radius) if radius is not None else _RADIUS
    units = []
    for u in _rows(d.get("units")):
        formation = _text(u.get("formation")) or ""
        dist = _num(u.get("distance"))
        units.append({
            "type": _text(u.get("type")), "name": _text(u.get("name")),
            "owner": _num(u.get("owner")), "x": _num(u.get("x")), "y": _num(u.get("y")),
            "distance": dist, "hp": _num(u.get("hp")), "max_hp": _num(u.get("max_hp")),
            "combat": ("COMBAT" in formation.upper()) if formation else None,
        })
    units = [u for u in units if u["type"] is not None or u["name"] is not None]
    if explicit is not None:
        state, source = explicit, "explicit"
        reason = f"调用者显式输入 danger={'true' if explicit else 'false'}"
        if vis_ok and scan_complete:
            reason += f"；当前可见 {radius} 格内读出敌军 {len(units)} 个"
        elif vis_ok:
            reason += f"；当前可见 {radius} 格内读出敌军 {len(units)} 个，但扫描未完成（存在不可确认的单位/地块）"
        else:
            reason += "；可见性/单位枚举接口不可用，未核对可见敌军"
        if explicit is False and units:
            reason += "（仍有可见敌军单位，请自行核对）"
    elif not vis_ok or checked is None:
        state, source = None, "unknown"
        reason = ("可见性接口不可用（PlayersVisibility / IsUnitVisible / Units.GetUnitsInPlotLayerID 缺失或报错），"
                  "无法按当前可见格判断临近敌军（不推断安全或危险）")
    elif checked <= 0:
        state, source = None, "unknown"
        reason = "没有读到任何可见地块，无法判断临近敌军（不推断安全或危险）"
    else:
        source = "observed"
        combats = [u for u in units if u["combat"] is True]
        threats = [u for u in units if u["distance"] is not None and (
            (u["combat"] is True and u["distance"] <= 2) or u["distance"] <= 1)]
        nearest = min([u["distance"] for u in units if u["distance"] is not None], default=None)
        state = bool(threats) or len(combats) >= 3
        if state:
            reason = (f"当前可见 {radius} 格内有敌军 {len(units)} 个（战斗单位 {len(combats)} 个，"
                      f"最近 {_fmt(nearest)} 格）")
        elif not scan_complete:
            state, source = None, "unknown"
            reason = (f"已核对可见格 {_fmt(checked)} 个，但存在无法确认可见性的单位/读取失败的地块，"
                      "不能确认没有敌军（不推断安全）")
        else:
            reason = (f"当前可见 {radius} 格内未见迫近敌军（可见敌军 {len(units)} 个、其中战斗单位 {len(combats)} 个；"
                      f"已核对可见格 {_fmt(checked)} 个，逐格 IsUnitVisible==true 校验完成；"
                      "仅代表当前可见范围，不读取迷雾）")
    return {"state": state, "source": source, "reason": reason, "visible_enemies": units,
            "checked_radius": radius, "checked_visible_plots": int(checked) if checked is not None else None,
            "scan_complete": scan_complete if vis_ok else None}


def _city_view(raw, city_id, unknowns, risks):
    name = _text(raw.get("name")) or f"#{city_id}"
    pop = _num(raw.get("population"))
    yraw = _as_dict(raw.get("yields"))
    yields = {k: _num(yraw.get(k)) for k in ("food", "production", "gold", "science", "culture", "faith")}

    g = _as_dict(raw.get("growth"))
    growth_ok = raw.get("growth_available") is True
    surplus = _num(g.get("FoodSurplus"))
    stored = _num(g.get("Food"))
    threshold = _num(g.get("GrowthThreshold"))
    tug = _num(g.get("TurnsUntilGrowth"))
    if tug is not None and tug < 0:
        tug = None
    housing = _num(g.get("Housing"))
    gap = housing - pop if housing is not None and pop is not None else None
    amen = _num(g.get("Amenities"))
    amen_need = _num(g.get("AmenitiesNeeded"))
    balance = amen - amen_need if amen is not None and amen_need is not None else None

    if not growth_ok:
        unknowns.append("粮食、住房、宜居度未知：GetGrowth 不可用")
    else:
        if surplus is None:
            unknowns.append("粮食盈余未知：GetFoodSurplus 未返回数值")
        if housing is None:
            unknowns.append("住房未知：GetHousing 未返回数值")
        if amen is None or amen_need is None:
            unknowns.append("宜居度数据不完整：GetAmenities / GetAmenitiesNeeded 至少一项未知")

    housing_level = "未知"
    if gap is not None:
        housing_level = "受限" if gap <= 0 else ("偏紧" if gap == 1 else "充足")
    amenity_level = "未知"
    if balance is not None:
        amenity_level = "不足" if balance < 0 else ("持平" if balance == 0 else "有余")

    # 风险：粮食 / 住房 / 宜居 / 忠诚
    if surplus is not None:
        if surplus < 0:
            risks.append({"code": "food_deficit", "severity": "high",
                          "text": f"缺粮：粮食盈余 {_sign(surplus)}/回合"})
        elif surplus == 0:
            risks.append({"code": "food_stagnant", "severity": "medium",
                          "text": "粮食盈余为 0：人口停止增长"})
    if gap is not None:
        if gap <= 0:
            risks.append({"code": "housing_full", "severity": "high",
                          "text": f"住房受限：住房 {_fmt(housing)} ≤ 人口 {_fmt(pop)}（余量 {_sign(gap)}）"})
        elif gap == 1:
            risks.append({"code": "housing_tight", "severity": "medium",
                          "text": f"住房偏紧：住房 {_fmt(housing)} 仅比人口 {_fmt(pop)} 多 1"})
    if balance is not None:
        if balance < 0:
            risks.append({"code": "amenity_shortage", "severity": "high",
                          "text": f"宜居不足：{_fmt(amen)} / 需求 {_fmt(amen_need)}（缺口 {_sign(balance)}）"})
        elif balance == 0:
            risks.append({"code": "amenity_tight", "severity": "medium",
                          "text": f"宜居持平：{_fmt(amen)} / 需求 {_fmt(amen_need)}（无余量）"})

    loy = _as_dict(raw.get("loyalty"))
    loy_avail = loy.get("available") is True
    loy_value = _num(loy.get("value"))
    loy_max = _num(loy.get("max"))
    loy_pt = _num(loy.get("per_turn"))
    loy_turns = _num(loy.get("turns_to_conversion"))
    if loy_turns is not None and loy_turns <= 0:
        loy_turns = None
    if not loy_avail:
        unknowns.append("忠诚度未知：GetCulturalIdentity 不可用")
    elif loy_value is None and loy_pt is None:
        unknowns.append("忠诚度数值未知：GetLoyalty 与 GetLoyaltyPerTurn 均未返回值")
    if loy_pt is not None and loy_pt < 0:
        severity = "high" if (loy_value is not None and loy_value <= 30) or loy_pt <= -5 else "medium"
        risks.append({"code": "loyalty_falling", "severity": severity,
                      "text": f"忠诚下滑：当前 {_fmt(loy_value)}，每回合 {_sign(loy_pt)}"})
    if loy_value is not None and loy_value <= 50 and not (loy_pt is not None and loy_pt < 0):
        risks.append({"code": "loyalty_low", "severity": "high" if loy_value <= 30 else "medium",
                      "text": f"忠诚偏低：{_fmt(loy_value)}/{_fmt(loy_max)}，每回合 {_sign(loy_pt)}"})
    if loy_turns is not None and loy_turns <= 10:
        risks.append({"code": "loyalty_conversion_soon", "severity": "high",
                      "text": f"引擎预计约 {_fmt(loy_turns)} 回合后发生忠诚转化（GetTurnsToConversion）"})

    pw = _as_dict(raw.get("power"))
    pw_avail = pw.get("available") is True
    pw_req, pw_free, pw_temp = _num(pw.get("required")), _num(pw.get("free")), _num(pw.get("temporary"))
    fully = pw.get("fully_powered")
    fully = fully if isinstance(fully, bool) else None
    if not pw_avail:
        unknowns.append("供电未知：GetPower 不可用（可能未启用相关规则或接口缺失），不判断是否充足")
    elif fully is None:
        unknowns.append("供电是否满供未知：IsFullyPowered 未返回布尔值")
    if fully is False:
        risks.append({"code": "power_shortage", "severity": "medium",
                      "text": f"供电未满：需求 {_fmt(pw_req)}，免费 {_fmt(pw_free)}，临时 {_fmt(pw_temp)}"})

    # 队列
    q = _as_dict(raw.get("queue"))
    q_avail = q.get("available") is True
    q_size = _num(q.get("size"))
    q_hash = _num(q.get("current_hash"))
    q_items = []
    for it in _rows(q.get("items")):
        q_items.append({"index": _num(it.get("index")),
                        "kind": _text(it.get("kind")), "item": _text(it.get("item")),
                        "known": it.get("known") is True})
    q_turns = _num(q.get("turns_left")) if q_size is not None and q_size > 0 else None
    q_current = q_current_kind = None
    if not q_avail or q_size is None:
        q_status = "unknown"
        unknowns.append("生产队列不可用或大小未知：无法确认是否在产、产什么")
    elif q_size == 0:
        if q_hash == 0:
            q_status = "idle"
        elif q_hash is None:
            q_status = "unknown"
            unknowns.append("队列长度为 0 但当前生产哈希未知（读取失败），不直接当作空闲")
        else:
            q_status = "unknown"
            unknowns.append("队列长度为 0 但当前生产哈希不为 0：读数不一致，按未知处理")
    else:
        first = next((it for it in q_items if it["index"] == 0), None)
        if first and first["known"] and first["item"]:
            q_status, q_current, q_current_kind = "producing", first["item"], first["kind"]
        else:
            q_status = "unknown"
            unknowns.append("队列非空但头项读取失败或无法识别：不视为空闲")
        if q_size > len(q_items):
            unknowns.append(f"队列共 {_fmt(q_size)} 项，仅读出前 {len(q_items)} 项")
    queue_view = {"status": q_status, "size": int(q_size) if q_size is not None else None,
                  "current": q_current, "current_kind": q_current_kind, "turns_left": q_turns,
                  "items": q_items}

    city = {
        "id": city_id, "name": name, "population": pop,
        "is_capital": raw.get("is_capital") if isinstance(raw.get("is_capital"), bool) else None,
        "x": _num(raw.get("x")), "y": _num(raw.get("y")),
        "yields": yields,
        "food": {"surplus": surplus, "stored": stored, "growth_threshold": threshold, "turns_until_growth": tug},
        "housing": {"value": housing, "gap_to_population": gap, "level": housing_level,
                    "from_water": _num(g.get("HousingFromWater")),
                    "from_buildings": _num(g.get("HousingFromBuildings")),
                    "from_improvements": _num(g.get("HousingFromImprovements")),
                    "from_districts": _num(g.get("HousingFromDistricts")),
                    "from_civics": _num(g.get("HousingFromCivics"))},
        "amenities": {"value": amen, "needed": amen_need, "balance": balance, "level": amenity_level,
                      "from_luxuries": _num(g.get("AmenitiesFromLuxuries")),
                      "from_entertainment": _num(g.get("AmenitiesFromEntertainment")),
                      "from_religion": _num(g.get("AmenitiesFromReligion")),
                      "from_civics": _num(g.get("AmenitiesFromCivics")),
                      "from_districts": _num(g.get("AmenitiesFromDistricts")),
                      "from_improvements": _num(g.get("AmenitiesFromImprovements"))},
        "loyalty": {"available": loy_avail, "value": loy_value, "max": loy_max,
                    "per_turn": loy_pt, "turns_to_conversion": loy_turns},
        "power": {"available": pw_avail, "required": pw_req, "free": pw_free,
                  "temporary": pw_temp, "fully_powered": fully},
        "queue": queue_view,
    }
    return city


# ---------------------------------------------------------------------------
# 5) 情形加成、取舍、退出条件
# ---------------------------------------------------------------------------

def _situation(city, danger):
    boosts, flags = [], {}
    surplus = city["food"].get("surplus")
    if surplus is not None:
        if surplus < 0:
            boosts.append((14, f"粮食盈余为负（{_sign(surplus)}/回合）：缺粮直接压制增长与人口", ("growth",)))
            flags["food"] = True
        elif surplus == 0:
            boosts.append((8, "粮食盈余为 0：人口停止增长", ("growth",)))
            flags["food"] = True
    gap = city["housing"].get("gap_to_population")
    if gap is not None:
        if gap <= 0:
            boosts.append((12, f"住房 {_fmt(city['housing'].get('value'))} ≤ 人口 {_fmt(city.get('population'))}"
                               f"（余量 {_sign(gap)}）：住房已满，增长受限", ("growth",)))
            flags["housing"] = True
        elif gap == 1:
            boosts.append((6, f"住房余量仅 1（住房 {_fmt(city['housing'].get('value'))} − 人口 "
                              f"{_fmt(city.get('population'))}）：接近上限", ("growth",)))
            flags["housing"] = True
    amen = city["amenities"]
    balance = amen.get("balance")
    if balance is not None:
        if balance < 0:
            boosts.append((14, f"宜居度不足：{_fmt(amen.get('value'))} / 需求 {_fmt(amen.get('needed'))}"
                               f"（缺口 {_sign(balance)}）", ("amenity",)))
            flags["amenity"] = True
        elif balance == 0:
            boosts.append((8, f"宜居度刚好持平需求（{_fmt(amen.get('value'))} / {_fmt(amen.get('needed'))}，无余量）",
                           ("amenity",)))
            flags["amenity"] = True
    lpt, lval = city["loyalty"].get("per_turn"), city["loyalty"].get("value")
    if lpt is not None and lpt < 0:
        boosts.append((6, f"忠诚每回合为负（{_sign(lpt)}/回合）：宜居度改善可间接帮助稳定，"
                          "生产项不能直接增加忠诚", ("amenity",)))
        flags["loyalty"] = True
    if lval is not None and lval <= 50:
        boosts.append((8, f"忠诚度偏低（{_fmt(lval)}/{_fmt(city['loyalty'].get('max'))}）：宜居度改善可间接帮助稳定，"
                          "生产项不能直接增加忠诚", ("amenity",)))
        flags["loyalty"] = True
    if danger.get("state") is True:
        reason = f"危险状态（{danger.get('reason')}）"
        boosts.append((20, reason + "：军事单位/军事设施优先", ("military",)))
        boosts.append((24, reason + "：城防建筑优先", ("defense",)))
        flags["danger"] = True
    return boosts, flags


def _tradeoffs(top, city):
    lines = []
    if top:
        a = top[0]
        if a["turns"] is not None:
            lines.append(f"首选「{a['name']}」（{a['category_label']}，评分 {a['score']}）：占用该城约 "
                         f"{_fmt(a['turns'])} 回合产能（{a['horizon']}）；这期间该城不能同时生产其他项目，是主要机会成本。")
        else:
            lines.append(f"首选「{a['name']}」（{a['category_label']}，评分 {a['score']}）：完成回合未知，无法量化时间成本。")
    short_best = next((c for c in top if c["horizon"] == "短期"), None)
    mid_best = next((c for c in top if c["horizon"] == "中长期"), None)
    if short_best is not None and mid_best is not None:
        lines.append(f"短期「{short_best['name']}」（约 {_fmt(short_best['turns'])} 回合，{short_best['category_label']}）"
                     f" vs 中期「{mid_best['name']}」（约 {_fmt(mid_best['turns'])} 回合，{mid_best['category_label']}）："
                     "前者更快兑现当前收益，后者投入更久、对应更长期的方向；按上面的风险与评分高低取舍。")
    q = city["queue"]
    if q["status"] == "producing":
        t = q.get("turns_left")
        tail = f"（剩余约 {_fmt(t)} 回合）" if t is not None else "（剩余回合未知）"
        lines.append(f"当前正在生产「{q.get('current')}」{tail}：若它仍符合目标可继续；若要转产，已投入的产能不会退回"
                     "（本工具不评估沉没成本，也不切换队列）。")
    elif q["status"] == "idle":
        lines.append("当前队列空闲：没有正在生产的项目，可从候选中选择；仍只是建议，不会自动入队。")
    else:
        lines.append("当前队列状态未知：不视为空闲，也不假设正在生产什么；换产前先核对真实队列。")
    placed = next((c for c in top if c["status"] == "needs_placement"), None)
    if placed is not None:
        tiles_txt = (f"引擎返回 {placed['available_tiles']} 个合法地块" if placed.get("available_tiles") is not None
                     else "合法地块数未知")
        lines.append(f"「{placed['name']}」待选址（{tiles_txt}）：需先选定合法地块才能开工；"
                     "本工具不评估具体地块的相邻加成，也不评估与其他选址的冲突。")
    return lines


def _exit_conditions(flags, has_repair):
    exits = []
    if flags.get("danger"):
        exits.append("危险状态解除（当前可见 3 格内不再有战斗敌军，或显式传入 danger=false）后，防御/军事加成退出。")
    if flags.get("food"):
        exits.append("粮食盈余转为正数后，粮食类紧急加成退出。")
    if flags.get("housing"):
        exits.append("住房余量（住房−人口）达到 2 及以上后，住房类加成退出。")
    if flags.get("amenity"):
        exits.append("宜居度高于需求后，宜居类加成退出。")
    if flags.get("loyalty"):
        exits.append("忠诚回到安全区间且每回合不再为负后，稳定类加成退出。")
    if has_repair:
        exits.append("受损建筑/区域修复完成后，对应修复候选退出列表。")
    exits.append("候选建成/失效（如奇观被抢占）、队列变化、人口增长改变宜居与住房需求、或新建筑解锁时，重新调用 advisor_city 复评。")
    exits.append("出现更高优先级风险（缺粮、住房受限、宜居不足、忠诚下滑或可见敌军）时，让位于风险应对候选。")
    exits.append("本工具只给建议、不执行操作：采用前请自行核对当前回合读数与合法选址，并另行决定是否调整生产。")
    return exits


# ---------------------------------------------------------------------------
# 6) 中文摘要
# ---------------------------------------------------------------------------

def _render_summary(result):
    city, danger, focus, queue = result["city"], result["danger"], result["focus"], result["city"]["queue"]
    y = city["yields"]
    f, h, a, loy, pw = city["food"], city["housing"], city["amenities"], city["loyalty"], city["power"]
    lines = [f"【{city['name']}｜城市生产顾问】只读 + 仅为建议：未修改生产队列，未发送任何游戏指令。"]
    lines.append(
        "概况：人口 {pop}｜每回合 粮{food}/锤{prod}/金{gold}/科{sci}/文{cul}/信{faith}｜"
        "粮食：盈余 {sur} /回合（存量 {stored}/{thr}，约 {tug} 回合后增长）｜"
        "住房：{house}（余量 {gap}，{hlevel}）｜"
        "宜居：{amen} / 需求 {need}（余量 {bal}，{alevel}）｜"
        "忠诚：{loy}/{loymax}（每回合 {lpt}）｜供电：{pw}｜队列：{q}".format(
            pop=_fmt(city.get("population")), food=_fmt(y.get("food")), prod=_fmt(y.get("production")),
            gold=_fmt(y.get("gold")), sci=_fmt(y.get("science")), cul=_fmt(y.get("culture")), faith=_fmt(y.get("faith")),
            sur=_sign(f.get("surplus")), stored=_fmt(f.get("stored")), thr=_fmt(f.get("growth_threshold")),
            tug=_fmt(f.get("turns_until_growth")), house=_fmt(h.get("value")), gap=_sign(h.get("gap_to_population")),
            hlevel=h.get("level"), amen=_fmt(a.get("value")), need=_fmt(a.get("needed")), bal=_sign(a.get("balance")),
            alevel=a.get("level"), loy=_fmt(loy.get("value")), loymax=_fmt(loy.get("max")), lpt=_sign(loy.get("per_turn")),
            pw=_power_text(pw), q=_queue_text(queue)))
    lines.append(f"敌情：{danger['reason']}（来源：{_danger_source(danger['source'])}；danger 状态：{_danger_state(danger['state'])}）")
    lines.append(f"焦点：{_FOCUS_LABELS.get(focus['requested'], focus['requested'])} → {focus['profile_label']}"
                 f"（{focus['reason']}）")
    risks = result["risks"]
    lines.append("风险：" + ("；".join(r["text"] for r in risks) if risks else "已读到的数值中未见显著风险信号"))
    if result["candidates"]:
        shown = result["candidates"][:_SUMMARY_TOP]
        lines.append(f"候选（按证据评分降序，摘要展示前 {len(shown)}/{result['candidate_count']} 项，完整排序见 candidates）：")
        for i, c in enumerate(shown, 1):
            status = c["status_label"]
            if c["status"] == "needs_placement":
                status += (f"·合法地块{c['available_tiles']}" if c.get("available_tiles") is not None else "·地块数未知")
            turns = f"约 {_fmt(c['turns'])} 回合" if c.get("turns") is not None else "回合未知"
            lines.append(f" {i}. [{status}] {c['name']}（{c['item']}）｜{c['category_label']}｜{turns}｜"
                         f"评分 {c['score']}｜{c['horizon']}｜证据：{'；'.join(c['reasons'])}")
    else:
        lines.append("候选：无可排序的合法可生产项目（详见未知/降级）。")
    ex = result["not_candidates"]
    if ex.get("in_queue"):
        lines.append("已在队列（不重复推荐）：" + "、".join(f"{x['item']}" for x in ex["in_queue"]))
    if ex.get("blocked"):
        lines.append("不可用/被排除：" + "；".join(f"{b['name']}（{b['item']}）：{b['reason']}" for b in ex["blocked"]))
    if result["tradeoffs"]:
        lines.append("取舍：")
        lines.extend(" - " + t for t in result["tradeoffs"])
    lines.append("退出条件：")
    lines.extend(" - " + e for e in result["exit_conditions"])
    if result["unknowns"]:
        lines.append("未知/降级：" + "；".join(result["unknowns"]))
    return "\n".join(lines)


def _power_text(pw):
    if not pw.get("available"):
        return "未知（接口不可用或未启用相关规则）"
    fully = pw.get("fully_powered")
    detail = f"需求 {_fmt(pw.get('required'))}，免费 {_fmt(pw.get('free'))}，临时 {_fmt(pw.get('temporary'))}"
    if fully is True:
        return f"已满供（{detail}）"
    if fully is False:
        return f"未满供（{detail}）"
    return f"是否满供未知（{detail}）"


def _queue_text(q):
    if q["status"] == "producing":
        t = q.get("turns_left")
        tail = f"剩余约 {_fmt(t)} 回合" if t is not None else "剩余回合未知"
        return f"正在生产 {q.get('current')}（{tail}，队列共 {_fmt(q.get('size'))} 项）"
    if q["status"] == "idle":
        return "空闲（无生产项目）"
    return "未知（接口失败/头项无法识别，未当作空闲）"


def _danger_source(source):
    return {"explicit": "显式输入", "observed": "自读当前可见格", "unknown": "未知"}.get(source, source)


def _danger_state(state):
    return {True: "危险", False: "未见迫近敌军", None: "未知"}[state]


# ---------------------------------------------------------------------------
# 7) 入口
# ---------------------------------------------------------------------------

def _resolve_profile(focus, danger_state):
    if focus != "auto":
        return focus, f"显式 focus={focus}"
    if danger_state is True:
        return "defense", "auto：检测到危险状态（可见临近敌军或显式 danger=true），先防御再发展"
    return "balanced", "auto：未提供胜利路线且无危险信号，按稳健发展（生存→增长→产能→设施→金币/科技）排序；需要特定胜利路线请显式指定 focus"


def _validate(name, args):
    schema = next((t["inputSchema"] for t in TOOLS if t["name"] == name), None)
    if schema is None:
        raise ValueError(f"{name}: 未知工具")
    if not isinstance(args, dict):
        raise ValueError(f"{name}: 参数必须为对象")
    allowed = schema["properties"]
    for key in args:
        if key not in allowed:
            raise ValueError(f"{name}: 未知参数 {key!r}")
    for key in schema["required"]:
        if key not in args:
            raise ValueError(f"{name}: 缺少必要参数 {key}")
    city = args["city_id"]
    if type(city) is not int or not 0 <= city <= 2147483647:
        raise ValueError(f"{name}: city_id 必须是完整整数（0..2147483647）")
    if "focus" in args and (not isinstance(args["focus"], str) or args["focus"] not in _FOCUS):
        raise ValueError(f"{name}: focus 必须是 {', '.join(_FOCUS)} 之一")
    if "danger" in args and type(args["danger"]) is not bool:
        raise ValueError(f"{name}: danger 必须为布尔值")


def _advise(capture, raw, city_id, focus, danger_input):
    unknowns = []
    risks = []
    city = _city_view(raw, city_id, unknowns, risks)
    danger = _assess_danger(raw, danger_input)
    if danger["state"] is True:
        risks.append({"code": "danger", "severity": "high", "text": f"危险状态：{danger['reason']}"})
    elif danger["state"] is None:
        unknowns.append(f"临近敌情未知：{danger['reason']}")

    profile, profile_reason = _resolve_profile(focus, danger.get("state"))
    boosts, flags = _situation(city, danger)

    production_available = raw.get("production_available") is True
    if not production_available:
        unknowns.append("生产队列不可用：无法枚举合法可生产项目，候选为空")
    prod = _as_dict(raw.get("producible"))
    if prod.get("truncated") is True:
        unknowns.append("可生产项目列表超出单类 80 项上限被截断，候选可能不完整")
    if raw.get("repairs_truncated") is True:
        unknowns.append("可修复对象列表超出上限被截断，修复候选可能不完整")

    all_candidates, blocked, place_notes = _candidates_from_raw(raw)
    unknowns.extend(place_notes)

    in_queue, in_queue_keys = [], set()
    for it in city["queue"]["items"]:
        if it.get("known") and it.get("kind") and it.get("item"):
            entry = {"kind": it["kind"], "item": it["item"]}
            in_queue.append(entry)
            in_queue_keys.add((it["kind"], it["item"]))
    if city["queue"]["status"] == "producing" and city["queue"].get("current") and city["queue"].get("current_kind"):
        key = (city["queue"]["current_kind"], city["queue"]["current"])
        if key not in {(x["kind"], x["item"]) for x in in_queue}:
            in_queue.insert(0, {"kind": key[0], "item": key[1]})

    if any(c["item"] == "UNIT_TRADER" for c in all_candidates) and raw.get("trader_cap") is None:
        unknowns.append("商队路线容量未知：未能核对 UNIT_TRADER 是否已达上限")

    scored = []
    has_repair = False
    for cand in all_candidates:
        key = (cand["kind"], cand["item"])
        if key in in_queue_keys:
            continue
        if cand["status"] == "repair":
            has_repair = True
        score, reasons = _score_candidate(cand, profile, boosts)
        cand = dict(cand, score=score, reasons=reasons)
        turns = cand.get("turns")
        cost_txt = f"约 {_fmt(turns)} 回合产能" if turns is not None else "完成回合未知"
        trade = f"占用{('约 ' + _fmt(turns) + ' 回合') if turns is not None else '未知回合数的'}该城产能（{cand['horizon']}），期间不能同时生产其他项目。"
        if cand["status"] == "repair":
            trade += "修复完成前，该受损对象的原有产出/效果不恢复。"
        if cand["status"] == "needs_placement":
            trade += (f"需先从 {cand['available_tiles']} 个合法地块中选址后才能开工。" if cand.get("available_tiles") is not None
                      else "需先核实并选定合法地块后才能开工。")
        if cand["unique_replacement"] and cand.get("replaces"):
            trade += f"本项是特色替换（替代 {cand['replaces']}），替代关系来自引擎生产列表。"
        cand["tradeoff"] = trade
        cand["exit"] = (f"「{cand['name']}」建成/修复完成、失效（如目标已满足或被抢占），或城市读数变化后复评；"
                        "若出现更高优先级的风险信号，让位于风险应对候选。")
        scored.append(cand)

    scored.sort(key=lambda c: (-c["score"], c["turns"] if c.get("turns") is not None else 10**9, c["kind"], c["item"]))
    top = scored[:_MAX_TOP]
    tradeoffs = _tradeoffs(top, city)
    exits = _exit_conditions(flags, has_repair)

    result = {
        **capture,
        "tool": "advisor_city",
        "source": "InGame",
        "read_only": True,
        "recommendation_only": True,
        "is_operation": False,
        "city_id": city_id,
        "city": city,
        "danger": danger,
        "focus": {"requested": focus, "profile": profile, "profile_label": _PROFILE_LABELS[profile],
                  "reason": profile_reason},
        "risks": risks,
        "candidates": top,
        "candidate_count": len(scored),
        "not_candidates": {"in_queue": in_queue, "blocked": blocked, "excluded_count": len(scored) - len(top)},
        "tradeoffs": tradeoffs,
        "exit_conditions": exits,
        "unknowns": unknowns,
    }
    result["summary"] = _render_summary(result)
    return result


def dispatch(name, args, api) -> dict:
    _validate(name, args)
    city_id = args["city_id"]
    focus = args.get("focus", "auto")
    danger_input = args["danger"] if "danger" in args else None
    query = (_QUERY.replace("__CITY_ID__", str(city_id))
             .replace("__RADIUS__", str(_RADIUS)))

    def collect(session):
        row = _probe(api, session, query)
        if row.get("found") is not True or row.get("city_id") != city_id:
            raise ValueError("未找到该本地城市，请使用完整 city_id（仅能查询本地玩家自己的城市）")
        return {"raw": row}

    captured = _capture(api, collect)
    raw = captured.pop("raw")
    return _advise(captured, raw, city_id, focus, danger_input)
