"""Heroes & Legends: 11 official hero unit commands + origin-city recall.

Only data-driven, official-route requests are emitted; nothing mutates state
directly.  References (official game files):

- DLC/Babylon/Data/Babylon_Heroes_MODE.xml: <UnitCommands> (the 11 hero
  commands), <HeroClassUnitCommands> (which hero class owns which command),
  <HeroClasses> (HeroClassType -> UnitType).
- Base/Assets/UI/WorldInput.lua:3142-3365: the four InterfaceMode commands
  (KILL_WEAKER_UNIT, TRANSFORM_UNIT, RESTORE_UNIT_MOVES, NAVAL_GOLD_RAID)
  build {PARAM_X, PARAM_Y} and call CanStartCommand/RequestCommand with it.
- Base/Assets/UI/Panels/UnitPanel.lua:466-535,2493-2514: commands without an
  InterfaceMode are checked with CanStartCommand(unit, hash, false, true)
  and sent with RequestCommand(unit, hash) (no parameters).
- DLC/Babylon/UI/Additions/GreatPeopleHeroPanel.lua:206-275: recall is a
  PURCHASE city command at the hero's origin city paid with faith, with
  PARAM_UNIT_TYPE, PARAM_YIELD_TYPE and PARAM_MILITARY_FORMATION_TYPE.

Hero recruitment itself stays on the existing city-project route
(PROJECT_CREATE_HERO_*), so it is deliberately not repeated here.

Contract for the host template: ``LUA`` is spliced inside
``local function run()`` and may use ``a`` (validated arguments, including
``a.action``), ``me``, ``player``, ``execute``, ``reading``, ``safe(f)``,
``put(key, scalar)``, ``check(cond, 'ERR_CODE')``, ``unit(id)`` and
``city(id)``.  Prior state is put first; ``reading`` returns before any
preflight; a single standard UI request runs only under ``if execute then``.
"""

# 'int'  = non-negative 32-bit integer
# 'type' = uppercase Type string (e.g. HEROCLASS_ANANSI)
# 'text' = string of at most 48 characters
SPECS = {
    # InterfaceMode commands: target plot through PARAM_X / PARAM_Y.
    "kill_weaker_unit": {"unit_id": "int", "target_x": "int", "target_y": "int"},
    "transform_unit": {"unit_id": "int", "target_x": "int", "target_y": "int"},
    "restore_unit_moves": {"unit_id": "int", "target_x": "int", "target_y": "int"},
    "naval_gold_raid": {"unit_id": "int", "target_x": "int", "target_y": "int"},
    # Direct commands: no parameters; the engine acts on the unit's own plot.
    "grant_envoy": {"unit_id": "int"},
    "force_levy_military": {"unit_id": "int"},
    "complete_district": {"unit_id": "int"},
    "destroy_development": {"unit_id": "int"},
    "resource_inspire": {"unit_id": "int"},
    "area_damage_heal": {"unit_id": "int"},
    "create_random_resource": {"unit_id": "int"},
    # Recall a deceased hero claimed by the local player, at its origin city.
    "recall_hero": {"hero_class": "type"},
}


LUA = r'''
-- [[ play_heroes ]] Heroes & Legends: 11 official unit commands + recall.
local heroCommands = {
    kill_weaker_unit = "UNITCOMMAND_KILL_WEAKER_UNIT",
    transform_unit = "UNITCOMMAND_TRANSFORM_UNIT",
    restore_unit_moves = "UNITCOMMAND_RESTORE_UNIT_MOVES",
    naval_gold_raid = "UNITCOMMAND_NAVAL_GOLD_RAID",
    grant_envoy = "UNITCOMMAND_GRANT_ENVOY",
    force_levy_military = "UNITCOMMAND_FORCE_LEVY_MILITARY",
    complete_district = "UNITCOMMAND_COMPLETE_DISTRICT",
    destroy_development = "UNITCOMMAND_DESTROY_DEVELOPMENT",
    resource_inspire = "UNITCOMMAND_RESOURCE_INSPIRE",
    area_damage_heal = "UNITCOMMAND_AREA_DAMAGE_HEAL",
    create_random_resource = "UNITCOMMAND_CREATE_RANDOM_RESOURCE",
}
local heroTargeted = {
    kill_weaker_unit = true,
    transform_unit = true,
    restore_unit_moves = true,
    naval_gold_raid = true,
}
local function heroEmit(k, v)
    if v ~= nil then put(k, v) end
end

if a.action == "recall_hero" then
    -- Official flow (GreatPeopleHeroPanel.lua UpdateRecallButton / RecallHero).
    local mgr = safe(function() return Game.GetHeroesManager() end)
    local row = nil
    if mgr ~= nil then row = safe(function() return GameInfo.HeroClasses[a.hero_class] end) end
    local index = nil
    local unitRow = nil
    if row ~= nil and row.HeroClassType == a.hero_class then
        index = row.Index
        unitRow = safe(function() return GameInfo.Units[row.UnitType] end)
    end
    local claimed = nil
    if mgr ~= nil and index ~= nil then
        claimed = safe(function() return mgr:GetHeroClaimPlayer(index) end)
    end
    local originId = nil
    if mgr ~= nil and index ~= nil and claimed == me then
        originId = safe(function()
            local o = mgr:GetHeroOriginCityID(index)
            if type(o) == "table" then return o.id end
        end)
    end
    local originCity = nil
    if originId ~= nil then originCity = safe(function() return city(originId) end) end
    -- Strict local view: only ever iterate the local player's own units.
    local alive = nil
    if claimed == me and unitRow ~= nil then
        alive = safe(function()
            for _, v in player:GetUnits():Members() do
                if v:GetType() == unitRow.Index then return true end
            end
            return false
        end)
    end
    local faithIndex = safe(function() return GameInfo.Yields["YIELD_FAITH"].Index end)
    local formation = safe(function() return MilitaryFormationTypes.STANDARD_MILITARY_FORMATION end)
    local unitHash = nil
    if unitRow ~= nil then unitHash = unitRow.Hash end
    local cost = nil
    if originCity ~= nil and faithIndex ~= nil and formation ~= nil and unitHash ~= nil then
        cost = safe(function() return originCity:GetGold():GetPurchaseCost(faithIndex, unitHash, formation) end)
    end
    local balance = safe(function() return player:GetReligion():GetFaithBalance() end)

    -- Prior state first (read-only observations only).
    heroEmit("action", "recall_hero")
    heroEmit("heroes_manager", mgr ~= nil)
    heroEmit("hero_class", a.hero_class)
    if row ~= nil and row.HeroClassType == a.hero_class then
        heroEmit("hero_class_index", index)
        heroEmit("hero_unit_type", row.UnitType)
    end
    if claimed ~= nil then heroEmit("claimed_by_me", claimed == me) end
    if claimed == me then heroEmit("claimed_by", claimed) end
    heroEmit("origin_city_id", originId)
    heroEmit("origin_city_owned", originCity ~= nil)
    if originCity ~= nil then
        heroEmit("origin_city_x", originCity:GetX())
        heroEmit("origin_city_y", originCity:GetY())
    end
    heroEmit("alive", alive)
    heroEmit("faith_cost", cost)
    heroEmit("faith_balance", balance)

    if reading then return end

    -- Preflight.
    check(mgr ~= nil, "HEROES_MODE_UNAVAILABLE")
    check(row ~= nil and row.HeroClassType == a.hero_class, "UNKNOWN_HERO_CLASS")
    check(claimed == me, "HERO_NOT_CLAIMED_BY_ME")
    check(alive ~= nil, "HERO_ALIVE_UNKNOWN")
    check(alive == false, "HERO_ALREADY_ALIVE")
    check(originId ~= nil, "ORIGIN_CITY_UNKNOWN")
    check(originCity ~= nil, "ORIGIN_CITY_NOT_OWNED")
    check(faithIndex ~= nil and unitHash ~= nil, "RECALL_DEFINITION_UNAVAILABLE")
    local params = safe(function()
        local t = {}
        t[CityCommandTypes.PARAM_UNIT_TYPE] = unitHash
        t[CityCommandTypes.PARAM_YIELD_TYPE] = faithIndex
        return t
    end)
    check(params ~= nil, "RECALL_DEFINITION_UNAVAILABLE")
    -- The city engine's real purchase check (official UpdateRecallButton).
    local probe = safe(function()
        local ok, res = CityManager.CanStartCommand(originCity, CityCommandTypes.PURCHASE, false, params, true)
        return { ok = ok, result = res }
    end)
    if probe == nil then
        put("recall_status", "recall_check_unavailable")
    elseif probe.ok == true then
        put("recall_status", "eligible")
        put("can_recall", true)
    else
        put("recall_status", "blocked")
        put("can_recall", false)
        local reasons = safe(function()
            if probe.result == nil then return nil end
            return probe.result[CityCommandResults.FAILURE_REASONS]
        end)
        if type(reasons) == "table" then
            local n = 0
            for _, v in ipairs(reasons) do
                local text = safe(function() return Locale.Lookup(v) end)
                if type(text) == "string" and text ~= "" then
                    n = n + 1
                    put("recall_failure_" .. n, (text:gsub("[|\r\n]", " ")))
                end
            end
        end
    end
    check(probe ~= nil and probe.ok == true, "CANNOT_RECALL")
    check(formation ~= nil, "CANNOT_RECALL")
    if execute then
        params[CityCommandTypes.PARAM_MILITARY_FORMATION_TYPE] = formation
        CityManager.RequestCommand(originCity, CityCommandTypes.PURCHASE, params)
    end
    return
end

-- [[ 11 hero unit commands ]] ------------------------------------------------
local cmdType = nil
if a.action ~= nil then cmdType = heroCommands[a.action] end
local u = nil
if a.unit_id ~= nil then u = unit(a.unit_id) end
local info = nil
local cls = nil
if u ~= nil then
    info = safe(function() return GameInfo.Units[u:GetType()] end)
    cls = safe(function() return u:GetHeroClassType() end)
end
local targetParams = nil
if heroTargeted[a.action] then
    targetParams = safe(function()
        local t = {}
        t[UnitCommandTypes.PARAM_X] = a.target_x
        t[UnitCommandTypes.PARAM_Y] = a.target_y
        return t
    end)
end

-- Prior state first.
heroEmit("action", a.action)
heroEmit("command", cmdType)
heroEmit("unit_found", u ~= nil)
if u ~= nil then
    heroEmit("unit_id", u:GetID())
    if info ~= nil then heroEmit("unit_type", info.UnitType) end
    heroEmit("hero_class_index", cls)
    heroEmit("x", u:GetX())
    heroEmit("y", u:GetY())
    heroEmit("moves", safe(function() return u:GetMovesRemaining() end))
    heroEmit("charges", safe(function() return u:GetActionCharges() end))
    heroEmit("lifespan_remaining", safe(function() return u:GetProperty(UnitPropertyKeys.LifespanRemaining) end))
    if info ~= nil then
        heroEmit("base_lifespan", safe(function() return UnitManager.GetUnitTypeBaseLifespan(info.Index) end))
    end
end
if heroTargeted[a.action] then
    heroEmit("target_x", a.target_x)
    heroEmit("target_y", a.target_y)
    heroEmit("target_params", targetParams ~= nil)
    heroEmit("target_visible", safe(function() return PlayersVisibility[me]:IsVisible(a.target_x, a.target_y) == true end))
    heroEmit("target_plot_found", safe(function()
        local p = Map.GetPlot(a.target_x, a.target_y)
        return p ~= nil and p:GetX() == a.target_x and p:GetY() == a.target_y
    end))
end

if reading then return end

check(cmdType ~= nil, "UNKNOWN_HERO_ACTION")
check(u ~= nil, "UNIT_NOT_FOUND_OR_NOT_LOCAL")
check(info ~= nil, "UNKNOWN_UNIT_TYPE")
check(type(cls) == "number" and cls >= 0, "NOT_HERO")
local heroRow = safe(function() return GameInfo.HeroClasses[cls] end)
check(heroRow ~= nil and heroRow.UnitType == info.UnitType, "HERO_CLASS_MISMATCH")
local cmdRow = safe(function() return GameInfo.UnitCommands[cmdType] end)
check(cmdRow ~= nil and cmdRow.Hash ~= nil, "HERO_COMMAND_UNAVAILABLE")
local listed = safe(function()
    local found = false
    for r in GameInfo.HeroClassUnitCommands() do
        if r.HeroClassType == heroRow.HeroClassType and r.UnitCommandType == cmdType then found = true; break end
    end
    return found
end)
check(listed == true, "HERO_COMMAND_NOT_AVAILABLE")
local blocked = "CANNOT_" .. string.upper(a.action)

if heroTargeted[a.action] then
    -- WorldInput.lua Perform*: {PARAM_X, PARAM_Y} -> CanStartCommand -> RequestCommand.
    check(targetParams ~= nil, "HERO_COMMAND_PARAMS_UNAVAILABLE")
    check(cmdRow.InterfaceMode ~= nil and cmdRow.InterfaceMode ~= "", "HERO_COMMAND_MODE_MISMATCH")
    local width, height = Map.GetGridSize()
    check(a.target_x >= 0 and a.target_y >= 0 and a.target_x < width and a.target_y < height, "TARGET_OUT_OF_BOUNDS")
    local target = Map.GetPlot(a.target_x, a.target_y)
    check(target ~= nil and target:GetX() == a.target_x and target:GetY() == a.target_y, "TARGET_OUT_OF_BOUNDS")
    local vis = PlayersVisibility[me]
    check(vis ~= nil and vis:IsVisible(a.target_x, a.target_y) == true, "TARGET_NOT_VISIBLE")
    check(UnitManager.CanStartCommand(u, cmdRow.Hash, targetParams) == true, blocked)
    if execute then UnitManager.RequestCommand(u, cmdRow.Hash, targetParams) end
else
    -- UnitPanel.lua OnUnitActionClicked: no InterfaceMode -> RequestCommand(unit, hash).
    check(cmdRow.InterfaceMode == nil or cmdRow.InterfaceMode == "", "HERO_COMMAND_MODE_MISMATCH")
    check(UnitManager.CanStartCommand(u, cmdRow.Hash, false, true) == true, blocked)
    if execute then UnitManager.RequestCommand(u, cmdRow.Hash) end
end
'''
