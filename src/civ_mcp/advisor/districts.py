"""Read-only district placement and multi-city site planning advisor.

The observation phase follows the shipped game UI logic in
``Base/Assets/UI/AdjacencyBonusSupport.lua`` (GetAdjacentYieldBonusString):

* only the local player's InGame view is read (``_capture`` + ``_probe``);
* candidates come from the engine's own placement targets
  (``CityManager.GetOperationTargets``) and, for tiles that must first be
  bought, from the purchase targets filtered with ``plot:CanHaveDistrict``;
* only plots visible to the local player are reported;
* water plots are never filtered out, and unique districts are looked up by
  their real DistrictType (with an optional replacement fallback);
* for each candidate ``plot:GetAdjacencyYield(me, cityId, dist.Index, yield)``
  and ``plot:GetAdjacencyBonusTooltip(...)`` are read for the yield range
  YIELD_FOOD..YIELD_FAITH.  The base script's special case for districts with
  ``OnePerCity == false`` (tooltip index 0) is reproduced too.

No game command is ever sent: the module only calls ``api.lua`` through
``_probe`` and never asks for writes, players other than the local player or
the developer/Tuner view.

The pure planner then combines 1..6 requests, excludes reserved tiles and
tile conflicts, reports measured current adjacency yields and development
costs, and adds a clearly separated *hypothetical* future mutual adjacency
increment derived from the current ``GameInfo`` rule rows.  The search is
bounded by per-request candidate caps, an exhaustive cap and a beam fallback.
"""

from __future__ import annotations

import itertools
import math
import re
from typing import Any

from civ_mcp.plus.plus_observe import _capture, _probe

__all__ = ["district_plan"]

MAX_REQUESTS = 6
MAX_CANDIDATES_PER_REQUEST = 20
SEARCH_CANDIDATES_PER_REQUEST = 10
MAX_SEARCH_COMBINATIONS = 5000
BEAM_WIDTH = 48
MAX_PLANS = 5

YIELD_KEYS = ("food", "production", "gold", "science", "culture", "faith")
_DISTRICT_RE = re.compile(r"^DISTRICT_[A-Za-z0-9_]{1,120}$")
_MAX_COORD = 2147483647
_REQUEST_KEYS = frozenset({"city_id", "district_type"})
_RESERVED_KEYS = frozenset({"x", "y"})

_LIMITATIONS = [
    "只读本地玩家视角 InGame；未揭示/迷雾地块不进入候选，隐藏目标数见各请求 hidden_targets_excluded。",
    "候选来自引擎可放置目标（CityManager.GetOperationTargets）、以及可购买且通过 plot:CanHaveDistrict 的可见地块；后者仍需先购买地块。",
    "当前收益是快照时刻 GetAdjacencyYield / GetAdjacencyBonusTooltip 的引擎读数；供水、住房等非产出相邻效果只保留 tooltip 文本，未折算为产出。",
    "未来互相邻接增量只是按当前 GameInfo.District_Adjacencies / Adjacency_YieldChanges 规则（及当前科技/市政先决与过期状态）推算的假设，不是游戏实测；未考虑政策、万神殿、总督、奇观、城邦等动态修正。",
    "未来增量只计算已请求区域之间的互相影响；未计算新建区域对未请求的既有区域的影响，也未计算区域建成后的其他产出。",
    "多请求组合只排除同一地块坐标冲突与 reserved；未建模一城一区重复请求、互斥区域、同时开工限制等上层规则，若请求本身违反游戏规则，引擎仍可能拒绝落位。",
    "候选按当前收益排序后截断，搜索按上限与束宽限制；非穷举结果不保证全局最优，search 字段给出是否穷举与已评估数量。",
    "开发代价给出当前生产花费、金币/信仰购买询价、买地花费和占用前地块产出；未估算回合数、政策变化的动态成本，也把它与相邻收益分开列示。",
    "任何缺失 API 或不可判定规则保留为 null 并列入 unknowns/unmodeled，不猜测数值。",
]


def _num(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _clean_num(value: Any) -> Any:
    if not _num(value):
        return None
    f = float(value)
    if f.is_integer():
        return int(f)
    return f


def _bool_or_none(value: Any) -> Any:
    if isinstance(value, bool):
        return value
    if value in (0, 1) and not isinstance(value, bool):
        return bool(value)
    return None


def _yield_key(value: Any) -> Any:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if text.upper().startswith("YIELD_"):
        text = text[6:]
    text = text.lower()
    if not re.fullmatch(r"[a-z0-9_]+", text):
        return None
    return text


def _validate_requests(requests: Any) -> list[dict]:
    if not isinstance(requests, (list, tuple)):
        raise ValueError("requests 必须是 1-6 项的列表")
    if not 1 <= len(requests) <= MAX_REQUESTS:
        raise ValueError(f"requests 数量必须在 1-{MAX_REQUESTS} 之间")
    normalized: list[dict] = []
    for index, item in enumerate(requests):
        if not isinstance(item, dict) or set(item.keys()) != _REQUEST_KEYS:
            raise ValueError(f"requests[{index}] 必须且只能包含 city_id、district_type")
        city_id = item.get("city_id")
        if not isinstance(city_id, int) or isinstance(city_id, bool) or not 0 <= city_id <= _MAX_COORD:
            raise ValueError(f"requests[{index}].city_id 必须是 int 且在 0..{_MAX_COORD}")
        district_type = item.get("district_type")
        if not isinstance(district_type, str) or not _DISTRICT_RE.fullmatch(district_type):
            raise ValueError(f"requests[{index}].district_type 必须是 DISTRICT_ 开头的类型名（仅 A-Z a-z 0-9 _）")
        normalized.append({"city_id": city_id, "district_type": district_type})
    return normalized


def _validate_reserved(reserved: Any) -> list[dict]:
    if reserved is None:
        return []
    if not isinstance(reserved, (list, tuple)):
        raise ValueError("reserved 必须是 {x:int,y:int} 列表")
    seen: set[tuple[int, int]] = set()
    normalized: list[dict] = []
    for index, item in enumerate(reserved):
        if not isinstance(item, dict) or set(item.keys()) != _RESERVED_KEYS:
            raise ValueError(f"reserved[{index}] 必须且只能包含 x、y")
        x, y = item.get("x"), item.get("y")
        for name, value in (("x", x), ("y", y)):
            if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= _MAX_COORD:
                raise ValueError(f"reserved[{index}].{name} 必须是 int 且在 0..{_MAX_COORD}")
        key = (x, y)
        if key not in seen:
            seen.add(key)
            normalized.append({"x": x, "y": y})
    return normalized


# The Lua query is appended to plus_observe._BASE, so put/read/safe/me/player
# already exist in scope.  Only validated integers and [A-Z0-9_] types are
# substituted into the template; there is no arbitrary Lua or reflection.
_QUERY_TEMPLATE = r'''
local __cityId = __CITY_ID__
local __wantType = "__DISTRICT_TYPE__"

local function __findCity(id)
    local __ok, __cityRow = pcall(function()
        local __found = nil
        for _, c in player:GetCities():Members() do
            if c:GetID() == id then __found = c; break end
        end
        return __found
    end)
    if not __ok then return nil end
    return __cityRow
end

local function __infoName(info, idx, field)
    if idx == nil or type(idx) ~= "number" or idx < 0 then return nil end
    local row = safe(function() return info[idx] end)
    if row == nil then return nil end
    return row[field]
end

local function __bool(v)
    return v == true or v == 1
end

local __city = __findCity(__cityId)
if __city == nil then
    put("status", "city_not_found")
    return
end

put("status", "ok")
put("city.id", __city:GetID())
put("city.name", safe(function() return Locale.Lookup(__city:GetName()) end))
put("city.x", __city:GetX())
put("city.y", __city:GetY())

local __requested = nil
for __row in GameInfo.Districts() do
    if __row.DistrictType == __wantType then __requested = __row; break end
end
if __requested == nil then
    put("status", "district_not_found")
    return
end
put("requested.type", __requested.DistrictType)
put("requested.index", __requested.Index)

local __bq = safe(function() return __city:GetBuildQueue() end)
local function __getTargets(drow)
    local ok, res = pcall(function()
        return CityManager.GetOperationTargets(__city, CityOperationTypes.BUILD,
            {[CityOperationTypes.PARAM_DISTRICT_TYPE] = drow.Hash})
    end)
    if not ok or type(res) ~= "table" then return nil end
    local lots = res[CityOperationResults.PLOTS]
    if type(lots) ~= "table" then return nil end
    return lots
end
local function __canProduce(drow)
    if __bq == nil then return nil end
    local ok, val = pcall(function() return __bq:CanProduce(drow.Hash, true) end)
    if not ok or val == nil then return nil end
    return val == true or val == 1
end

-- Prefer the requested type.  If a civilization's unique replacement is the
-- only producible/placeable form (e.g. DISTRICT_HANSA replacing
-- DISTRICT_INDUSTRIAL_ZONE), fall back to it and report resolved_unique=true.
local __replacementCandidates = {}
pcall(function()
    for __row in GameInfo.DistrictReplaces() do
        if __row.ReplacesDistrictType == __requested.DistrictType then
            local __candRow = GameInfo.Districts[__row.CivUniqueDistrictType]
            if __candRow ~= nil then
                local __cp = __getTargets(__candRow)
                if __canProduce(__candRow) == true and __cp ~= nil and #__cp > 0 then
                    __replacementCandidates[#__replacementCandidates + 1] = {row = __candRow, plots = __cp}
                end
            end
        end
    end
end)

local __effective = __requested
local __plots = __getTargets(__requested)
local __can = __canProduce(__requested)
if ((__can == false) or (__plots == nil) or (#__plots == 0)) and #__replacementCandidates > 0 then
    __effective = __replacementCandidates[1].row
    __plots = __replacementCandidates[1].plots
    __can = true
end

put("effective.type", __effective.DistrictType)
put("effective.index", __effective.Index)
put("effective.hash", __effective.Hash)
put("effective.cost", __effective.Cost)
put("effective.one_per_city", __effective.OnePerCity)
put("effective.requires_placement", __effective.RequiresPlacement)
put("effective.resolved_unique", __effective.DistrictType ~= __requested.DistrictType)
put("can_produce", __can)
put("engine_target_count", __plots ~= nil and #__plots or 0)
pcall(function()
    for __row in GameInfo.DistrictReplaces() do
        if __row.CivUniqueDistrictType == __effective.DistrictType then
            put("effective.replaces", __row.ReplacesDistrictType)
            break
        end
    end
end)

local __prodCost = nil
if __bq ~= nil then __prodCost = safe(function() return __bq:GetProductionCost(__effective.Hash) end) end
put("production_cost", __prodCost)
local __goldIdx = safe(function() return GameInfo.Yields["YIELD_GOLD"].Index end)
local __faithIdx = safe(function() return GameInfo.Yields["YIELD_FAITH"].Index end)
if __goldIdx ~= nil then
    put("gold_purchase_cost", safe(function() return __city:GetGold():GetPurchaseCost(__goldIdx, __effective.Hash) end))
end
if __faithIdx ~= nil then
    put("faith_purchase_cost", safe(function() return __city:GetGold():GetPurchaseCost(__faithIdx, __effective.Hash) end))
end

if __can ~= true then
    put("status", __can == false and "not_producible" or "can_produce_unknown")
    return
end
if __effective.RequiresPlacement ~= nil and not __bool(__effective.RequiresPlacement) then
    put("status", "requires_no_placement")
    return
end

-- Collect engine placeable targets first, then purchase-requiring plots that
-- the engine says can host this district.  Only local-player-visible plots
-- are ever added, and dynamic plot APIs are not called for hidden plots.
local __vis = safe(function() return PlayersVisibility[me] end)
local function __plotVisible(px, py)
    if __vis == nil then return false end
    local ok, val = pcall(function() return __vis:IsVisible(px, py) end)
    return ok and val == true
end
local __hidden = 0
local __ordered = {}
local __seen = {}
local function __addPlot(pid, source)
    if pid == nil or type(pid) ~= "number" or __seen[pid] then return end
    __seen[pid] = true
    __ordered[#__ordered + 1] = {id = pid, source = source}
end
if __plots ~= nil then
    for _, __pid in ipairs(__plots) do __addPlot(__pid, "engine_placeable") end
end
local __purchase = safe(function()
    return CityManager.GetCommandTargets(__city, CityCommandTypes.PURCHASE,
        {[CityCommandTypes.PARAM_PLOT_PURCHASE] = 1})
end)
if __purchase ~= nil and __purchase[CityCommandResults.PLOTS] ~= nil then
    for _, __pid in ipairs(__purchase[CityCommandResults.PLOTS]) do
        if not __seen[__pid] then
            local __pp = safe(function() return Map.GetPlotByIndex(__pid) end)
            if __pp ~= nil then
                local __px = safe(function() return __pp:GetX() end)
                local __py = safe(function() return __pp:GetY() end)
                if __px ~= nil and __py ~= nil then
                    if not __plotVisible(__px, __py) then
                        __hidden = __hidden + 1
                    else
                        local __ok = safe(function() return __pp:CanHaveDistrict(__effective.Index, me, __cityId) end)
                        if __ok == true then __addPlot(__pid, "purchasable") end
                    end
                end
            end
        end
    end
end
put("ordered_target_count", #__ordered)

local __yieldTypeByIndex = {}
local __yieldIndexes = {}
pcall(function()
    for __row in GameInfo.Yields() do
        __yieldTypeByIndex[__row.Index] = __row.YieldType
        __yieldIndexes[#__yieldIndexes + 1] = __row.Index
    end
end)
table.sort(__yieldIndexes)
local __startIdx = safe(function() return GameInfo.Yields["YIELD_FOOD"].Index end)
local __endIdx = safe(function() return GameInfo.Yields["YIELD_FAITH"].Index end)
local __rangeKnown = (__startIdx ~= nil and __endIdx ~= nil)
if not __rangeKnown then
    if #__yieldIndexes > 0 then
        __startIdx = __yieldIndexes[1]
        __endIdx = __yieldIndexes[#__yieldIndexes]
    else
        __startIdx = 0
        __endIdx = -1
    end
end
put("yield_range_known", __rangeKnown)

local __count = 0
for _, __item in ipairs(__ordered) do
    local __plot = safe(function() return Map.GetPlotByIndex(__item.id) end)
    if __plot ~= nil then
        local __px = __plot:GetX()
        local __py = __plot:GetY()
        local __visible = __plotVisible(__px, __py)
        if not __visible then
            __hidden = __hidden + 1
        else
            __count = __count + 1
            local __k = "cand." .. __count .. "."
            put(__k .. "plot_index", __item.id)
            put(__k .. "x", __px)
            put(__k .. "y", __py)
            put(__k .. "source", __item.source)
            put(__k .. "visible", true)
            local __owner = safe(function() return __plot:GetOwner() end)
            put(__k .. "owner", __owner)
            put(__k .. "is_water", safe(function() return __plot:IsWater() end))
            put(__k .. "is_lake", safe(function() return __plot:IsLake() end))
            put(__k .. "is_river", safe(function() return __plot:IsRiver() end))
            put(__k .. "is_coastal_land", safe(function() return __plot:IsCoastalLand() end))
            put(__k .. "is_hills", safe(function() return __plot:IsHills() end))
            put(__k .. "terrain", __infoName(GameInfo.Terrains, safe(function() return __plot:GetTerrainType() end), "TerrainType"))
            put(__k .. "feature", __infoName(GameInfo.Features, safe(function() return __plot:GetFeatureType() end), "FeatureType"))
            put(__k .. "improvement", __infoName(GameInfo.Improvements, safe(function() return __plot:GetImprovementType() end), "ImprovementType"))
            put(__k .. "district", __infoName(GameInfo.Districts, safe(function() return __plot:GetDistrictType() end), "DistrictType"))
            local __resIdx = safe(function() return __plot:GetResourceType() end)
            if __resIdx ~= nil and __resIdx >= 0 then
                local __rrow = safe(function() return GameInfo.Resources[__resIdx] end)
                if __rrow ~= nil then
                    local __rvis = safe(function() return player:GetResources():IsResourceVisible(__rrow.Hash) end)
                    put(__k .. "resource_visible", __rvis)
                    if __rvis == true then put(__k .. "resource", __rrow.ResourceType) end
                end
            end

            for _, __yi in ipairs(__yieldIndexes) do
                local __ytype = __yieldTypeByIndex[__yi]
                local __ykey = __ytype and string.lower(__ytype) or ("yield_" .. tostring(__yi))
                local __yv = safe(function() return __plot:GetYield(__yi) end)
                put(__k .. "tile_yields." .. __ykey, __yv)
            end

            if __owner == me then
                put(__k .. "tile_purchase_cost", 0)
            else
                put(__k .. "tile_purchase_cost", safe(function() return __city:GetGold():GetPlotPurchaseCost(__item.id) end))
            end

            local __adjCount = 0
            local __neighOk = true
            for __dir = 0, 5 do
                local __okAdj, __adj = pcall(function() return Map.GetAdjacentPlot(__px, __py, __dir) end)
                if not __okAdj then
                    __neighOk = false
                elseif __adj ~= nil then
                    local __ax = safe(function() return __adj:GetX() end)
                    local __ay = safe(function() return __adj:GetY() end)
                    if __ax ~= nil and __ay ~= nil then
                        local __slot = __dir + 1
                        put(__k .. "neighbors." .. __slot .. ".x", __ax)
                        put(__k .. "neighbors." .. __slot .. ".y", __ay)
                        if not __plotVisible(__ax, __ay) then
                            -- Hidden neighbours: keep static coordinates only;
                            -- do not read their live district state, and mark
                            -- the existing-district baseline unknown.
                            __neighOk = false
                        else
                            local __didx = safe(function() return __adj:GetDistrictType() end)
                            if __didx ~= nil and __didx >= 0 then
                                __adjCount = __adjCount + 1
                                local __sl = "adjacent_districts." .. __adjCount .. "."
                                put(__k .. __sl .. "x", __ax)
                                put(__k .. __sl .. "y", __ay)
                                local __dtype = __infoName(GameInfo.Districts, __didx, "DistrictType")
                                put(__k .. __sl .. "type", __dtype)
                                local __rep = nil
                                if __dtype ~= nil then
                                    __rep = safe(function()
                                        local __rr = GameInfo.DistrictReplaces[__dtype]
                                        return __rr ~= nil and __rr.ReplacesDistrictType or nil
                                    end)
                                end
                                put(__k .. __sl .. "replaces", __rep)
                            end
                        end
                    else
                        __neighOk = false
                    end
                end
            end
            put(__k .. "neighbors_complete", __neighOk)
            put(__k .. "adjacent_district_count", __neighOk and __adjCount or nil)

            -- Mirror AdjacencyBonusSupport.lua:186-217.  OnePerCity == false
            -- (Neighborhood and similar) uses tooltip index 0 only; all other
            -- districts loop YIELD_FOOD..YIELD_FAITH calling GetAdjacencyYield
            -- and fetch the tooltip for positive bonuses.
            local __onePer = __effective.OnePerCity
            local __special = (__onePer == false or __onePer == 0)
            put(__k .. "adjacency_mode", __special and "tooltip_zero" or "yield_loop")
            if __special then
                local __ok, __tt, __req = pcall(function()
                    return __plot:GetAdjacencyBonusTooltip(me, __cityId, __effective.Index, 0)
                end)
                if __ok then
                    put(__k .. "special_tooltip", __tt)
                    put(__k .. "special_required", __req)
                else
                    put(__k .. "special_tooltip_error", true)
                end
            else
                for __yi = __startIdx, __endIdx do
                    local __yk = __k .. "adj." .. __yi .. "."
                    put(__yk .. "yield_type", __yieldTypeByIndex[__yi])
                    local __ok, __val = pcall(function()
                        return __plot:GetAdjacencyYield(me, __cityId, __effective.Index, __yi)
                    end)
                    if __ok then
                        put(__yk .. "amount", __val)
                        if type(__val) == "number" and __val > 0 then
                            local __ok2, __tt, __req = pcall(function()
                                return __plot:GetAdjacencyBonusTooltip(me, __cityId, __effective.Index, __yi)
                            end)
                            if __ok2 then
                                put(__yk .. "tooltip", __tt)
                                put(__yk .. "required", __req)
                            else
                                put(__yk .. "tooltip_error", true)
                            end
                        end
                    else
                        put(__yk .. "error", true)
                    end
                end
            end
        end
    end
end
put("candidate_count", __count)
put("hidden_candidates", __hidden)

local function __hasTech(name)
    local row = safe(function() return GameInfo.Technologies[name] end)
    if row == nil then return nil end
    return safe(function() return player:GetTechs():HasTech(row.Index) end)
end
local function __hasCivic(name)
    local row = safe(function() return GameInfo.Civics[name] end)
    if row == nil then return nil end
    return safe(function() return player:GetCulture():HasCivic(row.Index) end)
end
local function __ruleActive(r)
    local active, known = true, true
    if r.PrereqTech ~= nil and r.PrereqTech ~= "" then
        local has = __hasTech(r.PrereqTech)
        if has == nil then known = false elseif has ~= true then active = false end
    end
    if r.PrereqCivic ~= nil and r.PrereqCivic ~= "" then
        local has = __hasCivic(r.PrereqCivic)
        if has == nil then known = false elseif has ~= true then active = false end
    end
    if r.ObsoleteTech ~= nil and r.ObsoleteTech ~= "" then
        local has = __hasTech(r.ObsoleteTech)
        if has == nil then known = false elseif has == true then active = false end
    end
    if r.ObsoleteCivic ~= nil and r.ObsoleteCivic ~= "" then
        local has = __hasCivic(r.ObsoleteCivic)
        if has == nil then known = false elseif has == true then active = false end
    end
    return active, known
end

local __ruleCount, __ruleTotal, __ruleMissing = 0, 0, 0
local __ruleSeen = {}
local __yieldChangeById = {}
pcall(function()
    for __r in GameInfo.Adjacency_YieldChanges() do
        if __r.ID ~= nil then __yieldChangeById[__r.ID] = __r end
    end
end)
local __rulesOk = pcall(function()
    for __da in GameInfo.District_Adjacencies() do
        if __da.DistrictType == __effective.DistrictType then
            __ruleTotal = __ruleTotal + 1
            local __aid = __da.YieldChangeId
            if __aid ~= nil and not __ruleSeen[__aid] then
                __ruleSeen[__aid] = true
                local __r = __yieldChangeById[__aid]
                if __r == nil then
                    __ruleMissing = __ruleMissing + 1
                else
                    local __adjDist = __r.AdjacentDistrict
                    if __adjDist == "" then __adjDist = nil end
                    local __other = __bool(__r.OtherDistrictAdjacent)
                    if (__adjDist ~= nil) or __other then
                        __ruleCount = __ruleCount + 1
                        local __rk = "rule." .. __ruleCount .. "."
                        put(__rk .. "id", __r.ID)
                        put(__rk .. "yield_type", __r.YieldType)
                        put(__rk .. "yield_change", __r.YieldChange)
                        put(__rk .. "tiles_required", __r.TilesRequired)
                        put(__rk .. "adjacent_district", __adjDist)
                        put(__rk .. "other_district_adjacent", __other)
                        put(__rk .. "self", __bool(__r.Self))
                        local __active, __known = __ruleActive(__r)
                        put(__rk .. "active", __active)
                        put(__rk .. "known", __known)
                    end
                end
            end
        end
    end
end)
put("rules_probe_ok", __rulesOk)
put("rule_count", __ruleCount)
put("rule_total", __ruleTotal)
put("rule_missing", __ruleMissing)
'''


def _build_query(city_id: int, district_type: str) -> str:
    """Build the read-only Lua observation query for one request."""
    return (
        _QUERY_TEMPLATE.replace("__CITY_ID__", str(city_id))
        .replace("__DISTRICT_TYPE__", district_type)
    )


def _indexed(value: Any) -> list[dict]:
    """Turn the numeric-keyed sub-dictionaries produced by OBS paths into lists."""
    if not isinstance(value, dict):
        return []
    items: list[tuple[int, dict]] = []
    for key, row in value.items():
        try:
            index = int(key)
        except (TypeError, ValueError):
            continue
        if isinstance(row, dict):
            items.append((index, row))
    items.sort(key=lambda kv: kv[0])
    return [row for _, row in items]


def _shape_candidate(raw: dict) -> dict:
    adjacency_mode = raw.get("adjacency_mode") or "yield_loop"
    unknown: list[str] = []
    if raw.get("visible") is not True:
        unknown.append("visibility_unknown")

    tile_yields: dict[str, Any] = {}
    raw_tile_yields = raw.get("tile_yields")
    if isinstance(raw_tile_yields, dict):
        for key, value in raw_tile_yields.items():
            ykey = _yield_key(key)
            if ykey is None:
                continue
            clean = _clean_num(value)
            if clean is None:
                unknown.append(f"tile_yield_unavailable:{ykey}")
            tile_yields[ykey] = clean
    for key in YIELD_KEYS:
        tile_yields.setdefault(key, None)
    if "resource_visible" in raw and raw.get("resource_visible") is None:
        unknown.append("resource_visibility_unknown")

    current_yields: dict[str, Any] = {}
    tooltips: dict[str, dict] = {}
    if adjacency_mode == "tooltip_zero":
        current_yields = {key: 0 for key in YIELD_KEYS}
        current_total = 0
        current_complete = True
    else:
        adj_raw = raw.get("adj")
        if isinstance(adj_raw, dict):
            for index_key, row in adj_raw.items():
                if not isinstance(row, dict):
                    continue
                ykey = _yield_key(row.get("yield_type"))
                if ykey is None:
                    ykey = f"yield_{index_key}"
                amount = _clean_num(row.get("amount"))
                if row.get("error") is True or amount is None:
                    current_yields[ykey] = None
                    unknown.append(f"adjacency_yield_unavailable:{ykey}")
                else:
                    current_yields[ykey] = amount
                if row.get("tooltip_error") is True:
                    unknown.append(f"adjacency_tooltip_unavailable:{ykey}")
                if "tooltip" in row:
                    tooltips[ykey] = {
                        "text": row.get("tooltip"),
                        "required": row.get("required"),
                    }
        for key in YIELD_KEYS:
            current_yields.setdefault(key, None)
        numeric = [v for v in current_yields.values() if _num(v)]
        current_total = _clean_num(sum(numeric)) if numeric else 0
        current_complete = all(_num(v) for v in current_yields.values())

    special_tooltip = None
    if raw.get("special_tooltip_error") is True:
        unknown.append("special_tooltip_unavailable")
    elif "special_tooltip" in raw or "special_required" in raw:
        special_tooltip = {
            "text": raw.get("special_tooltip"),
            "required": raw.get("special_required"),
        }

    neighbors = []
    for row in _indexed(raw.get("neighbors")):
        nx, ny = _clean_num(row.get("x")), _clean_num(row.get("y"))
        if nx is not None and ny is not None:
            neighbors.append({"x": nx, "y": ny})

    adjacent_districts = []
    for row in _indexed(raw.get("adjacent_districts")):
        adjacent_districts.append(
            {
                "x": _clean_num(row.get("x")),
                "y": _clean_num(row.get("y")),
                "type": row.get("type"),
                "replaces": row.get("replaces"),
            }
        )

    adjacent_count = _clean_num(raw.get("adjacent_district_count"))
    neighbors_complete = raw.get("neighbors_complete") is True
    if not neighbors_complete:
        unknown.append("neighbors_unavailable")

    tile_purchase_cost = _clean_num(raw.get("tile_purchase_cost"))
    if tile_purchase_cost is not None and tile_purchase_cost < 0:
        tile_purchase_cost = None
    if tile_purchase_cost is None:
        unknown.append("tile_purchase_cost_unavailable")

    return {
        "x": _clean_num(raw.get("x")),
        "y": _clean_num(raw.get("y")),
        "plot_index": _clean_num(raw.get("plot_index")),
        "source": raw.get("source"),
        "visible": raw.get("visible") if isinstance(raw.get("visible"), bool) else None,
        "owner": _clean_num(raw.get("owner")),
        "is_water": _bool_or_none(raw.get("is_water")),
        "is_lake": _bool_or_none(raw.get("is_lake")),
        "is_river": _bool_or_none(raw.get("is_river")),
        "is_coastal_land": _bool_or_none(raw.get("is_coastal_land")),
        "is_hills": _bool_or_none(raw.get("is_hills")),
        "terrain": raw.get("terrain"),
        "feature": raw.get("feature"),
        "resource": raw.get("resource"),
        "resource_visible": _bool_or_none(raw.get("resource_visible")),
        "improvement": raw.get("improvement"),
        "district": raw.get("district"),
        "tile_yields": tile_yields,
        "tile_purchase_cost": tile_purchase_cost,
        "current_yields": current_yields,
        "current_total_yield": current_total,
        "current_total_complete": current_complete,
        "adjacency_mode": adjacency_mode,
        "tooltips": tooltips,
        "special_tooltip": special_tooltip,
        "neighbors": neighbors,
        "neighbors_complete": neighbors_complete,
        "adjacent_districts": adjacent_districts,
        "adjacent_district_count": adjacent_count if neighbors_complete else None,
        "unknowns": unknown,
    }


def _shape_rule(raw: dict) -> dict:
    adjacent = raw.get("adjacent_district")
    if isinstance(adjacent, str) and adjacent == "":
        adjacent = None
    return {
        "id": raw.get("id"),
        "yield": _yield_key(raw.get("yield_type")),
        "yield_change": _clean_num(raw.get("yield_change")),
        "tiles_required": _clean_num(raw.get("tiles_required")),
        "adjacent_district": adjacent,
        "other_district_adjacent": _bool_or_none(raw.get("other_district_adjacent")) is True,
        "self": _bool_or_none(raw.get("self")) is True,
        "active": _bool_or_none(raw.get("active")),
        "known": _bool_or_none(raw.get("known")) is True,
    }


def _shape_observation(raw: Any, index: int, request: dict) -> dict:
    """Pure transformation: OBS dictionary -> per-request observation."""
    raw = raw if isinstance(raw, dict) else {}
    city = raw.get("city") if isinstance(raw.get("city"), dict) else {}
    effective = raw.get("effective") if isinstance(raw.get("effective"), dict) else {}
    status = raw.get("status") if isinstance(raw.get("status"), str) else "unknown"

    candidates = [_shape_candidate(row) for row in _indexed(raw.get("cand"))]
    rules = [_shape_rule(row) for row in _indexed(raw.get("rule"))]
    unknown: list[str] = []
    if raw.get("yield_range_known") is False:
        unknown.append("yield_range_unknown")
    if raw.get("rules_probe_ok") is False:
        unknown.append("adjacency_rules_unavailable")
    if _clean_num(raw.get("rule_missing")) not in (None, 0):
        unknown.append("adjacency_rule_rows_missing")
    if raw.get("hidden_candidates") not in (None, 0):
        unknown.append("hidden_targets_excluded")

    can_produce = _bool_or_none(raw.get("can_produce"))
    targets_total = _clean_num(raw.get("ordered_target_count"))
    if targets_total is None:
        targets_total = _clean_num(raw.get("engine_target_count")) or 0
    hidden = _clean_num(raw.get("hidden_candidates")) or 0

    if status == "ok":
        if can_produce is False:
            status = "not_producible"
        elif can_produce is not True:
            status = "can_produce_unknown"
        elif not candidates:
            if hidden > 0 or targets_total > 0:
                status = "no_visible_candidates"
            else:
                status = "no_engine_targets"

    def nonneg(value: Any) -> Any:
        number = _clean_num(value)
        return number if number is not None and number >= 0 else None

    observation = {
        "request_index": index,
        "city_id": request["city_id"],
        "city_name": city.get("name"),
        "city_x": _clean_num(city.get("x")),
        "city_y": _clean_num(city.get("y")),
        "requested_district_type": request["district_type"],
        "district_type": effective.get("type") or request["district_type"],
        "district_index": _clean_num(effective.get("index")),
        "resolved_unique": effective.get("resolved_unique") is True,
        "replaces": effective.get("replaces"),
        "one_per_city": _bool_or_none(effective.get("one_per_city")),
        "requires_placement": _bool_or_none(effective.get("requires_placement")),
        "can_produce": can_produce,
        "production_cost": nonneg(raw.get("production_cost")),
        "gold_purchase_cost": nonneg(raw.get("gold_purchase_cost")),
        "faith_purchase_cost": nonneg(raw.get("faith_purchase_cost")),
        "status": status,
        "targets_total": targets_total,
        "hidden_targets_excluded": hidden,
        "candidates": candidates,
        "candidates_before_reserved": len(candidates),
        "rules": rules,
        "rules_total": _clean_num(raw.get("rule_total")),
        "rules_considered": _clean_num(raw.get("rule_count")),
        "unknowns": unknown,
    }
    return observation


def _candidate_sort_key(candidate: dict) -> tuple:
    total = candidate.get("current_total_yield")
    total = total if _num(total) else 0
    purchase = candidate.get("tile_purchase_cost")
    return (
        -total,
        0 if purchase is not None else 1,
        purchase if _num(purchase) else 0,
        candidate.get("y") if _num(candidate.get("y")) else 0,
        candidate.get("x") if _num(candidate.get("x")) else 0,
        candidate.get("plot_index") if _num(candidate.get("plot_index")) else 0,
    )


def _finalize_request(observation: dict, reserved: set[tuple[int, int]]) -> dict:
    request = dict(observation)
    if request.get("status") == "ok" and request.get("can_produce") is not True:
        request["status"] = "not_producible" if request.get("can_produce") is False else "can_produce_unknown"
        request["candidates"] = []
        request["candidates_total"] = 0
        request["candidates_omitted"] = 0
        request["reserved_candidates_excluded"] = 0
        request["candidate_count"] = 0
        return request
    raw_candidates = list(observation.get("candidates") or [])
    kept: list[dict] = []
    reserved_excluded = 0
    for candidate in raw_candidates:
        key = (candidate.get("x"), candidate.get("y"))
        if key in reserved:
            reserved_excluded += 1
            continue
        kept.append(candidate)
    kept.sort(key=_candidate_sort_key)
    total = len(kept)
    omitted = max(0, total - MAX_CANDIDATES_PER_REQUEST)
    request["candidates"] = kept[:MAX_CANDIDATES_PER_REQUEST]
    request["candidates_total"] = total
    request["candidates_omitted"] = omitted
    request["reserved_candidates_excluded"] = reserved_excluded
    request["candidate_count"] = len(request["candidates"])
    if request.get("status") == "ok" and not request["candidates"]:
        if raw_candidates and reserved_excluded == len(raw_candidates):
            request["status"] = "all_candidates_reserved"
        elif raw_candidates:
            request["status"] = "no_candidates_available"
        elif request.get("hidden_targets_excluded", 0) or request.get("targets_total", 0):
            request["status"] = "no_visible_candidates"
        else:
            request["status"] = "no_engine_targets"
    return request


def _district_equivalents(request: dict) -> set[str]:
    values = {
        request.get("district_type"),
        request.get("requested_district_type"),
        request.get("replaces"),
    }
    return {v for v in values if isinstance(v, str) and v}


def _sum_with_complete(values: list[Any]) -> tuple[Any, bool]:
    complete = all(_num(v) for v in values)
    total = sum(v for v in values if _num(v))
    return _clean_num(total), complete


def _future_for_plan(combo: tuple[dict, ...], requests: list[dict]) -> tuple[list[dict], list[dict]]:
    """Rule-based hypothetical increment from newly placed requested districts.

    Only rules whose conditions are explicitly present in the current
    GameInfo rows and whose prerequisites/obsolete checks are known are used.
    """
    results: list[dict] = []
    all_unmodeled: list[dict] = []
    for i, cand in enumerate(combo):
        req = requests[i]
        by_yield = {key: 0 for key in YIELD_KEYS}
        sources: list[dict] = []
        unmodeled: list[dict] = []
        target_neighbors = {
            (n.get("x"), n.get("y")) for n in (cand.get("neighbors") or []) if isinstance(n, dict)
        }
        adjacent_planned = [
            j
            for j in range(len(combo))
            if j != i and (combo[j].get("x"), combo[j].get("y")) in target_neighbors
        ]
        existing_count = cand.get("adjacent_district_count")
        neighbors_complete = cand.get("neighbors_complete") is True
        existing_list = cand.get("adjacent_districts") or []

        def note(rule_id: Any, reason: str) -> None:
            unmodeled.append({"request_index": i, "rule_id": rule_id, "reason": reason})

        for rule in req.get("rules") or []:
            if not isinstance(rule, dict):
                continue
            rule_id = rule.get("id")
            ykey = rule.get("yield")
            yc = rule.get("yield_change")
            tr = rule.get("tiles_required")
            if rule.get("self") is True:
                note(rule_id, "self_rule_unmodeled")
                continue
            if ykey not in by_yield:
                note(rule_id, "yield_type_not_recognized")
                continue
            if not _num(yc) or yc == 0:
                note(rule_id, "yield_change_missing")
                continue
            if not _num(tr) or tr <= 0:
                note(rule_id, "tiles_required_invalid")
                continue
            tr = int(tr)
            if rule.get("known") is not True or rule.get("active") is None:
                note(rule_id, "rule_prerequisites_unknown")
                continue
            if rule.get("active") is not True:
                continue
            adjacent_district = rule.get("adjacent_district")
            other = rule.get("other_district_adjacent") is True
            if adjacent_district and other:
                note(rule_id, "combined_adjacent_and_other_unmodeled")
                continue
            if adjacent_district:
                matched = [
                    j
                    for j in adjacent_planned
                    if adjacent_district in _district_equivalents(requests[j])
                ]
                if not matched:
                    continue
                if tr == 1:
                    amount = yc * len(matched)
                else:
                    if not neighbors_complete or not _num(existing_count):
                        note(rule_id, "existing_adjacent_districts_unknown")
                        continue
                    existing_matches = sum(
                        1
                        for row in existing_list
                        if isinstance(row, dict)
                        and adjacent_district in (row.get("type"), row.get("replaces"))
                    )
                    amount = yc * (
                        math.floor((existing_matches + len(matched)) / tr)
                        - math.floor(existing_matches / tr)
                    )
                if amount:
                    by_yield[ykey] += amount
                    sources.append(
                        {
                            "rule_id": rule_id,
                            "yield": ykey,
                            "amount": _clean_num(amount),
                            "from_request_indices": matched,
                            "basis": "AdjacentDistrict",
                        }
                    )
            elif other:
                added = len(adjacent_planned)
                if added == 0:
                    continue
                if tr == 1:
                    amount = yc * added
                else:
                    if not neighbors_complete or not _num(existing_count):
                        note(rule_id, "existing_adjacent_districts_unknown")
                        continue
                    amount = yc * (
                        math.floor((existing_count + added) / tr)
                        - math.floor(existing_count / tr)
                    )
                if amount:
                    by_yield[ykey] += amount
                    sources.append(
                        {
                            "rule_id": rule_id,
                            "yield": ykey,
                            "amount": _clean_num(amount),
                            "from_request_indices": list(adjacent_planned),
                            "basis": "OtherDistrictAdjacent",
                        }
                    )
        total = _clean_num(sum(by_yield.values()))
        results.append(
            {
                "by_yield": {k: _clean_num(v) for k, v in by_yield.items()},
                "total": total,
                "sources": sources,
                "unmodeled": unmodeled,
            }
        )
        all_unmodeled.extend(unmodeled)
    return results, all_unmodeled


def _evaluate_combo(combo: tuple[dict, ...], requests: list[dict]) -> tuple[dict, tuple]:
    future, unmodeled = _future_for_plan(combo, requests)
    assignments: list[dict] = []
    measured_by = {key: 0 for key in YIELD_KEYS}
    measured_total = 0
    measured_complete = True
    for i, cand in enumerate(combo):
        req = requests[i]
        current = cand.get("current_yields") or {}
        cur: dict[str, Any] = {}
        for key in YIELD_KEYS:
            value = current.get(key)
            if _num(value):
                cur[key] = _clean_num(value)
                measured_by[key] += value
            else:
                cur[key] = None
                measured_complete = False
        cand_total = cand.get("current_total_yield")
        if _num(cand_total):
            measured_total += cand_total
        else:
            measured_complete = False
        if cand.get("current_total_complete") is not True:
            measured_complete = False
        assignments.append(
            {
                "request_index": req.get("request_index", i),
                "city_id": req.get("city_id"),
                "city_name": req.get("city_name"),
                "district_type": req.get("district_type"),
                "requested_district_type": req.get("requested_district_type"),
                "resolved_unique": req.get("resolved_unique") is True,
                "x": cand.get("x"),
                "y": cand.get("y"),
                "plot_index": cand.get("plot_index"),
                "source": cand.get("source"),
                "is_water": cand.get("is_water"),
                "visible": cand.get("visible"),
                "current_yields": cur,
                "current_total_yield": _clean_num(cand_total),
                "current_total_complete": cand.get("current_total_complete") is True,
                "tooltips": cand.get("tooltips") or {},
                "special_tooltip": cand.get("special_tooltip"),
                "hypothetical_mutual_increment": future[i]["by_yield"],
                "hypothetical_mutual_total": future[i]["total"],
                "hypothetical_mutual_sources": future[i]["sources"],
                "cost": {
                    "production": req.get("production_cost"),
                    "gold_purchase": req.get("gold_purchase_cost"),
                    "faith_purchase": req.get("faith_purchase_cost"),
                    "tile_purchase_gold": cand.get("tile_purchase_cost"),
                    "forgone_tile_yields": cand.get("tile_yields") or {},
                },
            }
        )

    production_total, production_ok = _sum_with_complete(
        [a["cost"]["production"] for a in assignments]
    )
    tile_total, tile_ok = _sum_with_complete(
        [a["cost"]["tile_purchase_gold"] for a in assignments]
    )
    gold_total, gold_ok = _sum_with_complete(
        [a["cost"]["gold_purchase"] for a in assignments]
    )
    faith_total, faith_ok = _sum_with_complete(
        [a["cost"]["faith_purchase"] for a in assignments]
    )
    forgone_total: dict[str, Any] = {}
    forgone_ok = True
    for key in YIELD_KEYS:
        values = [
            (a["cost"]["forgone_tile_yields"] or {}).get(key) for a in assignments
        ]
        total, complete = _sum_with_complete(values)
        forgone_total[key] = total if total is not None else 0
        forgone_ok = forgone_ok and complete

    hypothetical_by = {key: 0 for key in YIELD_KEYS}
    hypothetical_total = 0
    for entry in future:
        for key, value in entry["by_yield"].items():
            if key in hypothetical_by and _num(value):
                hypothetical_by[key] += value
        if _num(entry["total"]):
            hypothetical_total += entry["total"]

    plan_unknowns: list[str] = []
    if not measured_complete:
        plan_unknowns.append("measured_current_incomplete")
    if not (production_ok and tile_ok and forgone_ok):
        plan_unknowns.append("development_cost_incomplete")
    if unmodeled:
        plan_unknowns.append("future_mutual_unmodeled_rules")

    plan = {
        "assignments": assignments,
        "measured_current": {
            "measured": True,
            "by_yield": {k: _clean_num(v) for k, v in measured_by.items()},
            "total": _clean_num(measured_total),
            "complete": measured_complete,
        },
        "hypothetical_future_mutual": {
            "measured": False,
            "hypothesis": True,
            "basis": "GameInfo.District_Adjacencies + GameInfo.Adjacency_YieldChanges under current tech/civic state",
            "by_yield": {k: _clean_num(v) for k, v in hypothetical_by.items()},
            "total": _clean_num(hypothetical_total),
            "sources": [
                {"request_index": i, "items": future[i]["sources"]}
                for i in range(len(future))
                if future[i]["sources"]
            ],
            "unmodeled": unmodeled,
        },
        "development_cost": {
            "production_total": production_total,
            "production_complete": production_ok,
            "tile_purchase_gold_total": tile_total,
            "tile_purchase_gold_complete": tile_ok,
            "gold_purchase_total": gold_total,
            "gold_purchase_complete": gold_ok,
            "faith_purchase_total": faith_total,
            "faith_purchase_complete": faith_ok,
            "forgone_tile_yields_total": forgone_total,
            "forgone_tile_yields_complete": forgone_ok,
            "complete": production_ok and tile_ok and forgone_ok,
        },
        "unknowns": plan_unknowns,
    }
    tie_cost = (production_total or 0) + (tile_total or 0)
    sort_key = (
        -measured_total,
        -hypothetical_total,
        tie_cost,
        tuple((a["x"], a["y"]) for a in assignments),
    )
    return plan, sort_key


def _search_plans(requests: list[dict]) -> tuple[list[dict], dict]:
    choices = [
        list(req.get("candidates") or [])[:SEARCH_CANDIDATES_PER_REQUEST]
        for req in requests
    ]
    base_search = {
        "cap": MAX_SEARCH_COMBINATIONS,
        "beam_width": BEAM_WIDTH,
        "max_plans": MAX_PLANS,
        "max_candidates_per_request": MAX_CANDIDATES_PER_REQUEST,
        "search_candidates_per_request": SEARCH_CANDIDATES_PER_REQUEST,
        "candidates_used_per_request": [len(c) for c in choices],
    }
    infeasible = [
        i
        for i, req in enumerate(requests)
        if req.get("status") != "ok"
        or req.get("can_produce") is not True
        or not choices[i]
    ]
    if len(requests) != len(choices) or infeasible:
        search = {
            **base_search,
            "strategy": "infeasible",
            "combinations_evaluated": 0,
            "raw_combinations_estimate": 0,
            "exhaustive": True,
            "truncated": False,
            "bounded": True,
            "plans_evaluated": 0,
            "plans_returned": 0,
            "infeasible_requests": infeasible,
        }
        return [], search

    raw_combinations = math.prod(len(c) for c in choices)
    best: list[tuple[tuple, dict]] = []
    valid_count = 0

    if raw_combinations <= MAX_SEARCH_COMBINATIONS:
        evaluated = 0
        for combo in itertools.product(*choices):
            evaluated += 1
            coords = [(c.get("x"), c.get("y")) for c in combo]
            if len(set(coords)) != len(coords):
                continue
            valid_count += 1
            plan, key = _evaluate_combo(combo, requests)
            best.append((key, plan))
            best.sort(key=lambda kv: kv[0])
            best = best[:MAX_PLANS]
        strategy = "exhaustive"
        exhaustive = True
        truncated = False
        plans_evaluated = valid_count
    else:
        # Beam search over requests.  Each request contributes at most
        # SEARCH_CANDIDATES_PER_REQUEST candidates, and every transition is
        # charged against MAX_SEARCH_COMBINATIONS.
        evaluated = 0
        truncated = False
        states: list[tuple[dict, ...]] = [()]
        remaining_bounds = [0] * (len(choices) + 1)
        for idx in range(len(choices) - 1, -1, -1):
            remaining_bounds[idx] = remaining_bounds[idx + 1] + max(
                (c.get("current_total_yield") or 0) for c in choices[idx]
            )
        for idx, choice in enumerate(choices):
            next_states: list[tuple[dict, ...]] = []
            for prefix in states:
                used = {(c.get("x"), c.get("y")) for c in prefix}
                for cand in choice:
                    if evaluated >= MAX_SEARCH_COMBINATIONS:
                        truncated = True
                        break
                    evaluated += 1
                    key = (cand.get("x"), cand.get("y"))
                    if key in used:
                        continue
                    next_states.append(prefix + (cand,))
                if truncated:
                    break
            if truncated:
                break

            def partial_key(state: tuple[dict, ...]) -> tuple:
                measured = sum((c.get("current_total_yield") or 0) for c in state)
                cost = sum((c.get("tile_purchase_cost") or 0) for c in state)
                return (
                    -(measured + remaining_bounds[idx + 1]),
                    cost,
                    tuple((c.get("x"), c.get("y")) for c in state),
                )

            next_states.sort(key=partial_key)
            states = next_states[:BEAM_WIDTH]
            if not states:
                break
        complete_states = states if all(len(s) == len(choices) for s in states) else []
        for state in complete_states:
            valid_count += 1
            plan, key = _evaluate_combo(state, requests)
            best.append((key, plan))
        best.sort(key=lambda kv: kv[0])
        best = best[:MAX_PLANS]
        strategy = "beam"
        exhaustive = False
        truncated = True
        plans_evaluated = len(complete_states)
        if not complete_states:
            truncated = True

    plans: list[dict] = []
    for rank, (_, plan) in enumerate(best, start=1):
        plan = dict(plan)
        plan["rank"] = rank
        plans.append(plan)
    search = {
        **base_search,
        "strategy": strategy,
        "combinations_evaluated": evaluated,
        "raw_combinations_estimate": raw_combinations,
        "exhaustive": exhaustive,
        "truncated": truncated,
        "bounded": True,
        "valid_combinations": valid_count,
        "plans_evaluated": plans_evaluated,
        "plans_returned": len(plans),
        "ranking": "measured_total DESC, hypothetical_mutual_total DESC, cost ASC, coordinates",
    }
    return plans, search


def _assemble_result(captured: dict, requests: list[dict], reserved: list[dict]) -> dict:
    reserved_set = {(item["x"], item["y"]) for item in reserved}
    requests_out = [
        _finalize_request(obs, reserved_set)
        for obs in captured.get("requests", [])
        if isinstance(obs, dict)
    ]
    plans, search = _search_plans(requests_out)

    unknowns: list[dict] = []
    for req in requests_out:
        if req.get("status") != "ok":
            unknowns.append({"request_index": req.get("request_index"), "code": req.get("status")})
        for code in req.get("unknowns") or []:
            if code == "hidden_targets_excluded":
                continue
            unknowns.append({"request_index": req.get("request_index"), "code": code})
        if req.get("hidden_targets_excluded"):
            unknowns.append(
                {
                    "request_index": req.get("request_index"),
                    "code": "hidden_targets_excluded",
                    "count": req.get("hidden_targets_excluded"),
                }
            )
        if req.get("candidates_omitted"):
            unknowns.append(
                {
                    "request_index": req.get("request_index"),
                    "code": "candidates_omitted_by_cap",
                    "count": req.get("candidates_omitted"),
                }
            )
        if req.get("reserved_candidates_excluded"):
            unknowns.append(
                {
                    "request_index": req.get("request_index"),
                    "code": "reserved_candidates_excluded",
                    "count": req.get("reserved_candidates_excluded"),
                }
            )
    result = {key: value for key, value in captured.items() if key != "requests"}
    result.update(
        {
            "source": "InGame",
            "perspective": "local_player",
            "read_only": True,
            "ok": len(requests_out) == len(requests)
            and all(req.get("status") == "ok" for req in requests_out),
            "feasible": bool(plans),
            "requests": requests_out,
            "reserved": reserved,
            "plans": plans,
            "search": search,
            "unknowns": unknowns,
            "limitations": list(_LIMITATIONS),
        }
    )
    return result


def district_plan(api: Any, requests: list[dict], reserved: list[dict] | None = None) -> dict:
    """Plan 1..6 district placements for the local player without issuing commands.

    Parameters
    ----------
    api:
        Resident API object with ``session()`` and ``lua(code, state)`` as used
        by :func:`civ_mcp.plus.plus_observe._capture` / ``_probe``.
    requests:
        1..6 items ``{"city_id": int, "district_type": str}``.
    reserved:
        Optional ``[{"x": int, "y": int}, ...]`` unavailable tiles.
    """
    normalized_requests = _validate_requests(requests)
    normalized_reserved = _validate_reserved(reserved)

    def collect(session: dict) -> dict:
        observations = []
        for index, request in enumerate(normalized_requests):
            raw = _probe(
                api,
                session,
                _build_query(request["city_id"], request["district_type"]),
            )
            observations.append(_shape_observation(raw, index, request))
        return {"requests": observations}

    captured = _capture(api, collect)
    return _assemble_result(captured, normalized_requests, normalized_reserved)
