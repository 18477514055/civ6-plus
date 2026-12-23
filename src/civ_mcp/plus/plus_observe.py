"""只读观察：复用常驻 api；仅将回合记录、独立效果快照存入 api.data。

不能用 /api/cities，甚至不能用首次 /api/overview：后者会引导 _take_snapshot，
两者都可能在 vendor lua/cities.py 的幽灵队列分支调用 RemoveAt(0)。
"""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import json
import math
import re
import sqlite3
from uuid import uuid4


def _tool(name, description, properties, *required):
    return {"name": name, "description": description, "inputSchema": {
        "type": "object", "properties": properties, "required": list(required),
        "additionalProperties": False}}


_INT = {"type": "integer", "minimum": 0, "maximum": 2147483647}
_RUN = {"type": "string", "pattern": "^GC_[A-Za-z0-9_]+$"}
_ID = {"type": "string", "pattern": "^[a-f0-9]{32}$"}
_LABEL = {"type": "string", "maxLength": 240}
_CITY = {"city_id": _INT}
_TILE = {"x": _INT, "y": _INT}
_NOTES = {key: _LABEL for key in ("label", "source", "condition", "expected", "revoke_when")}
TOOLS = [
    _tool("get_turn_brief", "本回合玩家简报、阻塞/通知、风险和胜利提示。since 指已采样的基准回合；默认上次较早回合。developer 全知须提供独立测试局 run。",
          {"since": _INT, "perspective": {"type": "string", "enum": ["player", "developer"],
                                           "default": "player"}, "run": _RUN}),
    _tool("inspect_city", "本地完整 city_id：六产出、住房、宜居、忠诚、电力、队列、建筑和市民。production_detail 列当前项目成本/投入/剩余，religion 分主流、信徒、当轮与累积压力。", _CITY, "city_id"),
    _tool("inspect_tile", "同坐标分别读取 GameCore_Tuner 和 InGame，比较六项产出；非当前可见格不返回实时读数。", _TILE, "x", "y"),
    _tool("watch_effect", "保存玩家快照供 compare_state 核对。empire 同采政策、商路起点收益与单位移动上限；city 需 city_id，含宗教与生产投入；tile 需 x,y，可另给 city_id。差值不证明因果。",
          {"scope": {"type": "string", "enum": ["empire", "city", "tile"]},
           **_CITY, **_TILE, **_NOTES}),
    _tool("compare_state", "比较同局同目标两份 watch_effect 快照（before/after 为 snapshot_id）。省略 after 则重采并保存；未知值不参与差值。",
          {"before": _ID, "after": _ID}, "before"),
    _tool("get_civilization_performance", "开发者全知：仅限已核对的 GC_ 单人测试局。各存活主要文明的经济、军事、进度、城市生产力及人均指标。",
          {"run": _RUN, "player_id": _INT}, "run"),
]


# Keep strings last in a record: tooltips and messages may contain pipes.
# A missing API or DLC is null, not a synthetic numeric default.
_BASE = r'''
local me = Game.GetLocalPlayer()
local player = Players[me]
local function safe(f)
    local ok,v = pcall(f)
    if ok then return v end
    return nil
end
local function put(key,v)
    local kind = type(v)
    if kind ~= "number" and kind ~= "string" and kind ~= "boolean" then kind="nil" end
    print("OBS|"..key.."|"..kind.."|"..tostring(v):gsub("[\r\n]", " "))
end
local function read(key,f) put(key,safe(f)) end
local function yields(key,object,tips)
    for _,name in ipairs({"FOOD","PRODUCTION","GOLD","SCIENCE","CULTURE","FAITH"}) do
        local id = safe(function() return GameInfo.Yields["YIELD_"..name].Index end)
        local field = string.lower(name)
        read(key.."yields."..field,function() if id then return object:GetYield(id) end end)
        if tips then
            read(key.."yield_tooltips."..field,function() if id then return object:GetYieldToolTip(id) end end)
        end
    end
end
read("turn",function() return Game.GetCurrentGameTurn() end)
put("player",me)
'''

_BRIEF = r'''
read("overview.gold",function() return player:GetTreasury():GetGoldBalance() end)
read("overview.gold_per_turn",function()
    local t=player:GetTreasury(); return t:GetGoldYield()-t:GetTotalMaintenance()
end)
read("overview.science",function() return player:GetTechs():GetScienceYield() end)
read("overview.culture",function() return player:GetCulture():GetCultureYield() end)
read("overview.faith",function() return player:GetReligion():GetFaithBalance() end)
read("overview.favor",function() return player:GetFavor() end)
read("overview.score",function() return player:GetScore() end)
read("overview.max_turns",function() return Game.GetMaxTurns() end)
read("overview.research",function()
    local id=player:GetTechs():GetResearchingTech()
    if id<0 then return "NONE" end
    return GameInfo.Technologies[id].TechnologyType
end)
read("overview.civic",function()
    local id=player:GetCulture():GetProgressingCivic()
    if id<0 then return "NONE" end
    return GameInfo.Civics[id].CivicType
end)
local pop,nc,nu=0,0,0
for _,c in player:GetCities():Members() do
    nc=nc+1; pop=pop+c:GetPopulation()
    local k="cities."..c:GetID().."."
    put(k.."name",Locale.Lookup(c:GetName())); put(k.."population",c:GetPopulation())
    read(k.."food_surplus",function() return c:GetGrowth():GetFoodSurplus() end)
    read(k.."production_hash",function() return c:GetBuildQueue():GetCurrentProductionTypeHash() end)
    read(k.."loyalty_per_turn",function() return c:GetCulturalIdentity():GetLoyaltyPerTurn() end)
end
for _,u in player:GetUnits():Members() do
    nu=nu+1
    local k="units."..u:GetID().."."
    read(k.."type",function() return GameInfo.Units[u:GetType()].UnitType end)
    put(k.."x",u:GetX()); put(k.."y",u:GetY())
    read(k.."hp",function() return u:GetMaxDamage()-u:GetDamage() end)
    read(k.."moves",function() return u:GetMovesRemaining() end)
end
put("overview.population",pop); put("overview.city_count",nc); put("overview.unit_count",nu)
read("automation.auto_end_turn",function() return UserConfiguration.IsAutoEndTurn() end)
read("automation.auto_production_queue",function() return UserConfiguration.IsAutoProdQueueEnabled() end)
local function blocker(bt)
    if bt==nil then return nil end
    if bt==EndTurnBlockingTypes.NO_ENDTURN_BLOCKING then return "NONE" end
    for name,id in pairs(EndTurnBlockingTypes) do if id==bt then return name end end
    return "UNKNOWN_"..tostring(bt)
end
read("first_blocker",function() return blocker(NotificationManager.GetFirstEndTurnBlocking(me)) end)
local all=safe(function() return NotificationManager.GetAllEndTurnBlocking(me) end)
put("blockers_available",all~=nil)
if all then for i,bt in pairs(all) do put("blocking."..i,blocker(bt)) end end
local notices=safe(function() return NotificationManager.GetList(me) end)
put("notifications_available",notices~=nil)
if notices then for _,id in ipairs(notices) do
    local e=safe(function() return NotificationManager.Find(me,id) end)
    local dismissed=safe(function() return e:IsDismissed() end)
    if dismissed==false then
        local k="notifications."..id.."."
        read(k.."type",function() return e:GetTypeName() end)
        read(k.."message",function() return e:GetMessage() end)
        read(k.."turn",function() return e:GetAddedTurn() end)
        read(k.."blocker",function() return blocker(e:GetEndTurnBlocking()) end)
    elseif dismissed==nil then put("notifications_available",false) end
end end
read("victory.science_enabled",function() return Game.IsVictoryEnabled(GameInfo.Victories.VICTORY_TECHNOLOGY.Index) end)
read("victory.diplomatic_enabled",function() return Game.IsVictoryEnabled(GameInfo.Victories.VICTORY_DIPLOMATIC.Index) end)
read("victory.diplomatic_needed",function() return tonumber(GlobalParameters.DIPLOMATIC_VICTORY_POINTS_REQUIRED) end)
for i=0,62 do
    local p=Players[i]
    if (i==me or safe(function() return player:GetDiplomacy():HasMet(i) end)==true) and p and p:IsAlive() and p:IsMajor() then
        local k="victory.players."..i.."."
        read(k.."science",function() return p:GetStats():GetScienceVictoryPoints() end)
        read(k.."science_needed",function() return p:GetStats():GetScienceVictoryPointsTotalNeeded() end)
        read(k.."diplomatic",function() return p:GetStats():GetDiplomaticVictoryPoints() end)
    end
end
'''

_POLICY_AUDIT = r'''
local culture=safe(function() return player:GetCulture() end)
local count=safe(function() return culture:GetNumPolicySlots() end)
put('overview.policy_slots',count)
if type(count)=='number' then for i=0,count-1 do
    read('overview.policies.'..i,function()
        local id=culture:GetSlotPolicy(i)
        if id==-1 then return 'EMPTY' end
        return GameInfo.Policies[id].PolicyType
    end)
end end
for _,u in player:GetUnits():Members() do
    read('overview.movement_caps.'..u:GetID(),function() return u:GetMaxMoves() end)
end
for _,city in player:GetCities():Members() do
    local routes=safe(function() return city:GetTrade():GetOutgoingRoutes() end)
    put('overview.route_readable.'..city:GetID(),type(routes)=='table')
    if type(routes)=='table' then for _,route in ipairs(routes) do
        if route.OriginCityPlayer==me and route.TraderUnitID and type(route.OriginYields)=='table' then
            local k='overview.routes.'..route.TraderUnitID..'.'
            put(k..'origin_id',city:GetID())
            -- Foreign destination details are not needed for a yield audit.
            if route.DestinationCityPlayer==me then put(k..'domestic_destination_id',route.DestinationCityID) end
            for _,y in ipairs(route.OriginYields) do
                local name=safe(function() return GameInfo.Yields[y.YieldIndex].YieldType end)
                if name then put(k..name,y.Amount) end
            end
        end
    end end
end
'''

_CITY_QUERY = r'''
local c=nil
for _,city in player:GetCities():Members() do if city:GetID()==CITY_ID then c=city; break end end
put("found",c~=nil)
if not c then return end
put("city_id",c:GetID()); put("name",Locale.Lookup(c:GetName()))
put("x",c:GetX()); put("y",c:GetY()); put("population",c:GetPopulation())
yields("",c,true)
local cr=safe(function() return c:GetReligion() end)
local maj=safe(function() return cr:GetMajorityReligion() end)
read('religion.outgoing_pressure',function() return cr:GetPressureFromCity() end)
put('religion.majority_id',maj)
if type(maj)=='number' then put('religion.has_majority',maj>0) end
local faiths=safe(function() return cr:GetReligionsInCity() end)
put('religion.breakdown_available',type(faiths)=='table')
if type(faiths)=='table' then for _,faith in pairs(faiths) do
    local id=faith.Religion
    if type(id)=='number' and id>0 then
        local k='religion.by_id.'..id..'.'
        read(k..'name',function() return Game.GetReligion():GetName(id) end)
        put(k..'followers',faith.Followers)
        put(k..'lifetime_pressure',faith.Pressure)
        read(k..'pressure_per_turn',function() return cr:GetTotalPressureOnCity(id) end)
    end
end end
local g=c:GetGrowth()
for _,name in ipairs({"Food","FoodSurplus","GrowthThreshold","TurnsUntilGrowth","Amenities","AmenitiesNeeded",
                      "Housing","HousingFromWater","HousingFromBuildings","HousingFromImprovements","HousingFromDistricts",
                      "HousingFromCivics","AmenitiesFromLuxuries","AmenitiesFromEntertainment","AmenitiesFromReligion",
                      "AmenitiesFromCivics","AmenitiesFromDistricts","AmenitiesFromImprovements"}) do
    read("growth."..name,function() return g["Get"..name](g) end)
end
read("loyalty",function() return c:GetCulturalIdentity():GetLoyalty() end)
read("loyalty_per_turn",function() return c:GetCulturalIdentity():GetLoyaltyPerTurn() end)
local pressure=safe(function() return c:GetCulturalIdentity():GetIdentitySourcesDetailedBreakdown() end)
put("loyalty_sources_available",pressure~=nil)
if pressure then for i,item in ipairs(pressure) do
    local source,value=next(item)
    put("loyalty_sources."..i..".source",source); put("loyalty_sources."..i..".value",value)
end end
read("power.required",function() return c:GetPower():GetRequiredPower() end)
read("power.free",function() return c:GetPower():GetFreePower() end)
read("power.temporary",function() return c:GetPower():GetTemporaryPower() end)
read("power.fully_powered",function() return c:GetPower():IsFullyPowered() end)
local q=c:GetBuildQueue()
put("queue_size",q:GetSize())
read("production_hash",function() return q:GetCurrentProductionTypeHash() end)
if q:GetSize()>0 then
    local hash=safe(function()return q:GetCurrentProductionTypeHash()end)
    local item=nil
    for _,kind in ipairs({'Unit','Building','District','Project'}) do
        local row=safe(function()return GameInfo[kind..'s'][hash]end)
            if row and row[kind..'Type'] then
            item=row[kind..'Type'];put('production_detail.item',item)
            local costKey=kind
            if kind=='Unit' then
                local formation=safe(function() return q:GetCurrentProductionTypeModifier() end)
                put('production_detail.formation',formation)
                if MilitaryFormationTypes and formation~=nil then
                    if formation==MilitaryFormationTypes.CORPS_FORMATION then costKey='UnitCorps'
                    elseif formation==MilitaryFormationTypes.ARMY_FORMATION then costKey='UnitArmy' end
                else costKey=nil end
            end
            local cost=safe(function() return q['Get'..costKey..'Cost'](q,row.Index) end)
            local progress=safe(function() return q['Get'..kind..'Progress'](q,row.Index) end)
            put('production_detail.cost',cost);put('production_detail.progress',progress)
            if type(cost)=='number' and cost>0 and type(progress)=='number' and progress>=0 then
                put('production_detail.remaining',math.max(0,cost-progress))
            end
            break
        end
    end
    read('turns_left',function() if item then return q:GetTurnsLeft(item) end; return q:GetTurnsLeft() end)
end
for i=0,q:GetSize()-1 do
    read("queue."..i,function()
        local e=q:GetAt(i)
        if e.UnitType then return GameInfo.Units[e.UnitType].UnitType end
        if e.BuildingType then return GameInfo.Buildings[e.BuildingType].BuildingType end
        if e.DistrictType then return GameInfo.Districts[e.DistrictType].DistrictType end
        if e.ProjectType then return GameInfo.Projects[e.ProjectType].ProjectType end
    end)
end
for _,d in c:GetDistricts():Members() do
    local k="districts."..d:GetX()..","..d:GetY().."."
    read(k.."type",function() return GameInfo.Districts[d:GetType()].DistrictType end)
    read(k.."pillaged",function() return d:IsPillaged() end)
end
local b=c:GetBuildings()
for row in GameInfo.Buildings() do
    if b:HasBuilding(row.Index) then
        read("buildings."..row.BuildingType..".pillaged",function() return b:IsPillaged(row.Index) end)
    end
end
local targets=safe(function()
    local args={}; args[CityCommandTypes.PARAM_MANAGE_CITIZEN]=true
    return CityManager.GetCommandTargets(c,CityCommandTypes.MANAGE,args)
end)
local locks={}
if targets then
    local indexes=targets[CityCommandResults.PLOTS]
    local locked=targets[CityCommandResults.LOCKED_CITIZENS]
    if indexes and locked then for i,index in pairs(indexes) do locks[index]=locked[i] end end
end
local plots=safe(function() return Map.GetCityPlots():GetPurchasedPlots(c) end)
put("plots_available",plots~=nil)
if plots then for _,index in pairs(plots) do
    local plot=Map.GetPlotByIndex(index)
    local k="plots."..index.."."
    put(k.."x",plot:GetX()); put(k.."y",plot:GetY())
    read(k.."workers",function() return plot:GetWorkerCount() end)
    put(k.."locked",locks[index])
end end
'''

_TILE_QUERY = r'''
local x,y=X_COORD,Y_COORD
local w,h=Map.GetGridSize()
if x>=w or y>=h then put("visibility","out_of_bounds"); return end
local plot=Map.GetPlot(x,y)
if not plot or plot:GetX()~=x or plot:GetY()~=y then put("visibility","out_of_bounds"); return end
local index=plot:GetIndex()
put("index",index); put("x",x); put("y",y)
local visible=safe(function() return PlayersVisibility[me]:IsVisible(index) end)
local revealed=safe(function() return PlayersVisibility[me]:IsRevealed(index) end)
if visible~=true then
    if visible==nil or revealed==nil then put("visibility","unknown")
    elseif revealed then put("visibility","revealed") else put("visibility","unexplored") end
    return
end
put("visibility","visible")
put("owner",plot:GetOwner())
read("terrain",function() return GameInfo.Terrains[plot:GetTerrainType()].TerrainType end)
read("feature",function() local i=plot:GetFeatureType(); if i<0 then return "NONE" end; return GameInfo.Features[i].FeatureType end)
read("improvement",function() local i=plot:GetImprovementType(); if i<0 then return "NONE" end; return GameInfo.Improvements[i].ImprovementType end)
read("resource",function()
    local row=GameInfo.Resources[plot:GetResourceType()]
    if row and player:GetResources():IsResourceVisible(row.Hash) then return row.ResourceType end
end)
read("river",function() return plot:IsRiver() end)
read("fresh_water",function() return plot:IsFreshWater() end)
if plot:GetOwner()==me then read("workers",function() return plot:GetWorkerCount() end) end
yields("",plot,false)
'''


def _number(v):
    return type(v) in (int, float) and math.isfinite(v)


def _parse(lines):
    result = {}
    for line in lines:
        if not line.startswith("OBS|"):
            continue
        _, path, kind, raw = line.split("|", 3)
        value = None
        if kind == "number":
            value = int(raw) if re.fullmatch(r"-?\d+", raw) else float(raw)
            if not _number(value):
                value = None
        elif kind == "boolean" and raw in ("true", "false"):
            value = raw == "true"
        elif kind == "string":
            value = raw
        *keys, leaf = path.split(".")
        dst = result
        for key in keys:
            dst = dst.setdefault(key, {})
        dst[leaf] = value
    return result


class _Drift(Exception):
    pass


def _probe(api, session, query, state="InGame"):
    row = _parse(api.lua(_BASE + query, state=state))
    if "turn" not in row or row.get("player") is None:
        raise ValueError(f"{state}: 未收到有效观察记录")
    turn = row.pop("turn")
    if turn is None and state != "InGame":
        raise ValueError(f"{state}: 无法核对核心回合")
    if (turn is not None and turn != session["turn"]) or row.pop("player") != session["player"]:
        raise _Drift
    session.setdefault("_turn_checks", {})[state] = turn is not None
    return row


def _identity(session):
    return {k: session.get(k) for k in ("boot", "run", "gameSeed", "mapSeed", "leader", "player", "ruleset")}


def _capture(api, collect, run=None, expected=None):
    get_session = api.session if run is None else lambda: api.require_lab(run)
    start = get_session()
    identity = _identity(start)
    if expected is not None and identity != expected:
        raise ValueError("当前对局与快照不符")
    for _ in range(2):
        if (start.get("phase") not in {"PLAYER_TURN", "AI_TURN", "GAME_OVER"}
                or type(start.get("turn")) is not int or type(start.get("player")) is not int or start["player"] < 0):
            raise ValueError(f"无可识别的本地玩家回合：{start.get('phase')}")
        try:
            sample = start.copy()
            data = collect(sample)
        except _Drift:
            data = None
        end = get_session()
        if identity != _identity(end):
            raise ValueError("采集时对局身份发生变化，已丢弃")
        if data is not None and end.get("turn") == start["turn"] and end.get("phase") == start.get("phase"):
            checks = sample.get("_turn_checks", {})
            return {"game": identity, "turn": start["turn"], "phase": start.get("phase"),
                    "turn_check": "session_and_probe" if checks and all(checks.values()) else "session_only",
                    "probe_turn_available": checks,
                    "observed_at": datetime.now(timezone.utc).isoformat(), **data}
        start = end
    raise ValueError("采集期间回合或阶段不稳定，已丢弃两次读数")


def _city(api, session, city_id):
    row = _probe(api, session, _CITY_QUERY.replace("CITY_ID", str(city_id)))
    if not row.pop("found", False) or row.get("city_id") != city_id:
        raise ValueError("未找到该本地城市，请使用完整 city_id")
    return row


def _tile(api, session, x, y):
    query = _TILE_QUERY.replace("X_COORD", str(x)).replace("Y_COORD", str(y))
    rows, errors = {}, {}
    for state in ("GameCore_Tuner", "InGame"):
        if state=='GameCore_Tuner' and getattr(api,'player_view',False) is True:
            rows[state]=None
            continue
        try:
            row = _probe(api, session, query, state)
        except _Drift:
            raise
        except Exception as exc:
            errors[state] = type(exc).__name__
            rows[state] = None
            continue
        if (row.get("x"), row.get("y")) != (x, y) or row.get("index") is None:
            raise ValueError(f"{state} 坐标越界或地块不符")
        rows[state] = row
    core, ui = rows.values()
    if not core and not ui:
        raise ValueError(f"两个上下文均不可用：{errors}")
    if core and ui and core["index"] != ui["index"]:
        raise ValueError("同坐标地块索引不一致")
    # Never expose the other context's current values under fog.
    if any(row and row.get("visibility") != "visible" for row in rows.values()):
        for row in rows.values():
            if row:
                for key in set(row) - {"x", "y", "index", "visibility"}:
                    del row[key]
    delta = {}
    for name in ("food", "production", "gold", "science", "culture", "faith"):
        a, b = [(r or {}).get("yields", {}).get(name) for r in (core, ui)]
        delta[name] = b - a if _number(a) and _number(b) else None
    return {"x": x, "y": y, **rows, "InGame_minus_GameCore": delta, "errors": errors}


def _performance(api, player_id=None):
    snapshot = api.get("/api/test/ai-observation")["snapshot"]
    # Only fields read directly by build_diary_full_query. Its optional faith,
    # favor, loyalty, etc. can collapse missing methods into hard-coded zeros.
    keys = ("pid", "civ", "leader", "score", "cities", "pop", "science", "culture", "gold",
            "gold_per_turn", "military", "techs_completed", "civics_completed", "sci_vp",
            "diplo_vp", "tourism", "religion_cities")
    result = {}
    for p in snapshot["players"]:
        pid = p["pid"]
        if player_id is not None and player_id != pid:
            continue
        row = {k: p.get(k) for k in keys}
        production = [c.get("production") for c in snapshot["cities"] if c["pid"] == pid]
        row["production"] = (sum(production) if len(production) == row["cities"]
                             and all(map(_number, production)) else None)
        pop = row["pop"]
        for key in ("science", "culture", "production"):
            row[key + "_per_pop"] = (round(row[key] / pop, 3) if _number(row[key])
                                     and _number(pop) and pop > 0 else None)
        result[str(pid)] = row
    if not result:
        raise ValueError("全知读数中没有匹配的存活主要文明")
    return result


def _diff(old, new, prefix=""):
    for key in sorted(old.keys() | new.keys()):
        path = prefix + key
        a, b = old.get(key), new.get(key)
        if isinstance(a, dict) and isinstance(b, dict):
            yield from _diff(a, b, path + ".")
        elif a != b or type(a) != type(b) or key not in old or key not in new:
            kind = ("not_observed_before" if key not in old else "not_observed_after" if key not in new
                    else "unknown" if a is None or b is None else "changed")
            yield {"path": path, "before": a, "after": b, "kind": kind,
                   "delta": b - a if _number(a) and _number(b) else None}


def _db(api):
    api.data.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(api.data / "observations.sqlite3")
    db.execute("CREATE TABLE IF NOT EXISTS turns (game TEXT, turn INTEGER, data TEXT, PRIMARY KEY(game,turn))")
    db.execute("CREATE TABLE IF NOT EXISTS heads (game TEXT PRIMARY KEY, branch INTEGER, last_turn INTEGER)")
    db.execute("CREATE TABLE IF NOT EXISTS watches (id TEXT PRIMARY KEY, data TEXT)")
    return db


def _dump(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, allow_nan=False)


def _stable(game):
    return bool(game["run"] or game["boot"]) or all(_number(game[k]) for k in ("gameSeed", "mapSeed"))


def _history_key(db, brief):
    # After a load back to an earlier turn, old future observations belong to
    # another timeline. Preserve them without merging their events into this one.
    game = _dump([brief["game"], brief["perspective"]])
    head = db.execute("SELECT branch,last_turn FROM heads WHERE game=?", (game,)).fetchone()
    rewind = head is not None and brief["turn"] < head[1]
    branch = head[0] + int(rewind) if head else 0
    brief.update(branch=branch, rewind_detected=rewind)
    db.execute("INSERT OR REPLACE INTO heads VALUES (?,?,?)", (game, branch, brief["turn"]))
    return f"{game}:{branch}"


def _warnings(state):
    risks, alerts = [], []
    overview = state["overview"]
    income = overview.get("gold_per_turn")
    if _number(income) and income < 0:
        risks.append({"metric": "gold_per_turn", "value": income})
    for cid, city in state.get("cities", {}).items():
        for key in ("food_surplus", "loyalty_per_turn"):
            if _number(city.get(key)) and city[key] < 0:
                risks.append({"city_id": int(cid), "metric": key, "value": city[key]})
    victory = state.get("victory", {})
    for pid, row in victory.get("players", {}).items():
        for key in ("science", "diplomatic"):
            value = row.get(key)
            needed = row.get("science_needed") if key == "science" else victory.get("diplomatic_needed")
            if (victory.get(key + "_enabled") is True and _number(value) and _number(needed)
                    and needed > 0 and value >= needed * 0.8):
                alerts.append({"player_id": int(pid), "metric": key, "value": value, "needed": needed})
    return risks, alerts


def _brief(api, args):
    perspective = args.get("perspective", "player")
    lab = perspective == "developer"
    if lab and not args.get("run"):
        raise ValueError("developer 需要独立测试局 run")

    def collect(session):
        row = _probe(api, session, _BRIEF)
        if not row.get("overview"):
            raise ValueError("简报缺失概览")
        if lab:
            row["performance"] = _performance(api)
        return row

    brief = _capture(api, collect, args.get("run") if lab else None)
    brief["perspective"] = perspective
    brief["sources"] = {"player": "InGame", "victory": "InGame: self + met, science/diplomatic >= 80%"}
    if lab:
        brief["sources"]["performance"] = "/api/test/ai-observation"
    brief["risks"], brief["victory_alerts"] = _warnings(brief)
    events = [{"id": nid, **e} for nid, e in brief.pop("notifications", {}).items()]
    blocking = [brief.get("first_blocker"), *brief.pop("blocking", {}).values(),
                *(event.get("blocker") for event in events)]
    blockers = [name for name in blocking if name and name != "NONE"]
    brief.update(blockers=list(dict.fromkeys(blockers)), events=events, active_event_ids=[e["id"] for e in events],
                 blockers_seen=sorted(set(blockers)), changes=None, baseline_turn=None,
                 automation_actions=None, persisted=False)
    if not brief.get("blockers_available") and not blockers:
        brief["blockers"] = None
    if not brief.get("notifications_available"):
        brief["active_event_ids"] = None
    since, turn = args.get("since"), brief["turn"]
    if since is not None and since > turn:
        raise ValueError("since 不能晚于当前回合")
    if not _stable(brief["game"]):
        brief["history_status"] = "unknown_game"
        return brief
    with closing(_db(api)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        game = _history_key(db, brief)
        current = db.execute("SELECT data FROM turns WHERE game=? AND turn=?", (game, turn)).fetchone()
        if current:
            prior = json.loads(current[0])
            brief["events"] = prior["events"] + [e for e in events if e not in prior["events"]]
            brief["blockers_seen"] = sorted(set(prior["blockers_seen"] + blockers))
        if since is None:
            row = db.execute("SELECT data FROM turns WHERE game=? AND turn<? ORDER BY turn DESC LIMIT 1",
                             (game, turn)).fetchone()
        else:
            row = db.execute("SELECT data FROM turns WHERE game=? AND turn=?", (game, since)).fetchone()
        brief["history_status"] = "compared" if row else "baseline_missing" if since is not None else "first_observation"
        if row:
            before = json.loads(row[0])
            brief["baseline_turn"] = before["turn"]
            keys = ("overview", "cities", "units", "blockers", "automation", "victory", "performance")
            brief["changes"] = list(_diff({k: before.get(k) for k in keys}, {k: brief.get(k) for k in keys}))
        brief["persisted"] = True
        db.execute("INSERT OR REPLACE INTO turns VALUES (?,?,?)", (game, turn, _dump(brief)))
        if since is not None:
            # Read only observed turns. Do not infer an empty event list for a skipped turn.
            interval = []
            for (data,) in db.execute("SELECT data FROM turns WHERE game=? AND turn>? AND turn<=? ORDER BY turn",
                                      (game, since, turn)):
                item = json.loads(data)
                interval.append({k: item.get(k) for k in ("turn", "observed_at", "events", "blockers_seen",
                                                     "notifications_available", "blockers_available")})
            brief["observations_since"] = interval
            brief["unsampled_turn_count"] = turn - since - len(interval)
    return brief


def _target(args):
    coord = "x" in args or "y" in args
    scope = args.get("scope", "tile" if coord else "city" if "city_id" in args else "empire")
    if scope == "tile" and not {"x", "y"} <= args.keys():
        raise ValueError("tile 需要 x 和 y")
    if ((scope != "tile" and coord) or (scope == "city" and "city_id" not in args)
            or (scope == "empire" and "city_id" in args)):
        raise ValueError("scope 与 city_id 或 x,y 不匹配")
    return {"scope": scope, **{k: args[k] for k in ("x", "y", "city_id") if k in args}}


def _watch(api, target, notes, expected=None):
    def collect(session):
        values = {}
        if target["scope"] == "empire":
            values["empire"] = _probe(api, session, _BRIEF + _POLICY_AUDIT)["overview"]
        if target["scope"] == "tile":
            values["tile"] = _tile(api, session, target["x"], target["y"])
        if "city_id" in target:
            values["city"] = _city(api, session, target["city_id"])
        return {"state": values}

    snap = _capture(api, collect, expected=expected)
    if not _stable(snap["game"]):
        raise ValueError("缺少 run、boot 或双种子，无法隔离保存快照")
    snap.update(snapshot_id=uuid4().hex, target=target, notes=notes, perspective="player",
                player_only=getattr(api,'player_view',False) is True)
    with closing(_db(api)) as db, db:
        db.execute("INSERT INTO watches VALUES (?,?)", (snap["snapshot_id"], _dump(snap)))
    return snap


def _load(api, sid):
    with closing(_db(api)) as db:
        row = db.execute("SELECT data FROM watches WHERE id=?", (sid,)).fetchone()
    if not row:
        raise ValueError("未知快照 ID")
    snap = json.loads(row[0])
    # A saved target eventually becomes numeric Lua literals; validate disk
    # input just as strictly as an MCP argument, even for a local database.
    _validate("watch_effect", snap["target"])
    if snap["snapshot_id"] != sid or _target(snap["target"]) != snap["target"]:
        raise ValueError("快照标识或目标不一致")
    return snap


def _compare(api, args):
    before = _load(api, args["before"])
    if getattr(api,'player_view',False) is True:
        s=api.session()
        if not before.get('player_only') or before['game']!=_identity(s) or before['turn']>s.get('turn',-1):
            raise ValueError('不是本局已观测的玩家快照')
    after = (_load(api, args["after"]) if "after" in args else
             _watch(api, before["target"], before["notes"], before["game"]))
    if getattr(api,'player_view',False) is True and (not after.get('player_only') or after['turn']>api.session().get('turn',-1)):
        raise ValueError('不允许跨视角或读取未来快照')
    if before["game"] != after["game"] or before["target"] != after["target"]:
        raise ValueError("快照不属于同一对局或观察目标")
    return {"before": before, "after": after, "turn_delta": after["turn"] - before["turn"],
            "changes": list(_diff(before["state"], after["state"])), "causality_verified": False}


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


def dispatch(name, args, api) -> dict:
    _validate(name, args)
    if name == "get_turn_brief":
        return _brief(api, args)
    if name == "inspect_city":
        return _capture(api, lambda s: {"source": "InGame", "city": _city(api, s, args["city_id"])})
    if name == "inspect_tile":
        return _capture(api, lambda s: {"tile": _tile(api, s, args["x"], args["y"])})
    if name == "get_civilization_performance":
        return _capture(api, lambda s: {"source": "/api/test/ai-observation", "perspective": "developer",
                        "players": _performance(api, args.get("player_id"))}, args["run"])
    if name == "watch_effect":
        return _watch(api, _target(args), {k: args[k] for k in _NOTES if k in args})
    return _compare(api, args)
