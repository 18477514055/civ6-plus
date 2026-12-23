"""Read-only Heroes & Legends / Great Person panel in the local player's view.

Only the resident InGame bridge is read (``plus_observe._capture/_probe``).
No request, no state change, no developer omniscience: every dynamic value is
wrapped so an unavailable API yields null ("unknown") rather than a guess.

Official references:
- DLC/Babylon/UI/Additions/GreatPeopleHeroPanel.lua: IsHeroDiscovered(player,
  index), GetHeroClaimPlayer(index), GetHeroOriginCityID(index).id,
  GetHeroClassBaseCharges(index), GetUnitHeroClass / unit:GetHeroClassType().
- DLC/Babylon/UI/Additions/HeroesSupport.lua:81-93: base lifespan
  UnitManager.GetUnitTypeBaseLifespan(unitIndex), base charges, abilities table.
- DLC/Babylon/UI/Additions/GreatPeopleHeroPanel.lua:206-250: recall button =
  CityManager.CanStartCommand(city, PURCHASE, false, {PARAM_UNIT_TYPE=unitHash,
  PARAM_YIELD_TYPE=faith}, true) + GetPurchaseCost(..., STANDARD_MILITARY_FORMATION).
- DLC/Babylon/UI/Additions/HeroesPopup.lua:265: unit:GetHeroClassType().
- Base/Assets/UI/Panels/UnitPanel.lua:2256-2282: unit:GetActionCharges(),
  GetProperty(UnitPropertyKeys.LifespanRemaining), gp:GetActionCharges().
- Base/Assets/UI/WorldView/SelectedUnit.lua:111-131: GreatPerson
  IsGreatPerson(), GetIndividual(), GetActivationHighlightPlots().
"""
from __future__ import annotations

from .plus_api import tool
from .plus_observe import _capture, _probe


TOOLS = [
    tool(
        "get_heroes",
        "只读本地玩家 InGame 视角的英雄与传奇 / 伟人面板：已发现英雄的归属（GetHeroClaimPlayer；"
        "未发现英雄不报告任何状态，未遇对手只给 claimed_by_other 布尔值、不暴露其玩家 ID，"
        "也绝不遍历其他玩家的单位来判断存活）、本玩家英雄的起源城、基础与剩余寿命、官方技能（HeroesSupport 被动能力表 + "
        "HeroClassUnitCommands）与基础次数、召回资格（起源城信仰购买 CanStartCommand 实际结果与信仰花费）；"
        "以及本玩家伟人单位的实际激活候选格（GetActivationHighlightPlots，仅保留当前可见格）、行动次数和此刻"
        "能否实际激活（伟大先知走 FOUND_RELIGION 单位操作，其余走 ACTIVATE_GREAT_PERSON 指令）。"
        "模式未启用、接口缺失或读取失败时返回 false / null，不猜测。",
        {},
    ),
]

_QUERY = r'''
-- ===== Heroes & Legends: discovery / claim / origin city / lifespan / kit / recall =====
local heroesAvailable = safe(function() return GameInfo.HeroClasses ~= nil end) == true
put("heroes.available", heroesAvailable)
local heroMgr = safe(function() return Game.GetHeroesManager() end)
put("heroes.manager_available", heroMgr ~= nil)
local myUnits = safe(function()
    local list = {}
    for _, v in player:GetUnits():Members() do list[#list + 1] = v end
    return list
end)
-- Official HeroesSupport.lua:6-46 (passive abilities shown per hero class).
local heroAbilities = {
    HEROCLASS_ANANSI = {"ABILITY_HERO_IGNORE_FOREST_TERRAIN_COST"},
    HEROCLASS_ARTHUR = {},
    HEROCLASS_BEOWULF = {"ABILITY_HERO_IGNORE_HILLS_TERRAIN_COST"},
    HEROCLASS_HERCULES = {"ABILITY_HERO_IGNORE_HILLS_TERRAIN_COST"},
    HEROCLASS_HIMIKO = {"ABILITY_HERO_COMBAT_STRENGTH_AOE", "ABILITY_HERO_ENTER_FOREIGN_LANDS", "ABILITY_HERO_IGNORE_ALL_TERRAIN_COST"},
    HEROCLASS_HIPPOLYTA = {"ABILITY_HIPPOLYTA_HEAL_PER_TURN", "ABILITY_HERO_IGNORE_HILLS_TERRAIN_COST"},
    HEROCLASS_HUNAHPU = {"ABILITY_HUNAHPU_RESURRECT_KILL", "ABILITY_HERO_IGNORE_FOREST_TERRAIN_COST"},
    HEROCLASS_OYA = {"ABILITY_HERO_IGNORE_ALL_TERRAIN_COST"},
    HEROCLASS_MAUI = {"ABILITY_HERO_IGNORE_FOREST_TERRAIN_COST"},
    HEROCLASS_MULAN = {"ABILITY_MULAN_STRENGTH_PER_TURN", "ABILITY_MULAN_FORTIFY"},
    HEROCLASS_SINBAD = {"ABILITY_SINBAD_GOLD_FOR_DISCOVERY", "ABILITY_SINBAD_OCEAN_VALID_TERRAIN"},
    HEROCLASS_WUKONG = {"ABILITY_WUKONG_STEALTH", "ABILITY_WUKONG_LIFESPAN", "ABILITY_HERO_IGNORE_ALL_TERRAIN_COST"},
}
local function findOwnUnit(unitTypeIndex)
    if myUnits == nil or unitTypeIndex == nil then return nil end
    for _, v in ipairs(myUnits) do
        if v:GetType() == unitTypeIndex then return v end
    end
    return nil
end
local function findOwnCity(cityId)
    if cityId == nil then return nil end
    for _, c in player:GetCities():Members() do
        if c:GetID() == cityId then return c end
    end
    return nil
end

if heroesAvailable then
    for row in GameInfo.HeroClasses() do
        local hi = row.Index
        local hk = "heroes.items." .. hi .. "."
        put(hk .. "index", hi)
        put(hk .. "hero_class", row.HeroClassType)
        put(hk .. "unit_type", row.UnitType)
        put(hk .. "creation_project", row.CreationProjectType)
        read(hk .. "name", function() return Locale.Lookup(row.Name) end)
        local unitRow = safe(function() return GameInfo.Units[row.UnitType] end)
        local unitTypeIndex = nil
        if unitRow ~= nil then unitTypeIndex = unitRow.Index end
        put(hk .. "unit_index", unitTypeIndex)
        if unitTypeIndex ~= nil then
            read(hk .. "base_lifespan", function() return UnitManager.GetUnitTypeBaseLifespan(unitTypeIndex) end)
        end
        if heroMgr ~= nil then
            read(hk .. "base_charges", function() return heroMgr:GetHeroClassBaseCharges(hi) end)
        end
        local abilityList = heroAbilities[row.HeroClassType]
        if abilityList ~= nil then
            put(hk .. "abilities_known", true)
            for j, ability in ipairs(abilityList) do put(hk .. "abilities." .. j, ability) end
        end
        local commands = safe(function()
            local list = {}
            for r in GameInfo.HeroClassUnitCommands() do
                if r.HeroClassType == row.HeroClassType and r.UnitCommandType ~= nil then
                    list[#list + 1] = r.UnitCommandType
                end
            end
            return list
        end)
        if commands ~= nil then
            put(hk .. "commands_known", true)
            for j, name in ipairs(commands) do put(hk .. "commands." .. j, name) end
        end

        local discovered = nil
        if heroMgr ~= nil then discovered = safe(function() return heroMgr:IsHeroDiscovered(me, hi) end) end
        put(hk .. "discovered", discovered)
        if discovered == true and heroMgr ~= nil then
            local claimed = safe(function() return heroMgr:GetHeroClaimPlayer(hi) end)
            if claimed ~= nil then put(hk .. "claimed_by_me", claimed == me) end
            if claimed == me then
                put(hk .. "claimed_by", claimed)
                local originId = safe(function()
                    local o = heroMgr:GetHeroOriginCityID(hi)
                    if type(o) == "table" then return o.id end
                end)
                put(hk .. "origin_city_id", originId)
                local originCity = nil
                local originLookupOK = true
                if originId ~= nil then
                    local ok, found = pcall(function() return findOwnCity(originId) end)
                    if ok then originCity = found else originLookupOK = false end
                end
                if originLookupOK then put(hk .. "origin_city_owned", originCity ~= nil) end
                if originCity ~= nil then
                    put(hk .. "origin_city_x", originCity:GetX())
                    put(hk .. "origin_city_y", originCity:GetY())
                end
                local aliveKnown = myUnits ~= nil and unitTypeIndex ~= nil
                local heroUnit = findOwnUnit(unitTypeIndex)
                if aliveKnown then put(hk .. "alive", heroUnit ~= nil) end
                if heroUnit ~= nil then
                    put(hk .. "unit_id", heroUnit:GetID())
                    put(hk .. "x", heroUnit:GetX())
                    put(hk .. "y", heroUnit:GetY())
                    read(hk .. "moves", function() return heroUnit:GetMovesRemaining() end)
                    read(hk .. "charges", function() return heroUnit:GetActionCharges() end)
                    read(hk .. "lifespan_remaining", function() return heroUnit:GetProperty(UnitPropertyKeys.LifespanRemaining) end)
                end

                -- Recall eligibility, exactly the official faith PURCHASE check.
                local faith = safe(function() return GameInfo.Yields["YIELD_FAITH"] end)
                local formation = safe(function() return MilitaryFormationTypes.STANDARD_MILITARY_FORMATION end)
                local unitHash = unitRow and unitRow.Hash or nil
                local faithIndex = faith and faith.Index or nil
                local recallCan = nil
                local recallStatus = nil
                local recallCost = nil
                local recallReasons = {}
                if originCity ~= nil and faithIndex ~= nil and formation ~= nil and unitHash ~= nil then
                    recallCost = safe(function()
                        return originCity:GetGold():GetPurchaseCost(faithIndex, unitHash, formation)
                    end)
                end
                if not aliveKnown then
                    recallStatus = "alive_unknown"
                elseif heroUnit ~= nil then
                    recallStatus = "hero_alive"
                    recallCan = false
                elseif originId == nil then
                    recallStatus = "origin_city_unknown"
                    recallCan = false
                elseif not originLookupOK then
                    recallStatus = "origin_city_lookup_unavailable"
                elseif originCity == nil then
                    recallStatus = "origin_city_not_owned"
                    recallCan = false
                else
                    if faithIndex == nil or formation == nil or unitHash == nil then
                        recallStatus = "recall_definition_unavailable"
                    else
                        local probe = safe(function()
                            local params = {}
                            params[CityCommandTypes.PARAM_UNIT_TYPE] = unitHash
                            params[CityCommandTypes.PARAM_YIELD_TYPE] = faithIndex
                            local ok, result = CityManager.CanStartCommand(originCity, CityCommandTypes.PURCHASE, false, params, true)
                            return { ok = ok, result = result }
                        end)
                        if probe == nil then
                            recallStatus = "recall_check_unavailable"
                        elseif probe.ok == true then
                            recallStatus = "eligible"
                            recallCan = true
                        else
                            recallCan = false
                            local reasons = safe(function()
                                if probe.result == nil then return nil end
                                return probe.result[CityCommandResults.FAILURE_REASONS]
                            end)
                            if type(reasons) == "table" then
                                for _, v in ipairs(reasons) do
                                    local text = safe(function() return Locale.Lookup(v) end)
                                    if type(text) == "string" and text ~= "" then
                                        recallReasons[#recallReasons + 1] = text
                                    end
                                end
                            end
                            recallStatus = #recallReasons > 0 and "blocked" or "blocked_unknown_reason"
                        end
                    end
                end
                put(hk .. "recall_status", recallStatus)
                put(hk .. "can_recall", recallCan)
                put(hk .. "faith_cost", recallCost)
                for j, text in ipairs(recallReasons) do put(hk .. "recall_failure." .. j, text) end
            elseif type(claimed) == "number" and claimed >= 0 then
                -- Strict local view: never read another player's units. The
                -- opponent's player id is only reported when already met.
                put(hk .. "claimed_by_other", true)
                local met = safe(function() return player:GetDiplomacy():HasMet(claimed) end)
                if met == true then put(hk .. "claimed_by", claimed) end
            elseif claimed == -1 then
                put(hk .. "claimed_by", -1)
            end
        end
    end
end

-- ===== Great People: actual activation candidates and action charges =====
put("great_people.available", safe(function() return GameInfo.GreatPersonIndividuals ~= nil end) == true)
if myUnits ~= nil then
    local gpCount = 0
    for _, v in ipairs(myUnits) do
        local gp = safe(function() return v:GetGreatPerson() end)
        local isGP = false
        if gp ~= nil then isGP = safe(function() return gp:IsGreatPerson() end) == true end
        if isGP then
            gpCount = gpCount + 1
            local uk = "great_people.units." .. v:GetID() .. "."
            put(uk .. "unit_id", v:GetID())
            local info = safe(function() return GameInfo.Units[v:GetType()] end)
            local unitTypeName = nil
            if info ~= nil then unitTypeName = info.UnitType end
            put(uk .. "unit_type", unitTypeName)
            if info ~= nil then put(uk .. "great_person_class", safe(function() return info.GreatPersonClass end)) end
            put(uk .. "x", v:GetX())
            put(uk .. "y", v:GetY())
            read(uk .. "moves", function() return v:GetMovesRemaining() end)
            read(uk .. "name", function() return Locale.Lookup(v:GetName()) end)
            local individual = safe(function() return gp:GetIndividual() end)
            put(uk .. "individual_index", individual)
            local ind = nil
            if individual ~= nil then ind = safe(function() return GameInfo.GreatPersonIndividuals[individual] end) end
            if ind ~= nil then
                put(uk .. "individual", safe(function() return ind.GreatPersonIndividualType end))
                read(uk .. "individual_name", function() return Locale.Lookup(ind.Name) end)
                put(uk .. "tile_highlighting", safe(function() return ind.ActionEffectTileHighlighting end))
            end
            read(uk .. "action_charges", function() return gp:GetActionCharges() end)
            read(uk .. "unit_action_charges", function() return v:GetActionCharges() end)

            -- Engine activation candidates; only tiles the local player currently sees.
            local plots = safe(function() return gp:GetActivationHighlightPlots() end)
            put(uk .. "highlight_plots_known", plots ~= nil)
            if plots ~= nil then
                local vis = safe(function() return PlayersVisibility[me] end)
                local n = 0
                for _, idx in ipairs(plots) do
                    local p = safe(function() return Map.GetPlotByIndex(idx) end)
                    if p ~= nil then
                        local px, py = p:GetX(), p:GetY()
                        if vis ~= nil and vis:IsVisible(px, py) == true then
                            n = n + 1
                            put(uk .. "activation_plots." .. n .. ".x", px)
                            put(uk .. "activation_plots." .. n .. ".y", py)
                        end
                    end
                end
                put(uk .. "activation_plot_count", n)
            end

            -- Actual availability right now (UnitPanel's real check, not the UI loose check).
            local mode = nil
            local can = nil
            if unitTypeName == "UNIT_GREAT_PROPHET" then
                mode = "found_religion"
                local op = safe(function() return GameInfo.UnitOperations["UNITOPERATION_FOUND_RELIGION"] end)
                if op ~= nil then
                    can = safe(function()
                        local params = {}
                        params[UnitOperationTypes.PARAM_X] = v:GetX()
                        params[UnitOperationTypes.PARAM_Y] = v:GetY()
                        return UnitManager.CanStartOperation(v, op.Hash, nil, params, true) == true
                    end)
                end
            elseif unitTypeName ~= nil then
                mode = "activate_great_person"
                local cmd = safe(function() return GameInfo.UnitCommands["UNITCOMMAND_ACTIVATE_GREAT_PERSON"] end)
                if cmd ~= nil then
                    can = safe(function() return UnitManager.CanStartCommand(v, cmd.Hash, false, true) == true end)
                end
            end
            put(uk .. "activation_mode", mode)
            put(uk .. "can_activate", can)
        end
    end
    put("great_people.unit_count", gpCount)
end
'''


def _list(value):
    """Indexed Lua group ({'1': x, '2': y}) -> list ordered by numeric key."""
    if not isinstance(value, dict):
        return None
    try:
        return [value[k] for k in sorted(value, key=int)]
    except (TypeError, ValueError):
        return None


def _hero(item):
    if not isinstance(item, dict):
        return None
    return {
        "index": item.get("index"),
        "hero_class": item.get("hero_class"),
        "unit_type": item.get("unit_type"),
        "name": item.get("name"),
        "creation_project": item.get("creation_project"),
        "discovered": item.get("discovered"),
        "claimed_by": item.get("claimed_by"),
        "claimed_by_me": item.get("claimed_by_me"),
        "claimed_by_other": True if item.get("claimed_by_other") is True else (
            False if item.get("claimed_by_me") is True or item.get("claimed_by") == -1 else None),
        "alive": item.get("alive"),
        "base_lifespan": item.get("base_lifespan"),
        "base_charges": item.get("base_charges"),
        "abilities": (_list(item.get("abilities")) or []) if item.get("abilities_known") is True else None,
        "commands": (_list(item.get("commands")) or []) if item.get("commands_known") is True else None,
        "origin_city_id": item.get("origin_city_id"),
        "origin_city_owned": item.get("origin_city_owned"),
        "origin_city": ({"x": item.get("origin_city_x"), "y": item.get("origin_city_y")}
                        if item.get("origin_city_owned") is True and "origin_city_x" in item else None),
        "unit": ({"unit_id": item.get("unit_id"), "x": item.get("x"), "y": item.get("y"),
                  "moves": item.get("moves"), "charges": item.get("charges"),
                  "lifespan_remaining": item.get("lifespan_remaining")}
                 if item.get("unit_id") is not None else None),
        "recall": ({"status": item.get("recall_status"), "eligible": item.get("can_recall"),
                    "faith_cost": item.get("faith_cost"),
                    "failure_reasons": _list(item.get("recall_failure")) or []}
                   if item.get("recall_status") is not None else None),
    }


def _great_person(unit_id, item):
    if not isinstance(item, dict):
        return None
    known = item.get("highlight_plots_known") is True
    plots = (_list(item.get("activation_plots")) or []) if known else None
    count = item.get("activation_plot_count") if known else None
    if known and count is None:
        count = len(plots)
    return {
        "unit_id": item.get("unit_id", unit_id),
        "unit_type": item.get("unit_type"),
        "name": item.get("name"),
        "great_person_class": item.get("great_person_class"),
        "individual": item.get("individual"),
        "individual_name": item.get("individual_name"),
        "x": item.get("x"),
        "y": item.get("y"),
        "moves": item.get("moves"),
        "action_charges": item.get("action_charges"),
        "unit_action_charges": item.get("unit_action_charges"),
        "activation_mode": item.get("activation_mode"),
        "can_activate": item.get("can_activate"),
        "tile_highlighting": item.get("tile_highlighting"),
        "activation_plots_known": known,
        "activation_plots": plots,
        "activation_plot_count": count,
    }


def _shape(raw):
    heroes = raw.get("heroes") if isinstance(raw.get("heroes"), dict) else {}
    gp = raw.get("great_people") if isinstance(raw.get("great_people"), dict) else {}
    available = heroes.get("available") is True
    items = []
    if available and isinstance(heroes.get("items"), dict):
        rows = [item for item in heroes["items"].values() if isinstance(item, dict)]
        rows.sort(key=lambda row: row.get("index") if type(row.get("index")) is int else -1)
        items = [_hero(row) for row in rows]
    units = []
    if gp.get("available") is True and isinstance(gp.get("units"), dict):
        for key, item in gp["units"].items():
            if isinstance(item, dict):
                shaped = _great_person(int(key) if str(key).isdigit() else key, item)
                if shaped is not None:
                    units.append(shaped)
        units.sort(key=lambda row: row["unit_id"] if type(row.get("unit_id")) is int else -1)
    return {
        "source": "InGame",
        "perspective": "player",
        "heroes": {
            "available": available,
            "manager_available": heroes.get("manager_available") if available else None,
            "count": len(items),
            "items": items,
        },
        "great_people": {
            "available": gp.get("available") is True,
            "unit_count": gp.get("unit_count"),
            "units": units,
        },
    }


def dispatch(name, args, api) -> dict:
    schema = next((t["inputSchema"] for t in TOOLS if t["name"] == name), None)
    if schema is None or not isinstance(args, dict) or set(args) != set(schema["properties"]):
        raise ValueError("未知工具或参数不符")

    def collect(session):
        return _shape(_probe(api, session, _QUERY))

    return _capture(api, collect)
