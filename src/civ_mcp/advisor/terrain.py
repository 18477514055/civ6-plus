"""Read-only local-player advisors for expansion and the battlefield.

Both tools use only the resident InGame bridge through ``plus_observe``.
They never issue operations, change campaign/diplomatic state, or read the
developer/omniscient observation endpoints.  Every dynamic tile/unit reading
is gated by the local player's visibility and unit visibility.

``advisor_expansion`` compares currently visible tiles around one full
settler unit ID.  Only the unit's *current* tile receives an engine
``FOUND_CITY`` check; every other coordinate is explicitly a projected
candidate, never an engine-verified legal settle target.

``advisor_front`` reports observed visible units, city defenses and adjacent
river-crossing edges around a target and radius.  Fog and invisible units are
reported as unknown, never as zero or as inferred enemies.  Its advice is
advisory only: it does not move, attack, end a turn, or declare war.
"""

from __future__ import annotations

import math

from civ_mcp.plus.plus_api import tool
from civ_mcp.plus.plus_observe import _capture, _probe


_INT = {"type": "integer", "minimum": 0, "maximum": 2147483647}
EXPANSION_RADIUS = 4
WORK_RADIUS = 3
THREAT_RADIUS = 3
LOYALTY_RADIUS = 9
FRONT_DEFAULT_RADIUS = 2
FRONT_MAX_RADIUS = 6
MAX_RECOMMENDATIONS = 3
CITY_SPACING_SCREEN = 3

TOOLS = [
    tool(
        "advisor_expansion",
        "只读扩张顾问：按完整开拓者 unit_id，扫描其周围玩家当前可见的候选格，"
        "比选水源、地形防御、粮锤腹地、可见且已解锁资源、已知城市间距、"
        "可见敌对战斗单位和忠诚风险提示，推荐多个具体坐标、代价与复查清单。"
        "仅当前位置给出引擎 FOUND_CITY 校验；其他坐标明确标为预计、未由引擎验证。"
        "不移动、不建城；雾格和不可见单位不读取、不计分。",
        {"unit_id": _INT},
        ["unit_id"],
    ),
    tool(
        "advisor_front",
        "只读前线顾问：按 x,y 与 radius（1..6，默认2）查看目标及周边玩家可见的"
        "本方/敌对战斗单位、受伤与兵种；若目标为可见城市，读取城防、外墙、"
        "所在格和六邻格过河关系，评估近战占城条件、附近援军与进退风险。"
        "雾格和隐形单位只标未知，不推断未见敌人；只给证据与下一步建议，"
        "不移动、不攻击、不结束回合、不执行建议、不代宣战。",
        {
            "x": _INT,
            "y": _INT,
            "radius": {
                "type": "integer",
                "minimum": 1,
                "maximum": FRONT_MAX_RADIUS,
                "default": FRONT_DEFAULT_RADIUS,
            },
        },
        ["x", "y"],
    ),
]


# Kept as a plain Lua chunk appended after plus_observe._BASE.  Visibility is
# checked before reading any tile/unit details; only local-player readable
# APIs are queried.  No Request*/Declare* call appears in either script.
_EXPANSION_QUERY = r'''
local uid = __UNIT_ID__
local SEARCH_R = 4
local WORK_R = 3
local THREAT_R = 3
local LOYALTY_R = 9

local unit = nil
pcall(function()
    for _, candidate_unit in player:GetUnits():Members() do
        if safe(function() return candidate_unit:GetID() end) == uid
                and safe(function() return candidate_unit:GetOwner() end) == me then
            unit = candidate_unit
            break
        end
    end
end)
put("found", unit ~= nil)
if not unit then return end
put("unit_id", uid)
local ux = safe(function() return unit:GetX() end)
local uy = safe(function() return unit:GetY() end)
put("unit_x", ux)
put("unit_y", uy)
if type(ux) ~= "number" or type(uy) ~= "number" or ux < 0 or uy < 0 then
    put("unit_alive", false)
    return
end
put("unit_alive", true)

local unit_type_idx = safe(function() return unit:GetType() end)
local unit_info = nil
if unit_type_idx ~= nil then
    unit_info = safe(function() return GameInfo.Units[unit_type_idx] end)
end
put("unit_info_found", unit_info ~= nil)
local found_city_flag = nil
if unit_info then
    put("unit_type", unit_info.UnitType)
    found_city_flag = safe(function() return unit_info.FoundCity end)
    read("unit_name", function() return Locale.Lookup(unit:GetName()) end)
end
local is_settler = found_city_flag == true or found_city_flag == 1
put("is_settler", is_settler)
if not is_settler then return end

read("unit_moves_remaining", function() return unit:GetMovesRemaining() end)
read("unit_max_moves", function() return unit:GetMaxMoves() end)
local settle_food_floor = tonumber(safe(function()
    return GlobalParameters.YIELD_FOOD_CITY_TERRAIN_REPLACE
end))
local settle_prod_floor = tonumber(safe(function()
    return GlobalParameters.YIELD_PRODUCTION_CITY_TERRAIN_REPLACE
end))
put("settle_food_floor", settle_food_floor)
put("settle_prod_floor", settle_prod_floor)

local vis = safe(function() return PlayersVisibility[me] end)
put("visibility_available", vis ~= nil)
local function tile_visibility(px, py)
    if not vis then return "unknown" end
    local ok, visible = pcall(function() return vis:IsVisible(px, py) end)
    if not ok or type(visible) ~= "boolean" then return "unknown" end
    if visible then return "visible" end
    local okr, revealed = pcall(function() return vis:IsRevealed(px, py) end)
    if okr and revealed == true then return "revealed" end
    if okr and revealed == false then return "unexplored" end
    return "unknown"
end

local food_yield = tonumber(safe(function() return GameInfo.Yields.YIELD_FOOD.Index end))
if food_yield == nil then food_yield = 0 end
local prod_yield = tonumber(safe(function() return GameInfo.Yields.YIELD_PRODUCTION.Index end))
if prod_yield == nil then prod_yield = 1 end

local cur_plot = safe(function() return Map.GetPlot(ux, uy) end)
local cur_tv = tile_visibility(ux, uy)
if not vis then cur_tv = "visibility_unavailable" end
put("current_visibility", cur_tv)
if cur_plot and cur_tv == "visible" then
    put("current.x", ux)
    put("current.y", uy)
    put("current.is_water", safe(function() return cur_plot:IsWater() end))
    put("current.is_mountain", safe(function() return cur_plot:IsMountain() end))
    put("current.is_impassable", safe(function() return cur_plot:IsImpassable() end))
    put("current.is_city", safe(function() return cur_plot:IsCity() end))
    put("current.owner", safe(function() return cur_plot:GetOwner() end))
    put("current.is_hills", safe(function() return cur_plot:IsHills() end))
    put("current.is_river", safe(function() return cur_plot:IsRiver() end))
    put("current.is_fresh_water", safe(function() return cur_plot:IsFreshWater() end))
    put("current.is_coastal_land", safe(function() return cur_plot:IsCoastalLand() end))
    put("current.food", safe(function() return cur_plot:GetYield(food_yield) end))
    put("current.production", safe(function() return cur_plot:GetYield(prod_yield) end))
    put("current.terrain", safe(function()
        return GameInfo.Terrains[cur_plot:GetTerrainType()].TerrainType
    end))
end

local can_found_current = safe(function()
    return UnitManager.CanStartOperation(unit, UnitOperationTypes.FOUND_CITY, nil, false)
end)
if type(can_found_current) == "boolean" then
    put("current_found_checked", true)
    put("current_can_found", can_found_current)
else
    put("current_found_checked", false)
end

local reach_ok = false
local reach_set = {}
local moves_now = safe(function() return unit:GetMovesRemaining() end)
if type(moves_now) == "number" then
    if moves_now <= 0 then
        reach_ok = true
    else
        local ok_reach, reach_list = pcall(function()
            return UnitManager.GetReachableMovement(unit)
        end)
        if ok_reach and type(reach_list) == "table" then
            reach_ok = true
            for _, idx in pairs(reach_list) do
                if type(idx) == "number" then reach_set[idx] = true end
            end
        end
    end
end
put("reachable_api_ok", reach_ok)

-- Known cities: own cities are always known; foreign cities enter this list
-- only while their city-center tile is currently visible to the local player.
local known_cities = {}
local function add_known_city(city_obj, owner, source)
    local city_id = safe(function() return city_obj:GetID() end)
    local cx = safe(function() return city_obj:GetX() end)
    local cy = safe(function() return city_obj:GetY() end)
    if city_id == nil or type(cx) ~= "number" or type(cy) ~= "number" then return end
    known_cities[#known_cities + 1] = {
        city_id = city_id,
        owner = owner,
        owner_is_me = owner == me,
        source = source,
        x = cx,
        y = cy,
        name = safe(function() return Locale.Lookup(city_obj:GetName()) end),
        population = safe(function() return city_obj:GetPopulation() end),
    }
end
local own_cities_ok = pcall(function()
    for _, city_obj in player:GetCities():Members() do
        add_known_city(city_obj, me, "own")
    end
end)
local foreign_cities_ok = vis ~= nil
if vis then
    local city_scan_r = SEARCH_R + LOYALTY_R
    for dy = -city_scan_r, city_scan_r do
        for dx = -city_scan_r, city_scan_r do
            local cx, cy = ux + dx, uy + dy
            local cplot = safe(function() return Map.GetPlot(cx, cy) end)
            if cplot and safe(function() return cplot:GetX() end) == cx
                    and safe(function() return cplot:GetY() end) == cy then
                local cd = safe(function() return Map.GetPlotDistance(ux, uy, cx, cy) end)
                if type(cd) == "number" and cd <= city_scan_r
                        and tile_visibility(cx, cy) == "visible" then
                    local ok_city, city_obj = pcall(function()
                        return Cities.GetCityInPlot(cx, cy)
                    end)
                    if not ok_city then
                        foreign_cities_ok = false
                    elseif city_obj then
                        local owner = safe(function() return city_obj:GetOwner() end)
                        if type(owner) == "number" and owner ~= me then
                            add_known_city(city_obj, owner, "visible_foreign")
                        end
                    end
                end
            end
        end
    end
end
put("known_cities_ok", own_cities_ok and foreign_cities_ok)
put("known_city_count", #known_cities)

-- Only visible hostile units on currently visible tiles enter this list.
-- Never iterate other players' units: inspect a visible plot's layer first,
-- require IsUnitVisible, and only then read owner/type/health.
local hostile_units = {}
local hostile_scan_ok = vis ~= nil
local hostile_visibility_incomplete = false
if vis then
    local unit_scan_r = SEARCH_R + THREAT_R
    for dy = -unit_scan_r, unit_scan_r do
        for dx = -unit_scan_r, unit_scan_r do
            local hx, hy = ux + dx, uy + dy
            local hplot = safe(function() return Map.GetPlot(hx, hy) end)
            if hplot and safe(function() return hplot:GetX() end) == hx
                    and safe(function() return hplot:GetY() end) == hy then
                local hd = safe(function() return Map.GetPlotDistance(ux, uy, hx, hy) end)
                if type(hd) == "number" and hd <= unit_scan_r then
                    local tile_state = tile_visibility(hx, hy)
                    if tile_state == "visible" then
                        local ok_units, plot_units = pcall(function()
                            return Units.GetUnitsInPlotLayerID(hx, hy, MapLayers.ANY)
                        end)
                        if not ok_units or type(plot_units) ~= "table" then
                            hostile_scan_ok = false
                        else
                            for _, enemy in pairs(plot_units) do
                                local shown = safe(function() return vis:IsUnitVisible(enemy) end)
                                if shown == true then
                                    local dead = safe(function()
                                        return enemy.IsDelayedDeath and enemy:IsDelayedDeath()
                                    end)
                                    if dead ~= true then
                                        local owner = safe(function() return enemy:GetOwner() end)
                                        if type(owner) == "number" and owner ~= me then
                                            local is_hostile = false
                                            local relation_ok = true
                                            if owner == 63 then
                                                is_hostile = true
                                            else
                                                local war = safe(function()
                                                    return player:GetDiplomacy():IsAtWarWith(owner)
                                                end)
                                                if type(war) ~= "boolean" then
                                                    relation_ok = false
                                                    hostile_scan_ok = false
                                                elseif war then
                                                    is_hostile = true
                                                end
                                            end
                                            if relation_ok and is_hostile then
                                                local tidx = safe(function() return enemy:GetType() end)
                                                local row = nil
                                                if tidx ~= nil then
                                                    row = safe(function() return GameInfo.Units[tidx] end)
                                                end
                                                local is_combat = row == nil
                                                if row then
                                                    is_combat = (tonumber(row.Combat) or 0) > 0
                                                        or (tonumber(row.RangedCombat) or 0) > 0
                                                        or (tonumber(row.Bombard) or 0) > 0
                                                end
                                                if is_combat then
                                                    local max_hp = safe(function() return enemy:GetMaxDamage() end)
                                                    local damage = safe(function() return enemy:GetDamage() end)
                                                    local hp = nil
                                                    if type(max_hp) == "number" and type(damage) == "number" then
                                                        hp = max_hp - damage
                                                    end
                                                    hostile_units[#hostile_units + 1] = {
                                                        unit_id = safe(function() return enemy:GetID() end),
                                                        owner = owner,
                                                        unit_type = row and row.UnitType or nil,
                                                        x = hx,
                                                        y = hy,
                                                        max_hp = max_hp,
                                                        damage = damage,
                                                        hp = hp,
                                                        combat = row and row.Combat or nil,
                                                        ranged_combat = row and row.RangedCombat or nil,
                                                        bombard = row and row.Bombard or nil,
                                                    }
                                                end
                                            end
                                        end
                                    end
                                else
                                    -- An invisible unit on a visible tile is
                                    -- not evidence of absence; mark the scan
                                    -- incomplete without reading its identity.
                                    hostile_visibility_incomplete = true
                                    hostile_scan_ok = false
                                end
                            end
                        end
                    elseif tile_state == "unknown" or tile_state == "visibility_unavailable" then
                        hostile_scan_ok = false
                    end
                end
            end
        end
    end
end
put("hostile_scan_ok", hostile_scan_ok)
put("hostile_visibility_incomplete", hostile_visibility_incomplete)

local scan_fog, scan_water, scan_mountain, scan_impassable = 0, 0, 0, 0
local scan_city, scan_district, scan_foreign, scan_unknown = 0, 0, 0, 0
local cand_n = 0
for dy = -SEARCH_R, SEARCH_R do
    for dx = -SEARCH_R, SEARCH_R do
        local x, y = ux + dx, uy + dy
        local plot = safe(function() return Map.GetPlot(x, y) end)
        if plot and safe(function() return plot:GetX() end) == x
                and safe(function() return plot:GetY() end) == y then
            local dist_to_unit = safe(function() return Map.GetPlotDistance(ux, uy, x, y) end)
            if type(dist_to_unit) == "number" and dist_to_unit <= SEARCH_R then
                local tv = tile_visibility(x, y)
                if tv ~= "visible" then
                    scan_fog = scan_fog + 1
                else
                    local is_water = safe(function() return plot:IsWater() end)
                    local is_mountain = safe(function() return plot:IsMountain() end)
                    local is_impassable = safe(function() return plot:IsImpassable() end)
                    local is_city = safe(function() return plot:IsCity() end)
                    local district_idx = safe(function() return plot:GetDistrictType() end)
                    local owner = safe(function() return plot:GetOwner() end)
                    if is_water == true then
                        scan_water = scan_water + 1
                    elseif is_mountain == true then
                        scan_mountain = scan_mountain + 1
                    elseif is_impassable == true then
                        scan_impassable = scan_impassable + 1
                    elseif is_city == true then
                        scan_city = scan_city + 1
                    elseif type(district_idx) == "number" and district_idx >= 0 then
                        scan_district = scan_district + 1
                    elseif type(owner) == "number" and owner >= 0 and owner ~= me then
                        scan_foreign = scan_foreign + 1
                    elseif type(is_water) ~= "boolean" or type(is_mountain) ~= "boolean"
                            or type(is_impassable) ~= "boolean" or type(is_city) ~= "boolean" then
                        scan_unknown = scan_unknown + 1
                    else
                        cand_n = cand_n + 1
                        local k = "candidates." .. cand_n .. "."
                        local plot_index = safe(function() return plot:GetIndex() end)
                        put(k .. "x", x)
                        put(k .. "y", y)
                        put(k .. "index", plot_index)
                        put(k .. "distance", dist_to_unit)
                        put(k .. "owner", owner)
                        put(k .. "is_own_territory", owner == me)
                        put(k .. "terrain", safe(function()
                            return GameInfo.Terrains[plot:GetTerrainType()].TerrainType
                        end))
                        local feature_idx = safe(function() return plot:GetFeatureType() end)
                        if type(feature_idx) == "number" and feature_idx >= 0 then
                            put(k .. "feature", safe(function()
                                return GameInfo.Features[feature_idx].FeatureType
                            end))
                        else
                            put(k .. "feature", "NONE")
                        end
                        put(k .. "is_hills", safe(function() return plot:IsHills() end))
                        put(k .. "is_river", safe(function() return plot:IsRiver() end))
                        put(k .. "is_fresh_water", safe(function() return plot:IsFreshWater() end))
                        put(k .. "is_coastal_land", safe(function() return plot:IsCoastalLand() end))
                        put(k .. "food", safe(function() return plot:GetYield(food_yield) end))
                        put(k .. "production", safe(function() return plot:GetYield(prod_yield) end))
                        local at_current = x == ux and y == uy
                        put(k .. "at_current_position", at_current)
                        if at_current and type(can_found_current) == "boolean" then
                            put(k .. "engine_checked", true)
                            put(k .. "current_can_found", can_found_current)
                            put(k .. "reachable_this_turn", true)
                        else
                            put(k .. "engine_checked", false)
                            if reach_ok and plot_index ~= nil then
                                put(k .. "reachable_this_turn", reach_set[plot_index] == true)
                            end
                        end

                        local area_total, area_visible, area_hidden = 0, 0, 0
                        local area_food_sum, area_prod_sum = 0, 0
                        local area_yield_samples, area_yield_unknown = 0, 0
                        local adj_hills_visible, adj_hills_unknown = 0, 0
                        local res_n = 0
                        for ay = -WORK_R, WORK_R do
                            for ax = -WORK_R, WORK_R do
                                local tx, ty = x + ax, y + ay
                                local tplot = safe(function() return Map.GetPlot(tx, ty) end)
                                if tplot and safe(function() return tplot:GetX() end) == tx
                                        and safe(function() return tplot:GetY() end) == ty then
                                    local td = safe(function()
                                        return Map.GetPlotDistance(x, y, tx, ty)
                                    end)
                                    if type(td) == "number" and td <= WORK_R then
                                        area_total = area_total + 1
                                        local ttv = tile_visibility(tx, ty)
                                        if ttv == "visible" then
                                            area_visible = area_visible + 1
                                            local yf = safe(function()
                                                return tplot:GetYield(food_yield)
                                            end)
                                            local yp = safe(function()
                                                return tplot:GetYield(prod_yield)
                                            end)
                                            if type(yf) == "number" and type(yp) == "number" then
                                                area_food_sum = area_food_sum + yf
                                                area_prod_sum = area_prod_sum + yp
                                                area_yield_samples = area_yield_samples + 1
                                            else
                                                area_yield_unknown = area_yield_unknown + 1
                                            end
                                            local r_idx = safe(function()
                                                return tplot:GetResourceType()
                                            end)
                                            if type(r_idx) == "number" and r_idx >= 0 then
                                                local r_row = safe(function()
                                                    return GameInfo.Resources[r_idx]
                                                end)
                                                if r_row and safe(function()
                                                    return player:GetResources():IsResourceVisible(r_row.Hash)
                                                end) == true then
                                                    res_n = res_n + 1
                                                    local rk = k .. "resources." .. res_n .. "."
                                                    put(rk .. "type", r_row.ResourceType)
                                                    put(rk .. "class", r_row.ResourceClassType)
                                                    put(rk .. "x", tx)
                                                    put(rk .. "y", ty)
                                                    put(rk .. "distance", td)
                                                end
                                            end
                                            if td == 1 then
                                                if safe(function() return tplot:IsHills() end) == true then
                                                    adj_hills_visible = adj_hills_visible + 1
                                                end
                                            end
                                        else
                                            area_hidden = area_hidden + 1
                                            if td == 1 then adj_hills_unknown = adj_hills_unknown + 1 end
                                        end
                                    end
                                end
                            end
                        end
                        put(k .. "area_total_tiles", area_total)
                        put(k .. "area_visible_tiles", area_visible)
                        put(k .. "area_hidden_tiles", area_hidden)
                        put(k .. "area_food_sum", area_food_sum)
                        put(k .. "area_prod_sum", area_prod_sum)
                        put(k .. "area_yield_samples", area_yield_samples)
                        put(k .. "area_yield_unknown", area_yield_unknown)
                        put(k .. "adjacent_hills_visible", adj_hills_visible)
                        put(k .. "adjacent_hills_unknown", adj_hills_unknown)
                        put(k .. "resource_count", res_n)

                        local loy_total, loy_hidden = 0, 0
                        for ly = -LOYALTY_R, LOYALTY_R do
                            for lx = -LOYALTY_R, LOYALTY_R do
                                local px, py = x + lx, y + ly
                                local pplot = safe(function() return Map.GetPlot(px, py) end)
                                if pplot and safe(function() return pplot:GetX() end) == px
                                        and safe(function() return pplot:GetY() end) == py then
                                    local pd = safe(function()
                                        return Map.GetPlotDistance(x, y, px, py)
                                    end)
                                    if type(pd) == "number" and pd <= LOYALTY_R then
                                        loy_total = loy_total + 1
                                        if tile_visibility(px, py) ~= "visible" then
                                            loy_hidden = loy_hidden + 1
                                        end
                                    end
                                end
                            end
                        end
                        put(k .. "loyalty_total_tiles", loy_total)
                        put(k .. "loyalty_hidden_tiles", loy_hidden)

                        local nearest_city = nil
                        local nearest_city_dist = nil
                        local own_pressure, foreign_pressure = 0, 0
                        local foreign_visible_n = 0
                        local city_n = 0
                        for _, city_row in ipairs(known_cities) do
                            local cd = safe(function()
                                return Map.GetPlotDistance(x, y, city_row.x, city_row.y)
                            end)
                            if type(cd) == "number" then
                                if nearest_city_dist == nil or cd < nearest_city_dist then
                                    nearest_city_dist = cd
                                    nearest_city = city_row
                                end
                                if cd <= LOYALTY_R then
                                    local pop = tonumber(city_row.population) or 0
                                    local pressure = pop * (10 - cd) / 10
                                    if cd > 0 then
                                        if city_row.owner_is_me then
                                            own_pressure = own_pressure + pressure
                                        else
                                            foreign_pressure = foreign_pressure + pressure
                                            foreign_visible_n = foreign_visible_n + 1
                                        end
                                    end
                                    city_n = city_n + 1
                                    local ck = k .. "cities." .. city_n .. "."
                                    put(ck .. "city_id", city_row.city_id)
                                    put(ck .. "owner", city_row.owner)
                                    put(ck .. "owner_is_me", city_row.owner_is_me)
                                    put(ck .. "name", city_row.name)
                                    put(ck .. "x", city_row.x)
                                    put(ck .. "y", city_row.y)
                                    put(ck .. "population", city_row.population)
                                    put(ck .. "distance", cd)
                                    put(ck .. "pressure", pressure)
                                    put(ck .. "source", city_row.source)
                                end
                            end
                        end
                        if nearest_city then
                            put(k .. "nearest_city_distance", nearest_city_dist)
                            put(k .. "nearest_city_owner", nearest_city.owner)
                            put(k .. "nearest_city_id", nearest_city.city_id)
                            put(k .. "nearest_city_name", nearest_city.name)
                            put(k .. "nearest_city_source", nearest_city.source)
                        end
                        put(k .. "city_count", city_n)
                        put(k .. "known_city_blocked",
                            nearest_city ~= nil and nearest_city_dist <= 3)
                        put(k .. "loyalty_own_pressure", own_pressure)
                        put(k .. "loyalty_foreign_pressure", foreign_pressure)
                        put(k .. "loyalty_visible_foreign_cities", foreign_visible_n)

                        local near_hostile_n, nearest_hostile_dist = 0, nil
                        for _, hostile in ipairs(hostile_units) do
                            local hd = safe(function()
                                return Map.GetPlotDistance(x, y, hostile.x, hostile.y)
                            end)
                            if type(hd) == "number" and hd <= THREAT_R then
                                near_hostile_n = near_hostile_n + 1
                                if nearest_hostile_dist == nil or hd < nearest_hostile_dist then
                                    nearest_hostile_dist = hd
                                end
                                local hk = k .. "hostiles." .. near_hostile_n .. "."
                                put(hk .. "unit_id", hostile.unit_id)
                                put(hk .. "owner", hostile.owner)
                                put(hk .. "unit_type", hostile.unit_type)
                                put(hk .. "x", hostile.x)
                                put(hk .. "y", hostile.y)
                                put(hk .. "hp", hostile.hp)
                                put(hk .. "max_hp", hostile.max_hp)
                                put(hk .. "distance", hd)
                            end
                        end
                        put(k .. "hostile_count_visible", near_hostile_n)
                        if nearest_hostile_dist ~= nil then
                            put(k .. "nearest_hostile_distance", nearest_hostile_dist)
                        end
                    end
                end
            end
        end
    end
end

put("candidate_count", cand_n)
put("scan.search_radius", SEARCH_R)
put("scan.work_radius", WORK_R)
put("scan.threat_radius", THREAT_R)
put("scan.loyalty_radius", LOYALTY_R)
put("scan.fog_tiles", scan_fog)
put("scan.water_tiles", scan_water)
put("scan.mountain_tiles", scan_mountain)
put("scan.impassable_tiles", scan_impassable)
put("scan.city_tiles", scan_city)
put("scan.district_tiles", scan_district)
put("scan.foreign_territory_tiles", scan_foreign)
put("scan.unreadable_tiles", scan_unknown)
'''


_FRONT_QUERY = r'''
local tx, ty, radius = __X__, __Y__, __RADIUS__
put("query_x", tx)
put("query_y", ty)
put("query_radius", radius)
local map_w, map_h = Map.GetGridSize()
if type(tx) ~= "number" or type(ty) ~= "number" or tx < 0 or ty < 0
        or tx >= map_w or ty >= map_h then
    put("status", "out_of_bounds")
    put("visibility", "out_of_bounds")
    return
end
local target_plot = safe(function() return Map.GetPlot(tx, ty) end)
if not target_plot or safe(function() return target_plot:GetX() end) ~= tx
        or safe(function() return target_plot:GetY() end) ~= ty then
    put("status", "out_of_bounds")
    put("visibility", "out_of_bounds")
    return
end
put("status", "in_bounds")

local vis = safe(function() return PlayersVisibility[me] end)
put("visibility_available", vis ~= nil)
local function tile_visibility(px, py)
    if not vis then return "visibility_unavailable" end
    local ok, visible = pcall(function() return vis:IsVisible(px, py) end)
    if not ok or type(visible) ~= "boolean" then return "unknown" end
    if visible then return "visible" end
    local okr, revealed = pcall(function() return vis:IsRevealed(px, py) end)
    if okr and revealed == true then return "revealed" end
    if okr and revealed == false then return "unexplored" end
    return "unknown"
end

local tile_state = tile_visibility(tx, ty)
put("visibility", tile_state)

local city = nil
local city_status = "not_visible"
local city_hostile = nil
local city_owner = nil
if tile_state == "visible" then
    put("tile.x", tx)
    put("tile.y", ty)
    put("tile.is_water", safe(function() return target_plot:IsWater() end))
    put("tile.is_hills", safe(function() return target_plot:IsHills() end))
    put("tile.is_river", safe(function() return target_plot:IsRiver() end))
    put("tile.is_fresh_water", safe(function() return target_plot:IsFreshWater() end))
    put("tile.is_coastal_land", safe(function() return target_plot:IsCoastalLand() end))
    put("tile.owner", safe(function() return target_plot:GetOwner() end))
    put("tile.is_city", safe(function() return target_plot:IsCity() end))
    put("tile.terrain", safe(function()
        return GameInfo.Terrains[target_plot:GetTerrainType()].TerrainType
    end))
    local feature_idx = safe(function() return target_plot:GetFeatureType() end)
    if type(feature_idx) == "number" and feature_idx >= 0 then
        put("tile.feature", safe(function()
            return GameInfo.Features[feature_idx].FeatureType
        end))
    else
        put("tile.feature", "NONE")
    end
    local ok_city, city_obj = pcall(function() return Cities.GetCityInPlot(tx, ty) end)
    if not ok_city then
        city_status = "city_lookup_unavailable"
    elseif not city_obj then
        city_status = "visible_no_city"
    else
        city = city_obj
        city_status = "visible_city"
        put("city.found", true)
        put("city.city_id", safe(function() return city:GetID() end))
        read("city.name", function() return Locale.Lookup(city:GetName()) end)
        city_owner = safe(function() return city:GetOwner() end)
        put("city.owner", city_owner)
        put("city.owner_is_me", city_owner == me)
        put("city.barbarian", city_owner == 63)
        local at_war = nil
        if city_owner == me then
            at_war = false
        elseif city_owner == 63 then
            at_war = true
        elseif city_owner ~= nil then
            at_war = safe(function()
                return player:GetDiplomacy():IsAtWarWith(city_owner)
            end)
        end
        if type(at_war) ~= "boolean" then at_war = nil end
        put("city.at_war_with_me", at_war)
        put("city.hostile", at_war)
        city_hostile = at_war
        read("city.population", function() return city:GetPopulation() end)

        local center_idx = safe(function()
            return GameInfo.Districts.DISTRICT_CITY_CENTER.Index
        end)
        local center = nil
        if center_idx ~= nil then
            center = safe(function()
                return city:GetDistricts():GetDistrict(center_idx)
            end)
        end
        put("city.center_district_found", center ~= nil)
        if center then
            read("city.defense_strength", function() return center:GetDefenseStrength() end)
            read("city.ranged_strength", function() return center:GetAttackStrength() end)
            read("city.garrison_max", function()
                return center:GetMaxDamage(DefenseTypes.DISTRICT_GARRISON)
            end)
            read("city.garrison_damage", function()
                return center:GetDamage(DefenseTypes.DISTRICT_GARRISON)
            end)
            read("city.wall_max", function()
                return center:GetMaxDamage(DefenseTypes.DISTRICT_OUTER)
            end)
            read("city.wall_damage", function()
                return center:GetDamage(DefenseTypes.DISTRICT_OUTER)
            end)
        end
        local buildings = safe(function() return city:GetBuildings() end)
        if buildings then
            local wall_names = {}
            local checked = pcall(function()
                for row in GameInfo.Buildings() do
                    local outer_hp = tonumber(row.OuterDefenseHitPoints) or 0
                    local outer_strength = tonumber(row.OuterDefenseStrength) or 0
                    if outer_hp > 0 or outer_strength > 0 then
                        if safe(function() return buildings:HasBuilding(row.Index) end) == true then
                            wall_names[#wall_names + 1] = row.BuildingType
                        end
                    end
                end
            end)
            put("city.wall_buildings_checked", checked)
            if checked then put("city.wall_buildings", table.concat(wall_names, ",")) end
        else
            put("city.wall_buildings_checked", false)
        end
    end
end
put("city_status", city_status)

local neighbors = {}
if tile_state == "visible" then
    local neighbor_n = 0
    for dy = -1, 1 do
        for dx = -1, 1 do
            if dx ~= 0 or dy ~= 0 then
                local nx, ny = tx + dx, ty + dy
                local np = safe(function() return Map.GetPlot(nx, ny) end)
                if np and safe(function() return np:GetX() end) == nx
                        and safe(function() return np:GetY() end) == ny then
                    local nd = safe(function() return Map.GetPlotDistance(tx, ty, nx, ny) end)
                    if type(nd) == "number" and nd == 1 then
                        neighbor_n = neighbor_n + 1
                        local nk = "neighbors." .. neighbor_n .. "."
                        put(nk .. "x", nx)
                        put(nk .. "y", ny)
                        local ntv = tile_visibility(nx, ny)
                        put(nk .. "visibility", ntv)
                        local crossing, river_status = nil, "unavailable"
                        if ntv == "unexplored" then
                            river_status = "neighbor_unexplored"
                        elseif ntv == "unknown" or ntv == "visibility_unavailable" then
                            river_status = "neighbor_visibility_unknown"
                        else
                            local ok_river, value = pcall(function()
                                return np:IsRiverCrossingToPlot(target_plot)
                            end)
                            if ok_river and type(value) == "boolean" then
                                crossing = value
                                river_status = "observed"
                            end
                        end
                        if crossing ~= nil then put(nk .. "river_crossing", crossing) end
                        put(nk .. "river_status", river_status)
                        neighbors[#neighbors + 1] = {
                            x = nx,
                            y = ny,
                            river_crossing = crossing,
                            river_status = river_status,
                        }
                    end
                end
            end
        end
    end
    put("neighbor_count", neighbor_n)
end

local active = __PLAYER_TURN__
local attack_mode = "no_visible_city"
if tile_state == "visible" and city_status == "visible_city" then
    if city_hostile == false then
        attack_mode = "target_not_hostile"
    elseif city_hostile == true then
        if active then attack_mode = "evaluated" else attack_mode = "not_player_turn" end
    else
        attack_mode = "hostility_unknown"
    end
end
put("melee_attack_mode", attack_mode)

local function emit_unit(prefix, u, owner)
    put(prefix .. "unit_id", safe(function() return u:GetID() end))
    put(prefix .. "owner", owner)
    read(prefix .. "name", function() return Locale.Lookup(u:GetName()) end)
    local type_idx = safe(function() return u:GetType() end)
    local info = nil
    if type_idx ~= nil then info = safe(function() return GameInfo.Units[type_idx] end) end
    put(prefix .. "unit_info_found", info ~= nil)
    if info then
        put(prefix .. "unit_type", info.UnitType)
        put(prefix .. "combat", info.Combat)
        put(prefix .. "ranged_combat", info.RangedCombat)
        put(prefix .. "bombard", info.Bombard)
        put(prefix .. "base_range", info.Range)
        put(prefix .. "domain", info.Domain)
        put(prefix .. "formation_class", info.FormationClass)
        put(prefix .. "promotion_class", info.PromotionClass)
    end
    put(prefix .. "x", safe(function() return u:GetX() end))
    put(prefix .. "y", safe(function() return u:GetY() end))
    local max_hp = safe(function() return u:GetMaxDamage() end)
    local damage = safe(function() return u:GetDamage() end)
    put(prefix .. "max_hp", max_hp)
    put(prefix .. "damage", damage)
    if type(max_hp) == "number" and type(damage) == "number" then
        put(prefix .. "hp", max_hp - damage)
    end
    put(prefix .. "moves_remaining", safe(function() return u:GetMovesRemaining() end))
    put(prefix .. "max_moves", safe(function() return u:GetMaxMoves() end))
    put(prefix .. "attacks_remaining", safe(function() return u:GetAttacksRemaining() end))
    put(prefix .. "fortify_turns", safe(function() return u:GetFortifyTurns() end))
    return info
end

local own_status = "ok"
local own_count = 0
local own_iter_ok = pcall(function()
    for _, unit_obj in player:GetUnits():Members() do
        local ux = safe(function() return unit_obj:GetX() end)
        local uy = safe(function() return unit_obj:GetY() end)
        local dead = safe(function()
            return unit_obj.IsDelayedDeath and unit_obj:IsDelayedDeath()
        end)
        if type(ux) == "number" and type(uy) == "number" and ux >= 0 and uy >= 0
                and dead ~= true then
            local udist = safe(function() return Map.GetPlotDistance(tx, ty, ux, uy) end)
            if type(udist) == "number" and udist <= radius then
                own_count = own_count + 1
                local k = "own_units." .. own_count .. "."
                local info = emit_unit(k, unit_obj, me)
                put(k .. "distance", udist)
                local zoc = safe(function() return unit_obj:HasMovedIntoZOC() end)
                put(k .. "zoc_locked", zoc)
                local engine_checked, can_attack_now = false, nil
                local limits = {}
                if attack_mode == "evaluated" and info ~= nil and udist == 1 then
                    local combat = tonumber(info.Combat) or 0
                    local ranged = tonumber(info.RangedCombat) or 0
                    local bombard = tonumber(info.Bombard) or 0
                    local melee_type = combat > 0 and ranged <= 0 and bombard <= 0
                        and info.Domain ~= "DOMAIN_AIR"
                    if melee_type then
                        local moves = safe(function() return unit_obj:GetMovesRemaining() end)
                        local attacks = safe(function() return unit_obj:GetAttacksRemaining() end)
                        if type(moves) ~= "number" or type(attacks) ~= "number" then
                            limits[#limits + 1] = "STATE_UNKNOWN"
                        elseif moves <= 0 or attacks <= 0 then
                            if moves <= 0 then limits[#limits + 1] = "NO_MOVES" end
                            if attacks <= 0 then limits[#limits + 1] = "NO_ATTACKS" end
                            can_attack_now = false
                        elseif zoc == true then
                            can_attack_now = false
                            limits[#limits + 1] = "ZOC_LOCKED"
                        else
                            local op_move = safe(function() return UnitOperationTypes.MOVE_TO end)
                            local confirmed = nil
                            if op_move ~= nil then
                                local ok_call, result = pcall(function()
                                    local params = {}
                                    if UnitOperationTypes.PARAM_X ~= nil then
                                        params[UnitOperationTypes.PARAM_X] = tx
                                    end
                                    if UnitOperationTypes.PARAM_Y ~= nil then
                                        params[UnitOperationTypes.PARAM_Y] = ty
                                    end
                                    if UnitOperationTypes.PARAM_MODIFIERS ~= nil
                                            and UnitOperationMoveModifiers ~= nil then
                                        params[UnitOperationTypes.PARAM_MODIFIERS] =
                                            UnitOperationMoveModifiers.ATTACK
                                    end
                                    return UnitManager.CanStartOperation(unit_obj, op_move, nil, params)
                                end)
                                if ok_call and type(result) == "boolean" then confirmed = result end
                            end
                            if confirmed == nil then
                                local ok_list, listed = pcall(function()
                                    return UnitManager.GetReachableTargets(unit_obj)
                                end)
                                if ok_list and type(listed) == "table" then
                                    local target_idx = safe(function() return target_plot:GetIndex() end)
                                    if target_idx ~= nil then
                                        local found = false
                                        for _, idx in ipairs(listed) do
                                            if idx == target_idx then found = true; break end
                                        end
                                        confirmed = found
                                    end
                                end
                            end
                            if type(confirmed) == "boolean" then
                                engine_checked = true
                                can_attack_now = confirmed
                                if not confirmed then limits[#limits + 1] = "NO_VALID_ATTACK" end
                            else
                                limits[#limits + 1] = "ENGINE_UNKNOWN"
                            end
                        end
                    end
                end
                put(k .. "engine_checked", engine_checked)
                if can_attack_now ~= nil then put(k .. "can_attack_city_now", can_attack_now) end
                put(k .. "limit_codes", table.concat(limits, ","))
            end
        end
    end
end)
if not own_iter_ok then own_status = "unavailable" end
put("own_units_status", own_status)
put("own_count", own_count)

-- Visible hostile units only: inspect each currently visible plot's unit
-- layer, require IsUnitVisible, and only then read owner/type/health.  Never
-- enumerate another player's full unit list.
local hostile_status = "ok"
local hostile_relation_unknown = false
local hostile_visibility_incomplete = false
local hostile_count = 0
if not vis then
    hostile_status = "visibility_unavailable"
else
    for dy = -radius, radius do
        for dx = -radius, radius do
            local ex, ey = tx + dx, ty + dy
            local exp = safe(function() return Map.GetPlot(ex, ey) end)
            if exp and safe(function() return exp:GetX() end) == ex
                    and safe(function() return exp:GetY() end) == ey then
                local edist = safe(function() return Map.GetPlotDistance(tx, ty, ex, ey) end)
                if type(edist) == "number" and edist <= radius then
                    local etv = tile_visibility(ex, ey)
                    if etv == "visible" then
                        local ok_units, plot_units = pcall(function()
                            return Units.GetUnitsInPlotLayerID(ex, ey, MapLayers.ANY)
                        end)
                        if not ok_units or type(plot_units) ~= "table" then
                            if hostile_status == "ok" then hostile_status = "partial" end
                        else
                            for _, enemy in pairs(plot_units) do
                                local shown = safe(function() return vis:IsUnitVisible(enemy) end)
                                if shown == true then
                                    local dead = safe(function()
                                        return enemy.IsDelayedDeath and enemy:IsDelayedDeath()
                                    end)
                                    if dead ~= true then
                                        local owner = safe(function() return enemy:GetOwner() end)
                                        if type(owner) == "number" and owner ~= me then
                                            local is_hostile = false
                                            local relation_ok = true
                                            if owner == 63 then
                                                is_hostile = true
                                            else
                                                local war = safe(function()
                                                    return player:GetDiplomacy():IsAtWarWith(owner)
                                                end)
                                                if type(war) ~= "boolean" then
                                                    relation_ok = false
                                                    hostile_relation_unknown = true
                                                elseif war then
                                                    is_hostile = true
                                                end
                                            end
                                            if relation_ok and is_hostile then
                                                hostile_count = hostile_count + 1
                                                local hk = "hostile_units." .. hostile_count .. "."
                                                emit_unit(hk, enemy, owner)
                                                put(hk .. "distance", edist)
                                            end
                                        end
                                    end
                                else
                                    -- Do not read identity/owner of an invisible
                                    -- unit; its presence means zero enemies is
                                    -- not confirmed.
                                    hostile_visibility_incomplete = true
                                    if shown == nil and hostile_status == "ok" then
                                        hostile_status = "partial"
                                    end
                                end
                            end
                        end
                    end
                end
            end
        end
    end
end
put("hostile_units_status", hostile_status)
put("hostile_relation_unknown", hostile_relation_unknown)
put("hostile_visibility_incomplete", hostile_visibility_incomplete)
put("hostile_count", hostile_count)

local scan_total, scan_visible, scan_fog, scan_unknown = 0, 0, 0, 0
for dy = -radius, radius do
    for dx = -radius, radius do
        local nx, ny = tx + dx, ty + dy
        local np = safe(function() return Map.GetPlot(nx, ny) end)
        if np and safe(function() return np:GetX() end) == nx
                and safe(function() return np:GetY() end) == ny then
            local nd = safe(function() return Map.GetPlotDistance(tx, ty, nx, ny) end)
            if type(nd) == "number" and nd <= radius then
                scan_total = scan_total + 1
                if vis then
                    local tv = tile_visibility(nx, ny)
                    if tv == "visible" then
                        scan_visible = scan_visible + 1
                    elseif tv == "unknown" then
                        scan_unknown = scan_unknown + 1
                    else
                        scan_fog = scan_fog + 1
                    end
                else
                    scan_unknown = scan_unknown + 1
                end
            end
        end
    end
end
put("scan.total_tiles", scan_total)
if vis then
    put("scan.visible_tiles", scan_visible)
    put("scan.fog_tiles", scan_fog)
else
    put("scan.visible_tiles", nil)
    put("scan.fog_tiles", nil)
end
put("scan.visibility_unknown_tiles", scan_unknown)
'''


def _number(value) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def _integer(value) -> bool:
    return type(value) is int


def _norm_distance(value):
    if not _number(value):
        return None
    return int(value) if float(value).is_integer() else round(float(value), 4)


def _codes(value) -> list[str]:
    if not isinstance(value, str):
        return []
    return [part for part in value.split(",") if part]


def _indexed(container, count, label: str) -> list[dict]:
    if type(count) is not int or count < 0:
        raise ValueError(f"缺少有效计数: {label}")
    if container is None:
        container = {}
    if not isinstance(container, dict) or len(container) != count:
        raise ValueError(f"观测数量不符: {label}")
    rows = []
    for i in range(1, count + 1):
        row = container.get(str(i))
        if not isinstance(row, dict):
            raise ValueError(f"观测不完整: {label} {i}")
        rows.append(row)
    return rows


def _schema(name: str):
    return next((item["inputSchema"] for item in TOOLS if item["name"] == name), None)


def _validate(name: str, args) -> dict:
    schema = _schema(name)
    if schema is None:
        raise ValueError("未知工具")
    if not isinstance(args, dict):
        raise ValueError("参数必须是对象")
    required = set(schema["required"])
    props = schema["properties"]
    if not required <= args.keys():
        raise ValueError("缺少必要参数")
    if not args.keys() <= props.keys():
        raise ValueError("包含未知参数")
    for key, value in args.items():
        spec = props[key]
        if spec["type"] == "integer":
            if type(value) is not int or not spec["minimum"] <= value <= spec["maximum"]:
                raise ValueError(f"无效参数: {key}")
    return schema


def _pool(maximum, damage):
    hp = maximum - damage if _number(maximum) and _number(damage) else None
    if _number(hp):
        hp = max(0, hp)
    ratio = (
        round(min(1.0, max(0.0, hp / maximum)), 4)
        if _number(hp) and _number(maximum) and maximum > 0
        else None
    )
    return {
        "hp": hp,
        "max_hp": maximum if _number(maximum) else None,
        "damage": damage if _number(damage) else None,
        "ratio": ratio,
    }


_WALL_RANKS = {
    "BUILDING_WALLS": 1,
    "BUILDING_CASTLE": 2,
    "BUILDING_STAR_FORT": 3,
    "BUILDING_TSIKHE": 4,
}
_WALL_TIERS = {
    "BUILDING_WALLS": "ancient",
    "BUILDING_CASTLE": "medieval",
    "BUILDING_STAR_FORT": "renaissance",
    "BUILDING_TSIKHE": "renaissance",
}


def _pick_wall(types: list[str]):
    known = [name for name in types if name in _WALL_RANKS]
    if known:
        return max(known, key=lambda name: _WALL_RANKS[name])
    return types[-1] if types else None


def _role_profile(raw: dict) -> dict:
    found = raw.get("unit_info_found") is True
    stats = {
        "combat_strength": raw.get("combat") if found else None,
        "ranged_strength": raw.get("ranged_combat") if found else None,
        "bombard_strength": raw.get("bombard") if found else None,
        "base_range": raw.get("base_range") if found else None,
        "domain": raw.get("domain") if found else None,
        "formation_class": raw.get("formation_class") if found else None,
        "promotion_class": raw.get("promotion_class") if found else None,
    }
    combat = stats["combat_strength"]
    ranged = stats["ranged_strength"]
    bombard = stats["bombard_strength"]
    if not found or not all(_number(value) for value in (combat, ranged, bombard)):
        return {
            **stats,
            "unit_type": raw.get("unit_type"),
            "role": "unknown",
            "combat_capable": None,
            "melee_capable": None,
            "stats_status": "unknown",
        }
    domain = stats["domain"]
    attack_capable = combat > 0 or ranged > 0 or bombard > 0
    if not attack_capable:
        role = "support_or_civilian"
    elif domain == "DOMAIN_AIR":
        role = "air"
    elif bombard > 0:
        role = "siege"
    elif ranged > 0:
        role = "naval_ranged" if domain == "DOMAIN_SEA" else "ranged"
    elif combat > 0:
        role = "naval_melee" if domain == "DOMAIN_SEA" else "melee"
    else:
        role = "unknown"
    return {
        **stats,
        "unit_type": raw.get("unit_type"),
        "role": role,
        "combat_capable": attack_capable,
        "melee_capable": role in ("melee", "naval_melee"),
        "stats_status": "known",
    }


def _unit_view(raw: dict) -> dict:
    profile = _role_profile(raw)
    max_hp = raw.get("max_hp")
    damage = raw.get("damage")
    hp = raw.get("hp")
    if not _number(hp) and _number(max_hp) and _number(damage):
        hp = max(0, max_hp - damage)
    if not _number(max_hp):
        max_hp = None
    if not _number(damage):
        damage = None
    hp_ratio = (
        round(min(1.0, max(0.0, hp / max_hp)), 4)
        if _number(hp) and _number(max_hp) and max_hp > 0
        else None
    )
    damaged = hp < max_hp if _number(hp) and _number(max_hp) else None
    return {
        "unit_id": raw.get("unit_id"),
        "owner": raw.get("owner"),
        "name": raw.get("name"),
        "x": raw.get("x"),
        "y": raw.get("y"),
        "distance": _norm_distance(raw.get("distance")),
        **profile,
        "hp": hp,
        "max_hp": max_hp,
        "damage": damage,
        "hp_ratio": hp_ratio,
        "damaged": damaged,
        "moves_remaining": raw.get("moves_remaining"),
        "max_moves": raw.get("max_moves"),
        "attacks_remaining": raw.get("attacks_remaining"),
        "fortify_turns": raw.get("fortify_turns"),
        "zoc_locked": raw.get("zoc_locked") if type(raw.get("zoc_locked")) is bool else None,
    }


def _water_status(raw: dict) -> str:
    fresh, coastal = raw.get("is_fresh_water"), raw.get("is_coastal_land")
    if fresh is True:
        return "fresh"
    if coastal is True:
        return "coastal"
    if fresh is False and coastal is False:
        return "dry"
    return "unknown"


def _defense_score(raw: dict):
    hills, river = raw.get("is_hills"), raw.get("is_river")
    adjacent_visible = raw.get("adjacent_hills_visible")
    adjacent_unknown = raw.get("adjacent_hills_unknown")
    if type(hills) is not bool or type(river) is not bool:
        return None, "unknown"
    adj = adjacent_visible if type(adjacent_visible) is int else 0
    unknown = adjacent_unknown if type(adjacent_unknown) is int else 0
    score = (2 if hills else 0) + (1 if river else 0) + min(3, max(0, adj))
    status = "partial_visibility" if unknown > 0 else "complete_visible_neighborhood"
    return score, status


_RESOURCE_WEIGHTS = {
    "RESOURCECLASS_LUXURY": ("luxury", 4.0),
    "RESOURCECLASS_STRATEGIC": ("strategic", 4.0),
    "RESOURCECLASS_BONUS": ("bonus", 1.0),
}


def _resources(raw: dict) -> list[dict]:
    rows = _indexed(raw.get("resources"), raw.get("resource_count"), "resources")
    result = []
    for row in rows:
        kind, weight = _RESOURCE_WEIGHTS.get(
            row.get("class"), ("unknown", 0.0)
        )
        result.append({
            "type": row.get("type"),
            "class": row.get("class"),
            "kind": kind,
            "weight": weight,
            "x": row.get("x"),
            "y": row.get("y"),
            "distance": _norm_distance(row.get("distance")),
            "visibility": "visible_unlocked",
        })
    return result


def _loyalty_hint(raw: dict, own_cities_known: bool) -> dict:
    own = raw.get("loyalty_own_pressure")
    foreign = raw.get("loyalty_foreign_pressure")
    hidden = raw.get("loyalty_hidden_tiles")
    total = raw.get("loyalty_total_tiles")
    foreign_count = raw.get("loyalty_visible_foreign_cities")
    numeric = all(_number(value) for value in (own, foreign))
    if not numeric or type(hidden) is not int or type(total) is not int:
        return {
            "risk_hint": "unknown",
            "engine_verified": False,
            "reason": "忠诚启发式所需城市/可见性数据不完整",
            "own_pressure_estimate": None,
            "foreign_pressure_estimate": None,
            "visible_foreign_cities_nearby": foreign_count if type(foreign_count) is int else None,
            "unobserved_tiles_within_9": hidden if type(hidden) is int else None,
        }
    if foreign_count == 0:
        risk = "low_hint" if hidden == 0 and own_cities_known else "unknown"
    elif foreign > max(own, 0.0) * 1.5 or foreign > 0 and own <= 0:
        risk = "elevated_hint"
    else:
        risk = "contested_hint"
    return {
        "risk_hint": risk,
        "engine_verified": False,
        "kind": "population_distance_heuristic_only",
        "own_pressure_estimate": round(own, 3),
        "foreign_pressure_estimate": round(foreign, 3),
        "visible_foreign_cities_nearby": foreign_count,
        "unobserved_tiles_within_9": hidden,
        "tiles_within_9": total,
        "known_city_enumeration_ok": own_cities_known,
        "pressure_model": "known cities within 9: sum(population*(10-distance)/10); own cities always known, foreign cities only if currently visible",
        "not_modeled": ["age", "policies", "governors", "religion", "city-state pressure", "foreign cities in fog"],
    }


def _loyalty_penalty(loyalty: dict, raw: dict) -> float:
    risk = loyalty.get("risk_hint")
    if risk == "elevated_hint":
        own = raw.get("loyalty_own_pressure")
        foreign = raw.get("loyalty_foreign_pressure")
        if _number(own) and _number(foreign):
            return round(min(8.0, max(2.0, (foreign - own) * 0.6)), 2)
        return 4.0
    if risk == "contested_hint":
        foreign = raw.get("loyalty_foreign_pressure")
        return round(min(2.0, max(0.5, (foreign or 0.0) * 0.1)), 2)
    return 0.0


def _candidate_score(raw: dict, c: dict, raw_top: dict, floors: dict, area: dict,
                     loyalty: dict, resources: list[dict], hostiles: list[dict]) -> dict:
    raw_food = c.get("food")
    raw_prod = c.get("production")
    food_floor = floors["food"]
    prod_floor = floors["production"]
    center_food_eff = max(raw_food, food_floor) if _number(raw_food) and _number(food_floor) else None
    center_prod_eff = max(raw_prod, prod_floor) if _number(raw_prod) and _number(prod_floor) else None
    components = {
        "center_food": round(3.0 * center_food_eff, 2) if _number(center_food_eff) else None,
        "center_production": round(2.5 * center_prod_eff, 2) if _number(center_prod_eff) else None,
        "area_food": None,
        "area_production": None,
        "water": None,
        "defense": None,
        "resources": round(sum(r["weight"] for r in resources), 2),
        "visible_hostile_penalty": None,
        "loyalty_hint_penalty": None,
    }
    water = c.get("water_status")
    if water in ("fresh", "coastal", "dry"):
        components["water"] = {"fresh": 12.0, "coastal": 5.0, "dry": 0.0}[water]
    defense = c.get("defense_score")
    if _number(defense):
        components["defense"] = round(1.5 * defense, 2)
    if area["yield_samples"] > 0:
        area_food_avg = area["food_sum"] / area["yield_samples"]
        area_prod_avg = area["production_sum"] / area["yield_samples"]
        components["area_food"] = round(1.5 * area_food_avg, 2)
        components["area_production"] = round(1.5 * area_prod_avg, 2)
        area["food_average"] = round(area_food_avg, 4)
        area["production_average"] = round(area_prod_avg, 4)
    else:
        area["food_average"] = None
        area["production_average"] = None
    scan_ok = raw_top.get("hostile_scan_ok") is True
    nearest_hostile = c.get("nearest_hostile_distance")
    if scan_ok:
        if _number(nearest_hostile) and nearest_hostile <= THREAT_RADIUS:
            components["visible_hostile_penalty"] = round(max(0.0, 9.0 - 2.0 * nearest_hostile), 2)
        else:
            components["visible_hostile_penalty"] = 0.0
    components["loyalty_hint_penalty"] = _loyalty_penalty(loyalty, c)
    penalty_keys = {"visible_hostile_penalty", "loyalty_hint_penalty"}
    score = sum(
        value for key, value in components.items()
        if key not in penalty_keys and _number(value)
    )
    score -= sum(
        value for key, value in components.items()
        if key in penalty_keys and _number(value)
    )
    score = round(score, 2)
    return {
        "score": score,
        "score_components": components,
        "score_is_complete": all(_number(value) for value in components.values()),
        "center_food_effective": center_food_eff,
        "center_production_effective": center_prod_eff,
    }


def _expansion_known_city_rows(c: dict) -> list[dict]:
    rows = _indexed(c.get("cities"), c.get("city_count"), "candidate cities")
    return [
        {**row, "distance": _norm_distance(row.get("distance"))}
        for row in rows
    ]


def _shape_expansion(raw: dict, unit_id: int) -> dict:
    if raw.get("found") is not True:
        raise ValueError("未找到本地单位，请使用完整 unit_id")
    if raw.get("unit_alive") is not True:
        raise ValueError("该本地单位不在棋盘上或已阵亡")
    if raw.get("unit_info_found") is not True:
        raise ValueError("无法确认该单位是开拓者（单位定义不可用）")
    if raw.get("is_settler") is not True:
        raise ValueError(f"该单位不是开拓者（{raw.get('unit_type') or 'unknown'}）")

    food_floor = raw.get("settle_food_floor")
    prod_floor = raw.get("settle_prod_floor")
    floor_from_game = _number(food_floor) and _number(prod_floor)
    floors = {
        "food": food_floor if _number(food_floor) else 2.0,
        "production": prod_floor if _number(prod_floor) else 1.0,
        "source": "GlobalParameters.YIELD_*_CITY_TERRAIN_REPLACE"
        if floor_from_game
        else "fallback_2_food_1_production",
    }
    ux, uy = raw.get("unit_x"), raw.get("unit_y")
    current_raw = raw.get("current") if isinstance(raw.get("current"), dict) else {}
    current_checked = raw.get("current_found_checked") is True and type(raw.get("current_can_found")) is bool
    current_can_found = raw.get("current_can_found") if current_checked else None
    current_visibility = raw.get("current_visibility")
    current_effective_food = (
        max(current_raw["food"], floors["food"])
        if _number(current_raw.get("food"))
        else None
    )
    current_effective_prod = (
        max(current_raw["production"], floors["production"])
        if _number(current_raw.get("production"))
        else None
    )
    current_position = {
        "x": ux,
        "y": uy,
        "visibility": current_visibility if isinstance(current_visibility, str) else "unknown",
        "tile": {
            key: current_raw.get(key)
            for key in (
                "terrain", "is_water", "is_mountain", "is_impassable", "is_city",
                "owner", "is_hills", "is_river", "is_fresh_water", "is_coastal_land",
                "food", "production",
            )
            if key in current_raw
        } if current_raw else None,
        "legal": {
            "verified_by_engine": current_checked,
            "can_found_city": current_can_found,
            "source": "UnitManager.CanStartOperation(unit, UnitOperationTypes.FOUND_CITY, nil, false)",
            "scope": "current_position_only",
            "label": (
                "当前位置·引擎校验可建城" if current_can_found is True
                else "当前位置·引擎校验不可建城" if current_can_found is False
                else "当前位置·引擎校验不可用"
            ),
        },
        "yield_model": {
            "raw_food": current_raw.get("food") if _number(current_raw.get("food")) else None,
            "raw_production": current_raw.get("production") if _number(current_raw.get("production")) else None,
            "effective_food": current_effective_food,
            "effective_production": current_effective_prod,
        },
    }
    legality_summary = {
        "current_position": current_position["legal"],
        "other_candidates": {
            "verified_by_engine": False,
            "can_found_city": None,
            "status": "projected_unverified",
            "label": "非当前位置·预计候选（未由引擎验证合法性）",
            "note": "仅在最终到达的当前位置重新查询 FOUND_CITY；工具不会移动或建城。",
        },
        "coordinate_distinction": "recommendations[].legality 中 status=engine_verified_current_position 仅指当前位置；projected_unverified 仅是按可见地形/已知城市间距的预计候选。",
    }

    candidate_rows = _indexed(raw.get("candidates"), raw.get("candidate_count"), "candidates")
    own_cities_ok = raw.get("known_cities_ok") is True
    raw_scan_ok = raw.get("hostile_scan_ok") is True
    views = []
    for c in candidate_rows:
        x, y = c.get("x"), c.get("y")
        if type(x) is not int or type(y) is not int:
            raise ValueError("候选格坐标观测不完整")
        resources = _resources(c)
        city_rows = _expansion_known_city_rows(c)
        hostiles = _indexed(c.get("hostiles"), c.get("hostile_count_visible"), "candidate hostiles")
        hostiles = [
            {**row, "distance": _norm_distance(row.get("distance"))}
            for row in hostiles
        ]
        area_total = c.get("area_total_tiles")
        area_visible = c.get("area_visible_tiles")
        area_hidden = c.get("area_hidden_tiles")
        yield_samples = c.get("area_yield_samples")
        area = {
            "total_tiles": area_total if _integer(area_total) else None,
            "visible_tiles": area_visible if _integer(area_visible) else None,
            "hidden_tiles": area_hidden if _integer(area_hidden) else None,
            "food_sum": c.get("area_food_sum") if _number(c.get("area_food_sum")) else None,
            "production_sum": c.get("area_prod_sum") if _number(c.get("area_prod_sum")) else None,
            "yield_samples": yield_samples if _integer(yield_samples) else 0,
            "yield_unknown_visible_tiles": c.get("area_yield_unknown")
            if _integer(c.get("area_yield_unknown")) else None,
            "food_average": None,
            "production_average": None,
        }
        area["yield_complete_on_visible_tiles"] = (
            area["yield_samples"] == area["visible_tiles"]
            if _integer(area["visible_tiles"]) else False
        )
        c["water_status"] = _water_status(c)
        defense_score, defense_status = _defense_score(c)
        c["defense_score"] = defense_score
        loyalty = _loyalty_hint(c, own_cities_ok)
        score = _candidate_score(raw, c, raw, floors, area, loyalty, resources, hostiles)
        is_current = x == ux and y == uy
        engine_checked = is_current and c.get("engine_checked") is True and type(c.get("current_can_found")) is bool
        can_now = c.get("current_can_found") if engine_checked else None
        if is_current and engine_checked:
            legality = {
                "status": "engine_verified_current_position",
                "verified_by_engine": True,
                "can_found_city": can_now,
                "scope": "current_position_only",
                "label": "当前位置·引擎校验可建城" if can_now else "当前位置·引擎校验不可建城",
                "note": "引擎只对单位当前位置给出 FOUND_CITY 结果；此结论不外推到其他坐标。",
            }
        elif is_current:
            legality = {
                "status": "current_position_check_unavailable",
                "verified_by_engine": False,
                "can_found_city": None,
                "scope": "current_position_only",
                "label": "当前位置·引擎校验不可用（合法未知）",
                "note": "未取得当前位置引擎校验；不可把预计候选当作合法。",
            }
        else:
            legality = {
                "status": "projected_unverified",
                "verified_by_engine": False,
                "can_found_city": None,
                "scope": "projected_position",
                "label": "预计候选·未由引擎验证合法性",
                "note": "只按玩家可见地形、资源、已知城市间距等启发式比选；移动后在最终位置复查。",
            }
        known_city_blocked = c.get("known_city_blocked") is True
        excluded_reason = None
        if is_current and engine_checked and not can_now:
            excluded_reason = "engine_refuses_current_position"
        elif not (is_current and engine_checked) and known_city_blocked:
            excluded_reason = "known_city_spacing_screen"
        views.append({
            "x": x, "y": y, "candidate_index": c.get("index"),
            "distance": _norm_distance(c.get("distance")), "is_current_position": is_current,
            "reachable_this_turn": c.get("reachable_this_turn") if type(c.get("reachable_this_turn")) is bool else None,
            "terrain": c.get("terrain"), "feature": c.get("feature"),
            "water_status": c.get("water_status"),
            "is_fresh_water": c.get("is_fresh_water") if type(c.get("is_fresh_water")) is bool else None,
            "is_coastal_land": c.get("is_coastal_land") if type(c.get("is_coastal_land")) is bool else None,
            "is_hills": c.get("is_hills") if type(c.get("is_hills")) is bool else None,
            "is_river": c.get("is_river") if type(c.get("is_river")) is bool else None,
            "defense_score": defense_score, "defense_status": defense_status,
            "adjacent_hills_visible": c.get("adjacent_hills_visible")
            if _integer(c.get("adjacent_hills_visible")) else None,
            "adjacent_hills_unknown": c.get("adjacent_hills_unknown")
            if _integer(c.get("adjacent_hills_unknown")) else None,
            "center_food": c.get("food") if _number(c.get("food")) else None,
            "center_production": c.get("production") if _number(c.get("production")) else None,
            "area": area, "resources": resources, "cities": city_rows,
            "nearest_known_city_distance": _norm_distance(c.get("nearest_city_distance")),
            "nearest_known_city": {
                "city_id": c.get("nearest_city_id"), "owner": c.get("nearest_city_owner"),
                "name": c.get("nearest_city_name"), "source": c.get("nearest_city_source"),
            } if _norm_distance(c.get("nearest_city_distance")) is not None else None,
            "known_city_blocked": known_city_blocked,
            "hostiles": hostiles,
            "hostile_count_visible": c.get("hostile_count_visible")
            if _integer(c.get("hostile_count_visible")) else None,
            "nearest_hostile_distance": _norm_distance(c.get("nearest_hostile_distance")),
            "loyalty": loyalty, "score": score["score"],
            "score_components": score["score_components"],
            "score_is_complete": score["score_is_complete"],
            "center_food_effective": score["center_food_effective"],
            "center_production_effective": score["center_production_effective"],
            "legality": legality, "excluded_reason": excluded_reason,
        })

    eligible = [view for view in views if view["excluded_reason"] is None]
    eligible.sort(key=lambda view: (-view["score"], view["distance"], view["y"], view["x"]))
    best_score = eligible[0]["score"] if eligible else None
    chosen = eligible[:MAX_RECOMMENDATIONS]
    recommendations = []
    for rank, view in enumerate(chosen, 1):
        x, y = view["x"], view["y"]
        is_current = view["is_current_position"]
        area = view["area"]
        legal = view["legality"]
        score_gap = round(best_score - view["score"], 2) if _number(best_score) else None
        if is_current:
            move_label = "已在当前位置，无需移动"
        elif view["reachable_this_turn"] is True:
            move_label = f"距当前位置 {view['distance']} 格；UnitManager.GetReachableMovement 显示本回合可达"
        elif view["reachable_this_turn"] is False:
            move_label = f"距当前位置 {view['distance']} 格；本回合不可达（或当前无剩余移动力），需后续周转"
        else:
            move_label = f"距当前位置 {view['distance']} 格；本回合可达性未知（移动范围读取不可用）"
        costs = [move_label + "。"]
        if score_gap is not None and score_gap > 0:
            costs.append(f"评分比首选低 {score_gap:.2f} 分（启发式，不是胜率/收益预测）。")
        if (_number(view["center_food_effective"]) and _number(current_effective_food)
                and _number(view["center_production_effective"]) and _number(current_effective_prod)):
            costs.append(
                "含城心保底模型的粮/锤相对当前位置：粮 {:+.2f}、锤 {:+.2f}；实际建城后以游戏为准。".format(
                    view["center_food_effective"] - current_effective_food,
                    view["center_production_effective"] - current_effective_prod,
                )
            )
        if view["nearest_known_city_distance"] is not None:
            costs.append(
                f"距最近已知城市 {view['nearest_known_city_distance']} 格（仅自己城市 + 当前可见外国城市；<=3 作为间距筛选）。"
            )
        hostile_count = view["hostile_count_visible"]
        hidden_area = area["hidden_tiles"]
        if hostile_count is not None and hostile_count > 0:
            costs.append(
                f"威胁半径 {THREAT_RADIUS} 内可见敌对战斗单位 {hostile_count} 个，最近距离 {view['nearest_hostile_distance']} 格。"
            )
        elif raw_scan_ok and hidden_area == 0:
            costs.append(f"威胁半径 {THREAT_RADIUS} 内所有格可见且敌情枚举成功：已确认敌对战斗单位为 0。")
        elif raw_scan_ok:
            costs.append(
                f"威胁半径 {THREAT_RADIUS} 内观察到 0 个可见敌对单位，但有 {hidden_area} 个非可见格：范围内总数未知，不能当作安全/零敌。"
            )
        elif raw.get("hostile_visibility_incomplete") is True:
            costs.append(
                "威胁半径内存在当前不可见单位（IsUnitVisible=false）或不可见性读取失败：未读取其归属，可见敌对单位为 0 但范围内总数未知，不能当作零敌。"
            )
        else:
            costs.append("敌对战斗单位扫描不可用：威胁未知，不能当作零敌。")
        costs.append(
            f"忠诚提示={view['loyalty']['risk_hint']}；该提示按已知城市人口×距离近似，非引擎忠诚预测。"
        )
        recheck = []
        if is_current and legal["verified_by_engine"]:
            recheck.append("当前位置：执行前确认仍是同一开拓者、同一回合、仍在当前格，并重新看引擎 FOUND_CITY 结果；本工具未建城。")
        else:
            recheck.append("预计候选：移动前不视为已合法；抵达后立刻重新调用 advisor_expansion，以新当前位置的引擎 FOUND_CITY 校验为准。")
        recheck.append("复查实际移动路径、剩余移动力与本回合可达性；Map.GetPlotDistance 只是格距，不等于移动力开销。")
        if area["hidden_tiles"] is not None and area["hidden_tiles"] > 0:
            recheck.append(f"腹地/间距扫描半径 {WORK_RADIUS} 内有 {area['hidden_tiles']} 个非可见格：先侦察；未知产出、资源和城中转/敌对情况未计入。")
        if view["loyalty"]["risk_hint"] != "low_hint":
            recheck.append("建城前在游戏内核查周围文明/城邦城市、总督、政策、时代、宗教等忠诚因素并复查（提示不是保证）。")
        if (hostile_count or (hidden_area or 0) > 0 or not raw_scan_ok
                or raw.get("hostile_visibility_incomplete") is True):
            recheck.append("移动后或下回合复查相邻可见敌对单位；雾内/不可见单位未知，未见不等于不存在。")
        if is_current and not legal["verified_by_engine"]:
            recheck.append("当前位置引擎校验未取得；不要直接建城，先在游戏内确认操作按钮/原因并复查。")
        recommendations.append({
            "rank": rank,
            "x": x,
            "y": y,
            "score": view["score"],
            "score_components": view["score_components"],
            "score_is_complete": view["score_is_complete"],
            "score_confidence": "medium"
            if view["score_is_complete"] and area["hidden_tiles"] == 0 and raw_scan_ok
            else "low",
            "legality": legal,
            "movement": {
                "distance_from_settler": view["distance"],
                "distance_basis": "Map.GetPlotDistance",
                "at_current_position": is_current,
                "this_turn_reachable": view["reachable_this_turn"],
                "reachable_status": "at_current_position" if is_current else (
                    "reachable_this_turn" if view["reachable_this_turn"] is True else
                    "not_reachable_this_turn" if view["reachable_this_turn"] is False else
                    "unknown"
                ),
            },
            "terrain": {
                "terrain": view["terrain"], "feature": view["feature"],
                "water_status": view["water_status"],
                "is_fresh_water": view["is_fresh_water"],
                "is_coastal_land": view["is_coastal_land"],
                "water_basis": "player-visible tile flags IsFreshWater/IsCoastalLand; fresh > coastal > dry",
            },
            "defense": {
                "score": view["defense_score"],
                "status": view["defense_status"],
                "is_hills": view["is_hills"],
                "is_river": view["is_river"],
                "hills_bonus": 2, "river_bonus": 1, "adjacent_hills_cap": 3,
                "adjacent_hills_visible": view["adjacent_hills_visible"],
                "adjacent_hills_unknown": view["adjacent_hills_unknown"],
                "note": "地形防御启发式，不是单位战斗力/战斗结果预测。",
            },
            "yields": {
                "raw_center_food": view["center_food"],
                "raw_center_production": view["center_production"],
                "effective_center_food": view["center_food_effective"],
                "effective_center_production": view["center_production_effective"],
                "city_center_floor_model": floors,
                "work_radius": WORK_RADIUS,
                "area_total_tiles": area["total_tiles"],
                "area_visible_tiles": area["visible_tiles"],
                "area_hidden_tiles": area["hidden_tiles"],
                "area_food_sum_visible": area["food_sum"],
                "area_production_sum_visible": area["production_sum"],
                "area_yield_samples": area["yield_samples"],
                "area_yield_unknown_visible_tiles": area["yield_unknown_visible_tiles"],
                "area_food_average_visible": area["food_average"],
                "area_production_average_visible": area["production_average"],
                "area_yield_complete_on_visible_tiles": area["yield_complete_on_visible_tiles"],
                "hidden_tiles_not_counted_as_zero": True,
            },
            "resources": view["resources"],
            "known_cities": {
                "nearest": view["nearest_known_city"],
                "nearest_distance": view["nearest_known_city_distance"],
                "nearby_within_9": view["cities"],
                "known_city_blocked": view["known_city_blocked"],
                "screen_threshold": CITY_SPACING_SCREEN,
                "scope": "own cities + currently visible foreign city centers only; fogged foreign cities are unknown",
            },
            "threats": {
                "threat_radius": THREAT_RADIUS,
                "observed_visible_hostile_combat_units": view["hostiles"],
                "visible_hostile_count": view["hostile_count_visible"],
                "nearest_visible_hostile_distance": view["nearest_hostile_distance"],
                "hostile_scan_ok": raw_scan_ok,
                "area_hidden_tiles": area["hidden_tiles"],
                "total_known_only_if_scan_complete": bool(raw_scan_ok and area["hidden_tiles"] == 0),
            },
            "loyalty": view["loyalty"],
            "costs": costs,
            "recheck": recheck,
        })

    blocked = [
        {
            "x": view["x"], "y": view["y"], "reason": view["excluded_reason"],
            "legality_status": view["legality"]["status"],
            "known_city_distance": view["nearest_known_city_distance"],
        }
        for view in views if view["excluded_reason"] is not None
    ]
    current_legality = current_position["legal"]
    next_action = (
        "当前位置引擎校验可立即建城，但本工具未执行建城；其他坐标均为预计候选。"
        if current_legality["can_found_city"] is True
        else (
            f"当前没有可推荐的可见候选（可见性/合法性/候选数据不足或未知）：{raw.get('scan', {}).get('fog_tiles', 0)} 个周围格非可见。"
            "当前位置引擎校验未确认可建城；不要推断合法，先恢复可见性/侦察并复查当前位置与周围。"
            if not recommendations
            else "当前位置未确认可建城；优先查看推荐坐标的代价与复查清单，移动到最终位置后再调用本工具验证当前位置合法性。"
        )
    )
    return {
        "tool": "advisor_expansion",
        "read_only": True,
        "source": "InGame",
        "perspective": "player",
        "player_id": raw.get("player"),
        "unit": {
            "unit_id": unit_id,
            "unit_type": raw.get("unit_type"),
            "name": raw.get("unit_name"),
            "x": ux, "y": uy,
            "is_settler": True,
            "moves_remaining": raw.get("unit_moves_remaining")
            if _number(raw.get("unit_moves_remaining")) else None,
            "max_moves": raw.get("unit_max_moves") if _number(raw.get("unit_max_moves")) else None,
        },
        "current_position": current_position,
        "legality": legality_summary,
        "recommendations": recommendations,
        "blocked_candidates": blocked,
        "scan": {
            "search_radius": EXPANSION_RADIUS,
            "work_radius": WORK_RADIUS,
            "threat_radius": THREAT_RADIUS,
            "loyalty_radius": LOYALTY_RADIUS,
            "eligible_candidates": len(eligible),
            "candidates_total": len(views),
            "fog_tiles_not_candidates": raw.get("scan", {}).get("fog_tiles"),
            "hostile_visibility_incomplete": raw.get("hostile_visibility_incomplete") is True,
            "excluded_or_unreadable": {
                "water": raw.get("scan", {}).get("water_tiles"),
                "mountain": raw.get("scan", {}).get("mountain_tiles"),
                "impassable": raw.get("scan", {}).get("impassable_tiles"),
                "existing_city": raw.get("scan", {}).get("city_tiles"),
                "existing_district": raw.get("scan", {}).get("district_tiles"),
                "foreign_territory": raw.get("scan", {}).get("foreign_territory_tiles"),
                "unreadable": raw.get("scan", {}).get("unreadable_tiles"),
            },
            "visible_only": True,
        },
        "next_action": next_action,
        "suggested_next_step": "仅作建议：先读recommendations[].legality与costs/recheck；移动后在最终位置复查，所有操作由玩家/其他工具自行决定，本工具不执行。",
        "limitations": [
            "候选格必须是玩家当前可见格；雾格不读取地形/产出/资源，不被当作0产出或安全。",
            "只有当前位置的 FOUND_CITY 结果来自引擎；非当前位置仅为预计候选，未声明合法。",
            "防御评分是丘陵/河流/可见邻丘启发式；忠诚风险只按已知城市人口×距离近似，均非引擎预测；未建模政策/总督/时代/宗教等。",
            "已知城市间距筛选用自己城市 + 当前可见外国城市中心；雾中城市、游民/单位阻挡、其他未知规则可能改变最终合法性。",
            "邻近敌对单位仅统计当前玩家可见且 IsUnitVisible 为真的战斗单位；隐形和雾内未知，未见不等于零敌。",
            "建议不等于执行（不执行任何操作）：未移动、未建城、未结束回合。",
        ],
        "actions": {
            "executed": False,
            "orders_issued": False,
            "unit_moved": False,
            "city_founded": False,
            "advisory_only": True,
        },
    }


def _front_empty(result: dict, status: str, visibility: str) -> dict:
    result.update(
        status=status,
        visibility=visibility,
        target_tile=None,
        city=None,
        city_status="not_checked",
        diplomacy=None,
        own_units_status="not_scanned",
        own_units=None,
        own_units_count=None,
        own_melee_units=None,
        reinforcements=None,
        hostile_units_status="not_scanned",
        hostile_units=None,
        hostile_visible_count=None,
        hostile_total_within_radius=None,
        hostile_total_known=False,
        target_neighbors=None,
        melee_capture={"status": "not_evaluated", "city_defenses_broken": None,
                        "capture_ready_melee_ids": None, "capture_ready_count": None,
                        "can_capture_city_now": None, "can_attack_city_now_ids": None,
                        "note": "未执行攻击评估"},
        risks=[],
        evidence=[],
        next_steps=[],
        unknowns=[],
    )
    return result


def _shape_front(raw: dict, x: int, y: int, radius: int) -> dict:
    session = raw.pop("_session", {}) if isinstance(raw.get("_session"), dict) else {}
    result = {
        "tool": "advisor_front",
        "read_only": True,
        "source": "InGame",
        "perspective": "player",
        "player_id": session.get("player") if session.get("player") is not None else raw.get("player"),
        "target": {"x": x, "y": y, "radius": radius},
        "read_scope": {
            "dynamic_data": "local player visible data only",
            "radius_limit": FRONT_MAX_RADIUS,
            "default_radius": FRONT_DEFAULT_RADIUS,
        },
    }
    if raw.get("status") == "out_of_bounds":
        _front_empty(result, "out_of_bounds", "out_of_bounds")
        result["next_steps"] = ["检查 x,y 是否在当前地图范围内（0 <= x < width，0 <= y < height），再用合法坐标复查。"]
        result["actions"] = {"executed": False, "orders_issued": False,
                             "war_declared": False, "advisory_only": True}
        return result

    visibility = raw.get("visibility") if isinstance(raw.get("visibility"), str) else "unknown"
    raw_city_status = raw.get("city_status") if isinstance(raw.get("city_status"), str) else "unknown"
    if visibility != "visible":
        status = {
            "revealed": "revealed_fog",
            "unexplored": "unexplored",
            "visibility_unavailable": "visibility_unavailable",
            "unknown": "visibility_unknown",
        }.get(visibility, "visibility_unknown")
        city_status = "not_visible"
    else:
        city_status = raw_city_status
        status = {
            "visible_city": "visible_city",
            "visible_no_city": "visible_no_city",
            "city_lookup_unavailable": "city_lookup_unavailable",
        }.get(city_status, "unknown")

    tile_raw = raw.get("tile") if isinstance(raw.get("tile"), dict) else {}
    target_tile = None
    if visibility == "visible":
        target_tile = {
            "x": tile_raw.get("x", x), "y": tile_raw.get("y", y),
            "terrain": tile_raw.get("terrain"),
            "feature": tile_raw.get("feature"),
            "is_water": tile_raw.get("is_water") if type(tile_raw.get("is_water")) is bool else None,
            "is_hills": tile_raw.get("is_hills") if type(tile_raw.get("is_hills")) is bool else None,
            "is_river": tile_raw.get("is_river") if type(tile_raw.get("is_river")) is bool else None,
            "is_fresh_water": tile_raw.get("is_fresh_water")
            if type(tile_raw.get("is_fresh_water")) is bool else None,
            "is_coastal_land": tile_raw.get("is_coastal_land")
            if type(tile_raw.get("is_coastal_land")) is bool else None,
            "owner": tile_raw.get("owner"),
            "is_city": tile_raw.get("is_city") if type(tile_raw.get("is_city")) is bool else None,
        }

    city = None
    city_hostile = None
    city_raw = raw.get("city") if isinstance(raw.get("city"), dict) else None
    if visibility == "visible" and city_status == "visible_city" and city_raw:
        health = _pool(city_raw.get("garrison_max"), city_raw.get("garrison_damage"))
        walls = _pool(city_raw.get("wall_max"), city_raw.get("wall_damage"))
        wall_max = city_raw.get("wall_max")
        wall_names = _codes(city_raw.get("wall_buildings"))
        wall_building = _pick_wall(wall_names)
        walls.update(
            present=(wall_max > 0) if _number(wall_max) else None,
            building=wall_building,
            buildings=wall_names,
            tier=_WALL_TIERS.get(wall_building) if isinstance(wall_building, str) else None,
            buildings_checked=city_raw.get("wall_buildings_checked") is True,
        )
        city_hostile = city_raw.get("hostile") if type(city_raw.get("hostile")) is bool else None
        city = {
            "city_id": city_raw.get("city_id"),
            "name": city_raw.get("name"),
            "owner": city_raw.get("owner"),
            "owner_is_me": city_raw.get("owner_is_me") is True,
            "barbarian": city_raw.get("barbarian") is True,
            "at_war_with_me": city_raw.get("at_war_with_me")
            if type(city_raw.get("at_war_with_me")) is bool else None,
            "hostile": city_hostile,
            "population": city_raw.get("population") if _number(city_raw.get("population")) else None,
            "center_district_found": city_raw.get("center_district_found") is True,
            "defense_strength": city_raw.get("defense_strength")
            if _number(city_raw.get("defense_strength")) else None,
            "ranged_strength": city_raw.get("ranged_strength")
            if _number(city_raw.get("ranged_strength")) else None,
            "health": health,
            "walls": walls,
            "has_walls": walls["present"],
        }

    # Nearby river-crossing edges for visible target; map by coordinate for
    # adjacent own units.  Non-adjacent routes are explicitly not evaluated.
    neighbor_raw = raw.get("neighbors") if isinstance(raw.get("neighbors"), dict) else {}
    neighbors = None
    neighbor_by_xy = {}
    if visibility == "visible" and raw.get("neighbor_count") is not None:
        raw_neighbors = _indexed(neighbor_raw, raw.get("neighbor_count"), "neighbors")
        neighbors = []
        for row in raw_neighbors:
            crossing = row.get("river_crossing") if type(row.get("river_crossing")) is bool else None
            entry = {
                "x": row.get("x"), "y": row.get("y"),
                "visibility": row.get("visibility") if isinstance(row.get("visibility"), str) else "unknown",
                "river_crossing": crossing,
                "river_status": row.get("river_status") if isinstance(row.get("river_status"), str) else "unavailable",
            }
            neighbors.append(entry)
            if type(entry["x"]) is int and type(entry["y"]) is int:
                neighbor_by_xy[(entry["x"], entry["y"])] = entry

    # Own units: player:GetUnits() is always local-player readable.  An API
    # failure yields None, never an empty list masquerading as zero.
    own_status = raw.get("own_units_status") if isinstance(raw.get("own_units_status"), str) else "unknown"
    own_views = None
    own_noncombat_excluded = None
    if own_status == "ok":
        raw_own = _indexed(raw.get("own_units"), raw.get("own_count"), "own_units")
        own_all = []
        for source in raw_own:
            view = _unit_view(source)
            if view.get("combat_capable") is False:
                continue
            if view["distance"] == 1:
                entry = neighbor_by_xy.get((view["x"], view["y"]))
                if entry is None:
                    view["river_crossing_to_target"] = None
                    view["river_crossing_status"] = "neighbor_not_recorded"
                else:
                    view["river_crossing_to_target"] = entry["river_crossing"]
                    view["river_crossing_status"] = entry["river_status"]
            else:
                view["river_crossing_to_target"] = None
                view["river_crossing_status"] = "path_not_evaluated_nonadjacent"
            view["engine_checked"] = source.get("engine_checked") is True
            view["can_attack_city_now"] = (
                source.get("can_attack_city_now")
                if type(source.get("can_attack_city_now")) is bool else None
            )
            view["limit_codes"] = _codes(source.get("limit_codes"))
            own_all.append(view)
        own_views = sorted(
            own_all,
            key=lambda item: (
                item.get("unit_id") is None,
                item.get("unit_id") if isinstance(item.get("unit_id"), int) else 0,
            ),
        )
        own_noncombat_excluded = len(raw_own) - len(own_views)

    # Visible hostile units only; status ok/partial both have an observed list,
    # but only a complete all-visible scan can establish a zero total.
    hostile_status = raw.get("hostile_units_status") if isinstance(raw.get("hostile_units_status"), str) else "unknown"
    hostile_views = None
    hostile_noncombat_excluded = None
    if hostile_status in ("ok", "partial"):
        raw_hostile = _indexed(raw.get("hostile_units"), raw.get("hostile_count"), "hostile_units")
        hostile_all = [_unit_view(item) for item in raw_hostile]
        hostile_views = [item for item in hostile_all if item.get("combat_capable") is not False]
        hostile_noncombat_excluded = len(hostile_all) - len(hostile_views)
        hostile_views.sort(key=lambda item: (item.get("unit_id") is None,
                                             item.get("unit_id") if isinstance(item.get("unit_id"), int) else 0))
    scan = raw.get("scan") if isinstance(raw.get("scan"), dict) else {}
    fog_tiles = scan.get("fog_tiles") if _integer(scan.get("fog_tiles")) else None
    vis_unknown_tiles = scan.get("visibility_unknown_tiles") if _integer(scan.get("visibility_unknown_tiles")) else None
    relation_unknown = raw.get("hostile_relation_unknown") is True
    visibility_incomplete = raw.get("hostile_visibility_incomplete") is True
    total_known = (
        hostile_status == "ok"
        and hostile_views is not None
        and not relation_unknown
        and not visibility_incomplete
        and fog_tiles == 0
        and vis_unknown_tiles == 0
        and scan.get("visible_tiles") is not None
    )
    hostile_visible_count = len(hostile_views) if hostile_views is not None else None
    hostile_total = len(hostile_views) if total_known and hostile_views is not None else None
    if hostile_status == "visibility_unavailable":
        hostile_visible_count = None

    # Melee attack/capture assessment.
    attack_mode = raw.get("melee_attack_mode") if isinstance(raw.get("melee_attack_mode"), str) else "unknown"
    if city is not None:
        health_hp = city["health"]["hp"]
        walls_hp = city["walls"]["hp"]
        defenses_broken = (
            health_hp <= 0 and walls_hp <= 0
            if _number(health_hp) and _number(walls_hp) else None
        )
    else:
        defenses_broken = None
    melee_own = [item for item in (own_views or []) if item.get("melee_capable") is True]
    can_attack_ids = None
    capture_ready_ids = None
    capture_ready_count = None
    can_capture_now = None
    capture_status = attack_mode
    if attack_mode == "evaluated":
        if own_views is None:
            capture_status = "units_unavailable"
        else:
            attack_ids = [
                item["unit_id"] for item in own_views
                if item.get("can_attack_city_now") is True
            ]
            can_attack_ids = attack_ids
            capture_ready_ids = sorted(
                item["unit_id"] for item in melee_own
                if defenses_broken is True and item.get("can_attack_city_now") is True
            )
            capture_ready_count = len(capture_ready_ids)
            # A valid melee attack can finish a city with HP and walls still
            # showing. Without combat damage and survival previews, don't veto it.
            uncertain = any(u.get('distance') == 1 and u.get('can_attack_city_now') is None for u in melee_own)
            if capture_ready_count:
                can_capture_now = True
            elif not attack_ids and not uncertain:
                can_capture_now = False
            capture_status = 'defenses_unknown' if defenses_broken is None else 'evaluated'
    elif city is None:
        capture_status = "no_visible_city" if visibility == "visible" else "target_not_visible"
    melee_capture = {
        "status": capture_status,
        "melee_attack_mode": attack_mode,
        "city_defenses_broken": defenses_broken,
        "melee_capable_units_in_radius_count": len(melee_own) if own_views is not None else None,
        "can_attack_city_now_ids": can_attack_ids,
        "capture_ready_melee_ids": capture_ready_ids,
        "capture_ready_count": capture_ready_count,
        "can_capture_city_now": can_capture_now,
        "note": "ready 是城血和墙都已耗尽时的保守候选，不是占城回执。墙尚存也可能凭有效支援直接打掉剩余内血；伤害或存活未知时看 can_attack_city_now_ids 并核对战斗预览。",
    }

    reinforcements = None
    own_melee_units = None
    if own_views is not None:
        own_melee_units = list(melee_own)
        reinforcements = sorted(
            [
                {
                    "unit_id": item["unit_id"], "unit_type": item.get("unit_type"),
                    "role": item.get("role"), "melee_capable": item.get("melee_capable"),
                    "x": item["x"], "y": item["y"], "distance": item["distance"],
                    "hp": item["hp"], "max_hp": item["max_hp"], "damaged": item["damaged"],
                    "moves_remaining": item["moves_remaining"],
                    "attacks_remaining": item["attacks_remaining"],
                }
                for item in own_views if _number(item.get("distance")) and item["distance"] > 1
            ],
            key=lambda item: (item["distance"], item["unit_id"] if isinstance(item["unit_id"], int) else 0),
        )

    result.update(
        status=status,
        visibility=visibility,
        target_tile=target_tile,
        city=city,
        city_status=city_status,
        own_units_status=own_status,
        own_units=own_views,
        own_units_count=len(own_views) if own_views is not None else None,
        own_noncombat_units_excluded=own_noncombat_excluded,
        own_melee_units=own_melee_units,
        reinforcements=reinforcements,
        hostile_units_status=hostile_status,
        hostile_units=hostile_views,
        hostile_visible_count=hostile_visible_count,
        hostile_total_within_radius=hostile_total,
        hostile_total_known=total_known,
        hostile_visibility_incomplete=visibility_incomplete,
        hostile_noncombat_units_excluded=hostile_noncombat_excluded,
        target_neighbors=neighbors,
        scan={
            "total_tiles": scan.get("total_tiles") if _integer(scan.get("total_tiles")) else None,
            "visible_tiles": scan.get("visible_tiles") if _integer(scan.get("visible_tiles")) else None,
            "fog_tiles": fog_tiles,
            "visibility_unknown_tiles": vis_unknown_tiles,
            "enemy_observation_scope": "only visible hostile combat units with tile IsVisible and IsUnitVisible; invisible/fog skipped",
        },
        melee_capture=melee_capture,
    )

    # Risks/evidence/next steps are built from observed fields only.
    risks: list[dict] = []
    evidence: list[str] = []
    next_steps: list[str] = []
    unknowns: list[str] = []
    evidence.append(
        f"目标({x},{y}) 可见性={visibility}，扫描半径={radius}；当前格状态={status}。"
    )
    if visibility != "visible":
        unknowns.append("目标格及其周边非可见格的城防、地形、过河和敌军数据未读取；不依据旧记忆或全知数据推断。")
        risks.append({"code": "target_not_visible", "level": "unknown",
                      "message": "目标当前非可见，无法给出城防/敌军结论。", "evidence": {"visibility": visibility}})
    else:
        evidence.append(
            f"扫描范围共 {scan.get('total_tiles')} 格：可见 {scan.get('visible_tiles')}，"
            f"雾/未探索 {fog_tiles}，可见性未知 {vis_unknown_tiles}。"
        )
    if scan.get("total_tiles") is not None and fog_tiles:
        unknowns.append(f"扫描半径内有 {fog_tiles} 个雾/未探索格；这些格内的敌方单位与城市信息未知。")
        risks.append({"code": "fog_tiles_in_radius", "level": "unknown",
                      "message": f"周边有 {fog_tiles} 个非可见格；未见敌军不等于无敌军。",
                      "evidence": {"fog_tiles": fog_tiles}})
    if vis_unknown_tiles:
        unknowns.append(f"扫描半径内有 {vis_unknown_tiles} 个格无法确认可见性；这些格内的数据未知。")
        risks.append({"code": "visibility_unknown_tiles", "level": "unknown",
                      "message": "部分格可见性未知，敌情/城防完整性受限。",
                      "evidence": {"visibility_unknown_tiles": vis_unknown_tiles}})
    if own_views is None:
        unknowns.append(f"我方单位枚举状态={own_status}；援军、近战占城能力与受伤情况未知。")
        risks.append({"code": "own_units_unavailable", "level": "unknown",
                      "message": "我方单位列表不可用，不能把空列表当作零个单位。",
                      "evidence": {"own_units_status": own_status}})
    else:
        damaged_own = [item for item in own_views if item.get("damaged") is True]
        evidence.append(
            f"我方扫描半径内可定位战斗单位 {len(own_views)} 个；近战占城类型 {len(melee_own)} 个；"
            f"受伤 {len(damaged_own)} 个；非战斗单位排除 {own_noncombat_excluded} 个。"
        )
        if damaged_own:
            hp_text = "、".join(
                f"{item['unit_id']}({item['hp']}/{item['max_hp']})" for item in damaged_own
            )
            risks.append({"code": "own_units_damaged", "level": "warning",
                          "message": f"我方有受伤战斗单位：{hp_text}；进攻前评估休整/轮换。",
                          "evidence": {"damaged_unit_ids": [item["unit_id"] for item in damaged_own]}})
        if not melee_own:
            risks.append({"code": "no_own_melee_in_radius", "level": "warning",
                          "message": "扫描半径内没有可定位的我方近战占城类型单位；占城需要近战单位或扩大半径/调派。",
                          "evidence": {"radius": radius, "own_units_count": len(own_views)}})
        else:
            evidence.append("我方近战候选：" + "、".join(
                f"{item['unit_id']}@{item['x']},{item['y']} 距{ item['distance']} 格 血{item['hp']}/{item['max_hp']}"
                for item in melee_own
            ) + "。")

    if visibility == "visible" and status == "visible_city" and city is not None:
        evidence.append(
            f"目标城市 {city.get('name')}(id={city.get('city_id')}) 归属={city.get('owner')}，"
            f"敌对={city.get('hostile')}；城心HP={city['health']['hp']}/{city['health']['max_hp']}，"
            f"外墙HP={city['walls']['hp']}/{city['walls']['max_hp']}，"
            f"城墙建筑={city['walls']['buildings']}，等级={city['walls']['tier']}。"
        )
        if not city["center_district_found"]:
            unknowns.append("未取得市中心区域（DISTRICT_CITY_CENTER）；城防/城墙耐久未知，不能推断城防已破。")
            risks.append({"code": "city_center_unknown", "level": "unknown",
                          "message": "缺乏市中心区域读数，近战占城耐久条件未知。",
                          "evidence": {"center_district_found": False}})
        if not city["walls"]["buildings_checked"]:
            unknowns.append("城墙建筑列表读取失败；城墙等级未知（外墙耐久可能仍独立可读）。")
        if city.get("hostile") is False:
            risks.append({"code": "target_not_hostile", "level": "warning",
                          "message": "目标城市不与我方交战/非敌对；本工具不建议攻击或宣战。",
                          "evidence": {"owner": city.get("owner"), "hostile": False}})
            next_steps.append("目标非敌对：只做防御性观察/驻守评估，本工具不给出攻击步骤、不代宣战。")
        elif city.get("hostile") is None:
            unknowns.append("无法判定目标城市外交关系；未评估近战攻击候选，不推断敌对。")
            risks.append({"code": "hostility_unknown", "level": "unknown",
                          "message": "目标城市外交关系未知，未评估攻击。",
                          "evidence": {"owner": city.get("owner"), "hostile": None}})
        else:
            if city["walls"]["present"] is True and (city["walls"]["hp"] is None or city["walls"]["hp"] > 0):
                risks.append({"code": "city_walls_remain", "level": "warning",
                              "message": "目标有外墙。核对城墙等级、支援适用性与实际内血伤害，不能单凭墙未归零排除占城。",
                              "evidence": {"walls_hp": city["walls"]["hp"], "wall_max": city["walls"]["max_hp"],
                                           "wall_building": city["walls"]["building"]}})
            elif city["walls"]["present"] is None:
                unknowns.append("城墙是否存在/外墙耐久未知；不能确认城防已破。")
            if defenses_broken is True:
                risks.append({"code": "city_defenses_broken", "level": "info",
                              "message": "城心与外墙耐久读数为0；满足近战占领的耐久条件，但仍需可行动的近战单位由引擎确认攻击。",
                              "evidence": {"health_hp": city["health"]["hp"], "walls_hp": city["walls"]["hp"]}})

            for unit in own_views or []:
                if unit["distance"] == 1 and unit.get("river_crossing_to_target") is True:
                    risks.append({"code": "river_crossing_melee", "level": "warning",
                                  "message": f"我方 {unit['unit_id']} 位于目标相邻格但隔河；近战跨河攻击有惩罚，考虑换到非跨河相邻格或先用远程/攻城支援。",
                                  "evidence": {"unit_id": unit["unit_id"], "x": unit["x"], "y": unit["y"]}})
                elif unit["distance"] == 1 and unit.get("river_crossing_status") not in ("observed",):
                    unknowns.append(f"我方 {unit['unit_id']} 相邻格过河关系未知（{unit.get('river_crossing_status')}）；不能判断跨河风险。")
            if melee_capture["status"] == "evaluated":
                evidence.append(
                    f"近战占城评估：城防/外墙耐久已破={defenses_broken}；"
                    f"本回合可攻击城心 IDs={melee_capture['can_attack_city_now_ids']}；"
                    f"双耐久归零时的近战候选 IDs={melee_capture['capture_ready_melee_ids']}（半径内）。"
                )
                if can_capture_now is True:
                    next_steps.append("城墙/城防已破且有本回合可攻击的相邻近战单位：玩家可自行评估执行最后一击，执行前复核单位血量和攻击次数；本工具未执行。")
                elif can_attack_ids:
                    next_steps.append('有近战攻击候选；用 get_siege_panel 和战斗预览确认末击能否打掉剩余内血且攻击者存活，不要只等墙清零。')
                elif melee_own:
                    next_steps.append("当前没有可立即占城的近战候选：按 own_units[].limit_codes 核查移动力/攻击次数/控制区/站位与城防耐久，改善后复查。")
                else:
                    next_steps.append(f"半径 {radius} 内无近战占城类型；可扩大半径（上限{FRONT_MAX_RADIUS}）或从后方调派近战单位后再查，先确认路径与过河。")
            elif melee_capture["status"] == "not_player_turn":
                next_steps.append("当前不是我方 PLAYER_TURN，未评估本回合攻击候选；待我方回合再查，本工具不会结束回合或代打。")
            elif melee_capture["status"] == "defenses_unknown":
                unknowns.append("城心或外墙耐久读数不完整，无法判定是否满足占城耐久条件。")
                next_steps.append("先在游戏内确认城市血量/外墙状态与市中心，再次调用 advisor_front；当前不推断可占城。")
            elif melee_capture["status"] == "units_unavailable":
                unknowns.append("我方单位枚举不可用，无法评估近战占城候选。")
                next_steps.append("确认本地单位列表可读后重新查询；当前不推断近战候选为零。")
            elif melee_capture["status"] == "engine_unknown":
                unknowns.append("引擎对相邻近战单位的攻击校验不可用；攻击候选未知。")
                next_steps.append("待引擎状态稳定后再次查询，并在游戏内查看实际可用操作。")
            if defenses_broken is not True and not any(step.startswith("先") for step in next_steps):
                next_steps.append("若近战尚不能一击拿下，可评估先用远程、攻城单位或支援削减城墙/城防，近战单位保留作最后占城候选（建议未执行）。")
    elif visibility == "visible" and status == "visible_no_city":
        evidence.append("目标格当前可见且没有城市（Cities.GetCityInPlot 返回空）；这是可见无城市，不是未知。")
        risks.append({"code": "no_city_on_target", "level": "info",
                      "message": "目标格当前没有可见城市；若意在占城请确认坐标，本工具不据此推断其他格。",
                      "evidence": {"city_status": city_status}})
        next_steps.append("确认目标坐标是否为主城/目标城；当前目标可见无城市，可把附近可见兵力读数用于侦察/野战评估，不作为占城步骤。")
    elif visibility == "visible" and status == "city_lookup_unavailable":
        unknowns.append("目标可见但 Cities.GetCityInPlot 不可用：无法确认目标是否有城市或城防。")
        next_steps.append("确认城市查询接口正常后重新调用；当前不推断目标有/无城市。")

    if hostile_views is None:
        unknowns.append(f"可见敌对战斗单位枚举状态={hostile_status}；可见与范围内总数均未知，不是零。")
        risks.append({"code": "hostile_units_unavailable", "level": "unknown",
                      "message": "敌情枚举不可用，不能把未知当作零敌。",
                      "evidence": {"hostile_units_status": hostile_status}})
    else:
        evidence.append(
            f"可见敌对战斗单位观察值 {len(hostile_views)} 个；枚举状态={hostile_status}；"
            f"已确认范围内总数={hostile_total if total_known else '未知'}；"
            f"雾/未探索格={fog_tiles}，可见性未知格={vis_unknown_tiles}；"
            f"存在当前不可见单位信号={visibility_incomplete}；不可见/雾中单位未读取身份、未推断。"
        )
        if hostile_views:
            near_text = "、".join(
                f"{item['unit_id']} {item.get('unit_type')}@{item['x']},{item['y']} 距{item['distance']} 血{item['hp']}/{item['max_hp']}"
                for item in hostile_views
            )
            evidence.append("观察到的可见敌军：" + near_text + "。")
            risks.append({"code": "visible_hostile_units_nearby", "level": "warning",
                          "message": f"半径内可见敌对战斗单位 {len(hostile_views)} 个；仅代表当前可见读数，不推断其下一步行动。",
                          "evidence": {"unit_ids": [item["unit_id"] for item in hostile_views]}})
        elif total_known:
            evidence.append("所有扫描格可见、关系读取和单位枚举成功：范围内敌对战斗单位总数为 0（已确认零）。")
        if visibility_incomplete:
            unknowns.append("可见格上存在 IsUnitVisible=false 的不可见单位（未读取归属/数量）；其性质与范围内敌对总数未知，不能确认范围内敌对战斗单位为零。")
        if hostile_status == "partial" or relation_unknown:
            unknowns.append("部分敌方玩家/单位枚举或外交关系读取失败；可见敌对总数未知，不能当作零敌。")
        if fog_tiles or vis_unknown_tiles:
            unknowns.append("周边存在雾/未探索或可见性未知格；这些格内敌情未知，即使可见观察值为 0 也不能当作零敌。")
        if hostile_status == "partial" or relation_unknown or visibility_incomplete:
            risks.append({"code": "hostile_enumeration_incomplete", "level": "unknown",
                          "message": "敌情观察不完整（枚举失败/关系未知/存在不可见单位）；观察到的可见敌数不是完整总数。",
                          "evidence": {"relation_unknown": relation_unknown,
                                       "visibility_incomplete": visibility_incomplete,
                                       "hostile_units_status": hostile_status}})

    if visibility != "visible":
        next_steps.insert(0, "先取得目标当前视野/侦察后再调用 advisor_front；当前只报告已可见区域，不推断目标城防、过河或未见敌人。")
    elif city is not None and city.get("hostile") is True and any(
        step.startswith("目标尚未") for step in next_steps
    ):
        # Keep a concise actionable sequence; suggestions are not execution.
        next_steps.append("以上建议仅为下一步核查/操作考虑，需玩家自行在游戏中确认并执行；本工具不移动、不攻击、不结束回合、不宣战。")
    if own_views and any(item.get("damaged") is True for item in own_views):
        next_steps.append("受伤我方单位可考虑休整或轮换后再行动；复查血量/行动力。")
    if fog_tiles or vis_unknown_tiles or visibility_incomplete:
        next_steps.append("侦察非可见格或用游戏内手段确认隐形单位后再次查询，确认是否出现新的可见敌军或防守单位；不可把未见当作无敌军。")
    if not next_steps:
        next_steps.append("根据以上可见证据确认目标与风险后自行决定下一步并复查；本工具只读、不执行建议。")
    next_steps.append("提醒：建议不等于执行；未移动单位、未发起攻击、未结束回合、未代宣战。")

    result.update(
        risks=risks,
        evidence=evidence,
        next_steps=next_steps,
        unknowns=unknowns,
        limitations=[
            "只读取本地玩家 InGame 视角；目标/周边非可见格不读取动态数据，不根据旧记忆或全知接口补值。",
            "敌方单位只统计当前可见格上且 PlayersVisibility:IsUnitVisible 为真的敌对战斗单位；雾格/隐形单位可能是未知，不推断存在。",
            "我方单位可在玩家单位列表读取；战斗单位按 GameInfo.Units 的 Combat/RangedCombat/Bombard 分类；受伤按 maxDamage-damage 计算。",
            "近战占城评估仅在目标为当前可见、与我方交战（或蛮族）城市且处于 PLAYER_TURN 时向引擎查询相邻近战候选；CanStartOperation 只是只读可用性，不发送操作。",
            "城墙/城防耐久为空或不可读取时保留未知；耐久为0也不等于已经执行占城。",
            "过河关系只对目标六邻格的实际 IsRiverCrossingToPlot 读数；非相邻路径未评估，路径中其他过河点未知。",
            "本工具不移动、不攻击、不结束回合、不宣战，也不返回执行回执。",
        ],
        actions={
            "executed": False,
            "orders_issued": False,
            "war_declared": False,
            "advisory_only": True,
            "recommendations_do_not_execute": True,
        },
    )
    return result


def dispatch(name, args, api) -> dict:
    """Validate arguments and run one read-only advisor through _capture/_probe."""
    _validate(name, args)
    if name == "advisor_expansion":
        unit_id = args["unit_id"]

        def collect(session):
            query = _EXPANSION_QUERY.replace("__UNIT_ID__", str(unit_id))
            data = _probe(api, session, query)
            data["player"] = session.get("player")
            shaped = _shape_expansion(data, unit_id)
            shaped["boot"] = session.get("boot")
            return shaped

        return _capture(api, collect)

    x, y = args["x"], args["y"]
    radius = args.get("radius", FRONT_DEFAULT_RADIUS)

    def collect(session):
        query = (
            _FRONT_QUERY.replace("__X__", str(x))
            .replace("__Y__", str(y))
            .replace("__RADIUS__", str(radius))
            .replace("__PLAYER_TURN__", "true" if session.get("phase") == "PLAYER_TURN" else "false")
        )
        data = _probe(api, session, query)
        data["player"] = session.get("player")
        shaped = _shape_front(data, x, y, radius)
        shaped["boot"] = session.get("boot")
        return shaped

    return _capture(api, collect)
