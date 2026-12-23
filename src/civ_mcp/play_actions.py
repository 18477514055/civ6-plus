"""Special official unit commands/operations for the Plus play-order runner.

Only engine-gated, data-named UI requests are emitted.  The host owns validation,
single-use tickets, turn/boot checks and readback; this module only exports:

* ``SPECS``: action -> {parameter: kind}; kind is ``int`` (non-negative 32-bit),
  ``type`` (upper-case Type) or ``text`` (at most 48 characters), all required.
* ``LUA``: raw snippet spliced inside the host's ``local function run()``.

References (shipped game files, read only):
* Base/Assets/Gameplay/Data/UnitOperations.xml and UnitCommands.xml.
* DLC/Expansion1/Data/Expansion1_UnitCommands.xml (Paradrop, Priority Target,
  Spread Dissent, Project Production); DLC/Expansion2/Data/Expansion2_UnitCommands.xml
  and Expansion2_UnitOperations.xml (Building Production, Move Jump, Build
  Improvement Adjacent).
* DLC/GranColombia_Maya/Data/GranColombia_Maya_UnitOperations_MODE.xml
  (Cause Disaster, Soothsayer Sacrifice).
* DLC/Ethiopia/Data/Ethiopia_SecretSocieties_MODE.xml (Cultist Recruit Followers).
* DLC/Portugal/Data/Portugal_Units_MODE.xml (Zombie Outbreak / Release Levy).
* Base/Assets/UI/Panels/UnitPanel.lua:407-537,548-718 (generic command/operation
  checks, interface-mode split); WorldInput.lua:3093-3131 (sacrifice target);
  DLC/Expansion1|2/UI/Replacements/WorldInput_Expansion1.lua:31-48 (Paradrop
  PARAM_X/Y, Priority Target); WorldInput_Expansion2.lua:31-48,97-111 (adjacent
  improvement PARAM_X/Y/PARAM_IMPROVEMENT_TYPE, Move Jump PARAM_X/Y);
  Base/Assets/UI/Choosers/EspionageChooser.lua:210-231 and
  Popups/EspionagePopup.lua:472-477 (spy-city operation check, no-param request).
Heroes & Legends and Barbarian Clans actions are deliberately absent.
"""
SPECS = {
    # Direct operations on the unit's current plot (generic UnitPanel branch).
    "excavate": {"unit_id": "int"},
    "evangelize_belief": {"unit_id": "int"},
    "religious_heal": {"unit_id": "int"},
    "convert_barbarians": {"unit_id": "int"},
    "plant_forest": {"unit_id": "int"},
    "clear_contamination": {"unit_id": "int"},
    "retrain": {"unit_id": "int"},
    "cause_disaster": {"unit_id": "int"},
    # Direct commands (no InterfaceMode) on the unit's current plot.
    "condemn_heretic": {"unit_id": "int"},
    "plunder_trade_route": {"unit_id": "int"},
    "district_production": {"unit_id": "int"},
    "wonder_production": {"unit_id": "int"},
    "harvest_wonder": {"unit_id": "int"},
    "project_production": {"unit_id": "int"},
    "building_production": {"unit_id": "int"},
    "release_levy": {"unit_id": "int"},
    "spread_dissent": {"unit_id": "int"},
    # Target-selection commands/operations: plot chosen from the official targets.
    "paradrop": {"unit_id": "int", "target_x": "int", "target_y": "int"},
    "move_jump": {"unit_id": "int", "target_x": "int", "target_y": "int"},
    "priority_target": {"unit_id": "int", "target_x": "int", "target_y": "int"},
    "soothsayer_sacrifice": {"unit_id": "int", "target_x": "int", "target_y": "int"},
    "build_improvement_adjacent": {
        "unit_id": "int", "improvement": "type", "target_x": "int", "target_y": "int",
    },
    # Zombies mode: Zombie Outbreak spy operation (checked against the spy's city).
    "spy_zombify": {"unit_id": "int"},
}


LUA = r'''
do
    -- Closed whitelist: name -> official row type, kind and official UI path.
    local ACTIONS = {
        excavate = {kind="operation", type="UNITOPERATION_EXCAVATE", mode="self"},
        evangelize_belief = {kind="operation", type="UNITOPERATION_EVANGELIZE_BELIEF", mode="self"},
        religious_heal = {kind="operation", type="UNITOPERATION_RELIGIOUS_HEAL", mode="self"},
        convert_barbarians = {kind="operation", type="UNITOPERATION_CONVERT_BARBARIANS", mode="self"},
        plant_forest = {kind="operation", type="UNITOPERATION_PLANT_FOREST", mode="self"},
        clear_contamination = {kind="operation", type="UNITOPERATION_CLEAR_CONTAMINATION", mode="self"},
        retrain = {kind="operation", type="UNITOPERATION_RETRAIN", mode="self"},
        cause_disaster = {kind="operation", type="UNITOPERATION_CAUSE_DISASTER", mode="self"},
        condemn_heretic = {kind="command", type="UNITCOMMAND_CONDEMN_HERETIC", mode="self"},
        plunder_trade_route = {kind="command", type="UNITCOMMAND_PLUNDER_TRADE_ROUTE", mode="self"},
        district_production = {kind="command", type="UNITCOMMAND_DISTRICT_PRODUCTION", mode="self"},
        wonder_production = {kind="command", type="UNITCOMMAND_WONDER_PRODUCTION", mode="self"},
        harvest_wonder = {kind="command", type="UNITCOMMAND_HARVEST_WONDER", mode="self"},
        project_production = {kind="command", type="UNITCOMMAND_PROJECT_PRODUCTION", mode="self"},
        building_production = {kind="command", type="UNITCOMMAND_BUILDING_PRODUCTION", mode="self"},
        release_levy = {kind="command", type="UNITCOMMAND_RELEASE_LEVY", mode="self"},
        spread_dissent = {kind="command", type="UNITCOMMAND_SPREAD_DISSENT", mode="self"},
        paradrop = {kind="command", type="UNITCOMMAND_PARADROP", mode="target"},
        move_jump = {kind="command", type="UNITCOMMAND_MOVE_JUMP", mode="target"},
        priority_target = {kind="command", type="UNITCOMMAND_PRIORITY_TARGET", mode="target", onlyTargets=true},
        soothsayer_sacrifice = {kind="operation", type="UNITOPERATION_SOOTHSAYER_SACRIFICE", mode="target"},
        build_improvement_adjacent = {kind="operation", type="UNITOPERATION_BUILD_IMPROVEMENT_ADJACENT", mode="improve"},
        spy_zombify = {kind="operation", type="UNITOPERATION_SPY_ZOMBIFY", mode="spy"},
    }
    local action = a.action
    local spec = ACTIONS[action]
    local u = unit(a.unit_id)
    local info = nil
    if u ~= nil then info = safe(function() return GameInfo.Units[u:GetType()] end) end

    -- Prior state only: every put happens before the reading early return.
    put("action", action)
    put("unit_found", u ~= nil)
    if u ~= nil then
        put("unit_id", u:GetID())
        if info ~= nil then put("unit_type", info.UnitType) end
        put("unit_x", safe(function() return u:GetX() end))
        put("unit_y", safe(function() return u:GetY() end))
        put("moves", safe(function() return u:GetMovesRemaining() end))
        put("build_charges", safe(function() return u:GetBuildCharges() end))
        put("spread_charges", safe(function() return u:GetSpreadCharges() end))
        put("religious_heal_charges", safe(function() return u:GetReligiousHealCharges() end))
        put("disaster_charges", safe(function() return u:GetDisasterCharges() end))
        put("action_charges", safe(function() return u:GetActionCharges() end))
        put("spy_operation", safe(function() return u:GetSpyOperation() end))
    end
    local row = nil
    if spec ~= nil then
        put("official_type", spec.type)
        put("kind", spec.kind)
        row = safe(function()
            if spec.kind == "command" then return GameInfo.UnitCommands[spec.type] end
            return GameInfo.UnitOperations[spec.type]
        end)
    end
    put("definition_found", row ~= nil and row.Hash ~= nil)
    if row ~= nil then put("interface_mode", row.InterfaceMode) end

    local targetPlot = nil
    local targetX, targetY = a.target_x, a.target_y
    if spec ~= nil and (spec.mode == "target" or spec.mode == "improve") then
        put("target_x", targetX)
        put("target_y", targetY)
        if type(targetX) == "number" and type(targetY) == "number" then
            targetPlot = safe(function()
                local w, h = Map.GetGridSize()
                if targetX < 0 or targetY < 0 or targetX >= w or targetY >= h then return nil end
                local plot = Map.GetPlot(targetX, targetY)
                if plot ~= nil and plot:GetX() == targetX and plot:GetY() == targetY then return plot end
            end)
        end
        put("target_plot_found", targetPlot ~= nil)
        local visibility = safe(function() return PlayersVisibility[me] end)
        local targetVisible = targetPlot ~= nil and visibility ~= nil and
            safe(function() return visibility:IsVisible(targetX, targetY) == true end) == true
        put("target_visible", targetVisible)
        if targetPlot ~= nil and targetVisible then
            put("target_index", targetPlot:GetIndex())
            put("target_owner", safe(function() return targetPlot:GetOwner() end))
        end
    end
    local imp = nil
    if spec ~= nil and spec.mode == "improve" then
        put("improvement", a.improvement)
        imp = safe(function() return GameInfo.Improvements[a.improvement] end)
        put("improvement_found", imp ~= nil and imp.ImprovementType == a.improvement and imp.Hash ~= nil)
    end
    local unitPlot = nil
    if spec ~= nil and spec.mode == "spy" and u ~= nil then
        unitPlot = safe(function() return Map.GetPlot(u:GetX(), u:GetY()) end)
        put("unit_plot_found", unitPlot ~= nil)
        local visibility = safe(function() return PlayersVisibility[me] end)
        if unitPlot ~= nil and visibility ~= nil and
            safe(function() return visibility:IsVisible(u:GetX(), u:GetY()) == true end) == true then
            put("unit_city_found", safe(function() return Cities.GetPlotPurchaseCity(unitPlot) ~= nil end))
        end
    end
    if reading then return end

    check(spec ~= nil, "UNKNOWN_ACTION")
    check(u ~= nil, "UNIT_NOT_FOUND_OR_NOT_LOCAL")
    check(row ~= nil and row.Hash ~= nil, "ACTION_UNAVAILABLE")
    local blocked = "CANNOT_" .. string.upper(action)

    if spec.mode == "self" then
        check(row.InterfaceMode == nil or row.InterfaceMode == "", "ACTION_UNAVAILABLE")
        if spec.kind == "command" then
            -- UnitPanel.lua:466-536: real command check, then RequestCommand(u, hash).
            check(UnitManager.CanStartCommand(u, row.Hash, false, true) == true, blocked)
            if execute then UnitManager.RequestCommand(u, row.Hash) end
        else
            -- UnitPanel.lua:669-714: operations require moves and no interface mode.
            check(u:GetMovesRemaining() > 0, "NO_MOVES")
            check(UnitManager.CanStartOperation(u, row.Hash, nil, false,
                OperationResultsTypes.NO_TARGETS) == true, blocked)
            if execute then UnitManager.RequestOperation(u, row.Hash) end
        end
    elseif spec.mode == "target" then
        check(row.InterfaceMode ~= nil and row.InterfaceMode ~= "", "ACTION_UNAVAILABLE")
        local plot = targetPlot
        check(plot ~= nil, "INVALID_TARGET")
        local visibility = PlayersVisibility[me]
        check(visibility ~= nil and visibility:IsVisible(targetX, targetY) == true, "TARGET_NOT_VISIBLE")
        local index = plot:GetIndex()
        if spec.kind == "command" then
            -- WorldInput.lua / Expansion1: PARAM_X,Y command preflight.
            local targets = UnitManager.GetCommandTargets(u, row.Hash)
            local offered = false
            local plotsKey = UnitCommandResults.PLOTS
            local modsKey = (UnitCommandResults.MODIFIERS) or
                ((CityCommandResults ~= nil) and CityCommandResults.MODIFIERS) or "MODIFIERS"
            local mark = ((CityCommandResults ~= nil) and CityCommandResults.MODIFIER_IS_TARGET) or
                (UnitCommandResults.MODIFIER_IS_TARGET) or
                ((UnitOperationResults ~= nil) and UnitOperationResults.MODIFIER_IS_TARGET)
            for i, v in ipairs((targets and targets[plotsKey]) or {}) do
                if v == index and (not spec.onlyTargets or
                    (type(targets[modsKey]) == "table" and targets[modsKey][i] == mark)) then
                    offered = true
                    break
                end
            end
            check(offered, "TARGET_NOT_OFFERED")
            local params = {}
            params[UnitCommandTypes.PARAM_X] = targetX
            params[UnitCommandTypes.PARAM_Y] = targetY
            check(UnitManager.CanStartCommand(u, row.Hash, params) == true, blocked)
            if execute then UnitManager.RequestCommand(u, row.Hash, params) end
        else
            -- WorldInput.lua:3093-3109: sacrifice targets come from operation targets.
            check(u:GetMovesRemaining() > 0, "NO_MOVES")
            local targets = UnitManager.GetOperationTargets(u, row.Hash)
            local offered = false
            for _, v in ipairs((targets and targets[UnitOperationResults.PLOTS]) or {}) do
                if v == index then offered = true; break end
            end
            check(offered, "TARGET_NOT_OFFERED")
            local params = {}
            params[UnitOperationTypes.PARAM_X] = targetX
            params[UnitOperationTypes.PARAM_Y] = targetY
            check(UnitManager.CanStartOperation(u, row.Hash, nil, params) == true, blocked)
            if execute then UnitManager.RequestOperation(u, row.Hash, params) end
        end
    elseif spec.mode == "improve" then
        -- WorldInput_Expansion2.lua:31-48: adjacent improvement targets.
        check(u:GetMovesRemaining() > 0, "NO_MOVES")
        check(imp ~= nil and imp.ImprovementType == a.improvement and imp.Hash ~= nil, "UNKNOWN_IMPROVEMENT")
        local plot = targetPlot
        check(plot ~= nil, "INVALID_TARGET")
        local visibility = PlayersVisibility[me]
        check(visibility ~= nil and visibility:IsVisible(targetX, targetY) == true, "TARGET_NOT_VISIBLE")
        local index = plot:GetIndex()
        local targetParams = {}
        targetParams[UnitOperationTypes.PARAM_IMPROVEMENT_TYPE] = imp.Hash
        local targets = UnitManager.GetOperationTargets(u, row.Hash, targetParams)
        local offered = false
        for _, v in ipairs((targets and targets[UnitOperationResults.PLOTS]) or {}) do
            if v == index then offered = true; break end
        end
        check(offered, "TARGET_NOT_OFFERED")
        local params = {}
        params[UnitOperationTypes.PARAM_X] = targetX
        params[UnitOperationTypes.PARAM_Y] = targetY
        params[UnitOperationTypes.PARAM_IMPROVEMENT_TYPE] = imp.Hash
        check(UnitManager.CanStartOperation(u, row.Hash, nil, params) == true, blocked)
        if execute then UnitManager.RequestOperation(u, row.Hash, params) end
    else
        -- EspionageChooser.lua:210-231 / EspionagePopup.lua:472-477.
        local plot = unitPlot
        check(plot ~= nil, "INVALID_UNIT_PLOT")
        local visibility = PlayersVisibility[me]
        check(visibility ~= nil and visibility:IsVisible(u:GetX(), u:GetY()) == true, "UNIT_NOT_VISIBLE")
        local can, result = UnitManager.CanStartOperation(u, row.Hash, plot, false, true)
        check(can == true, blocked)
        if execute then UnitManager.RequestOperation(u, row.Hash) end
    end
end
'''
