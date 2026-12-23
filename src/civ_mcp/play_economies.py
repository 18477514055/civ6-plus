"""DLC economy / clan / corporation write actions for the Plus order runner.

The caller owns the generic transport: validation against SPECS, the resident
``local function run()`` template (with ``a``, ``me``, ``player``, ``execute``,
``reading``, ``safe``, ``put``, ``check``, ``unit``), tickets, same-turn check
and readback.  This module only exports:

* ``SPECS``: action -> {parameter: kind}; kinds are ``int`` (non-negative 32-bit),
  ``type`` (upper-case Type) and ``text`` (at most 48 characters).  Every
  parameter is required; ``boot``/``turn``/``action`` are never listed here.
* ``LUA``: one raw snippet to be spliced inside the caller's ``run()``.

Each action only sends ONE standard UI request via ``UI.RequestPlayerOperation``
(secret-dialog operations) or ``UnitManager.RequestCommand`` (clan raid /
disperse) and never mutates state directly.  Pre-state is put before the
``reading`` early return; checks and the request follow it.

Shipped references (read only):
* DLC/BarbarianClansMode/UI/Additions/TreatWithTribePopup.lua:26-29 (tribe at
  plot), :45-94 (Hire/Incite/Ransom/Bribe enabled checks; Ransom vs Bribe uses
  the true exclusion test), :105-159 (incite targets, exclusion, gold cost),
  :233-270 (conversion points), :274-304 (the four RequestPlayerOperation calls).
* DLC/BarbarianClansMode/UI/Replacements/UnitFlagManager_BarbarianClansMode.lua
  :32-62 (bribe turns remaining, incite source/target).
* DLC/BarbarianClansMode/Text/en_US/BarbarianClansMode_CivilopediaText.xml
  "Raiding and Dispersing Clans": combat units standing in the outpost choose
  Raid or Disperse (no target interface mode).
* DLC/KublaiKhan_Vietnam/UI/Additions/CreateCorporationPopup.lua:27-63,121-131
  and CreateCorporationPopup.xml:14 (NAME_CORPORATION, EditBox MaxLength 40).
* DLC/KublaiKhan_Vietnam/UI/Replacements/CityBannerManager_KublaiKhanVietnam_MODE.lua
  :78-114,195-233 (Improvements_MODE Corporation flag, GetCorporationName).
"""

SPECS = {
    # The four clan negotiations of the Barbarian Clans mode treaty popup.
    "hire_clan": {"x": "int", "y": "int"},
    "incite_clan": {"x": "int", "y": "int", "target_player": "int"},
    "ransom_clan": {"x": "int", "y": "int"},
    "bribe_clan": {"x": "int", "y": "int"},
    # Rename the local player's corporation (same request as the creation popup).
    "name_corporation": {"resource_type": "type", "name": "text"},
    # Optional: raid or disperse the outpost under one of the player's units.
    "raid_clan": {"unit_id": "int"},
    "disperse_clan": {"unit_id": "int"},
}


LUA = r'''
do
    local action = a.action
    local function name_of(v)
        return tostring(v):gsub('[|\r\n]', ' ')
    end
    local function nameLength(s)
        local ok, n = pcall(function() return utf8.len(s) end)
        if ok and type(n) == 'number' then return n end
        return #s
    end
    local function hasControl(s)
        -- Check ASCII control bytes explicitly: Lua's '%c' class is
        -- locale-dependent and can misclassify UTF-8 bytes on some systems.
        for i = 1, #s do
            local b = string.byte(s, i)
            if b < 32 or b == 127 then return true end
        end
        return false
    end

    if action == 'name_corporation' then
        -- ===== Corporation naming (CreateCorporationPopup.lua) =====
        put('economies.action', action)
        local resource = safe(function() return GameInfo.Resources[a.resource_type] end)
        put('resource_found', resource ~= nil)
        local resIndex = nil
        if resource ~= nil then
            put('resource_type', resource.ResourceType)
            put('resource_index', resource.Index)
            resIndex = resource.Index
        end
        local econ = safe(function() return Game.GetEconomicManager() end)
        put('economy_manager_available', econ ~= nil)
        put('requested_name', name_of(a.name))
        put('requested_name_length', safe(function() return nameLength(a.name) end))

        -- An owned corporation is an IMPROVEMENT_CORPORATION (Improvements_MODE
        -- Corporation) on a resource tile of the local player's cities.
        local found, fx, fy, spots = false, nil, nil, 0
        if type(resIndex) == 'number' then
            for _, city in player:GetCities():Members() do
                local plots = safe(function() return Map.GetCityPlots():GetPurchasedPlots(city) end)
                if type(plots) == 'table' then
                    for _, idx in pairs(plots) do
                        local plot = Map.GetPlotByIndex(idx)
                        if plot ~= nil and plot:GetOwner() == me and plot:GetResourceType() == resIndex then
                            local row = safe(function()
                                local i = plot:GetImprovementType()
                                if type(i) ~= 'number' or i < 0 then return nil end
                                return GameInfo.Improvements[i]
                            end)
                            if row ~= nil then
                                local mode = safe(function() return GameInfo.Improvements_MODE[row.Hash] end)
                                local isCorp = (mode ~= nil and mode.Corporation and true)
                                    or row.ImprovementType == 'IMPROVEMENT_CORPORATION'
                                if isCorp == true then
                                    spots = spots + 1
                                    if not found then
                                        found, fx, fy = true, plot:GetX(), plot:GetY()
                                    end
                                end
                            end
                        end
                    end
                end
            end
        end
        put('corporation_plots_found', spots)
        put('corporation.found', found)
        if found then put('corporation.x', fx); put('corporation.y', fy) end
        put('corporation.current_name', safe(function() return econ:GetCorporationName(me, resIndex) end))
        if reading then return end

        check(resource ~= nil and resource.ResourceType == a.resource_type
            and type(resIndex) == 'number', 'UNKNOWN_RESOURCE')
        check(econ ~= nil, 'ECONOMY_MANAGER_UNAVAILABLE')
        check(found, 'NO_CORPORATION_FOR_RESOURCE')
        check(type(a.name) == 'string', 'INVALID_NAME')
        local length = safe(function() return nameLength(a.name) end)
        check(type(length) == 'number' and length >= 1, 'EMPTY_NAME')
        -- CreateCorporationPopup.xml:14 EditBox MaxLength="40" (characters).
        check(length <= 40, 'NAME_TOO_LONG')
        check(not hasControl(a.name), 'INVALID_NAME_CHARACTERS')
        local ops = safe(function() return PlayerOperations end)
        check(type(ops) == 'table' and ops.NAME_CORPORATION ~= nil and ops.PARAM_PLAYER_ONE ~= nil
            and ops.PARAM_RESOURCE_TYPE ~= nil and ops.PARAM_CORPORATION_CUSTOM_NAME ~= nil,
            'OPERATION_UNAVAILABLE')
        check(safe(function() return type(UI.RequestPlayerOperation) end) == 'function',
            'OPERATION_UNAVAILABLE')
        if execute then
            UI.RequestPlayerOperation(me, ops.NAME_CORPORATION, {
                [ops.PARAM_PLAYER_ONE] = me,
                [ops.PARAM_RESOURCE_TYPE] = resIndex,
                [ops.PARAM_CORPORATION_CUSTOM_NAME] = a.name,
            })
        end

    elseif action == 'hire_clan' or action == 'incite_clan'
        or action == 'ransom_clan' or action == 'bribe_clan' then
        -- ===== Clan treaty popup: Hire / Incite / Ransom / Bribe =====
        put('economies.action', action)
        local x, y = a.x, a.y
        put('x', x); put('y', y)
        local w, h = Map.GetGridSize()
        local inside = type(x) == 'number' and type(y) == 'number'
            and x >= 0 and y >= 0 and x < w and y < h
        put('coordinates_inside_map', inside)
        local plot, plotIndex, owner, improvement = nil, nil, nil, nil
        if inside then
            plot = safe(function() return Map.GetPlot(x, y) end)
            if plot ~= nil then
                plotIndex = safe(function() return plot:GetIndex() end)
                owner = safe(function() return plot:GetOwner() end)
                improvement = safe(function()
                    local i = plot:GetImprovementType()
                    return i >= 0 and GameInfo.Improvements[i].ImprovementType or 'NONE'
                end)
            end
        end
        put('plot_found', plot ~= nil)
        put('plot_index', plotIndex); put('plot_owner', owner); put('plot_improvement', improvement)
        local vis = safe(function() return PlayersVisibility[me] end)
        -- Only tiles the local player currently sees: real-time clan offers and
        -- progress are never read from revealed-but-fogged plots (IsVisible).
        local visible = vis ~= nil and inside
            and safe(function() return vis:IsVisible(x, y) == true end) == true
        put('visible', visible)
        local manager = safe(function() return Game.GetBarbarianManager() end)
        put('barbarian_manager_available', manager ~= nil)
        local tribe = nil
        if manager ~= nil and inside then
            tribe = safe(function() return manager:GetTribeIndexAtLocation(x, y) end)
        end
        put('tribe_index', tribe)
        local ops = safe(function() return PlayerOperations end)
        put('player_operations_available', ops ~= nil)
        local canCheck = safe(function()
            return type(UI) == 'table' and type(UI.CanStartPlayerOperation) == 'function'
        end) == true
        put('can_start_operation_available', canCheck)
        if visible and manager ~= nil and type(tribe) == 'number' and tribe >= 0 then
            put('tribe_name_type', safe(function() return manager:GetTribeNameType(tribe) end))
            put('conversion_points', safe(function() return manager:GetTribeConversionPoints(tribe) end))
            put('conversion_required', safe(function()
                return manager:GetTribeConversionPointsRequired(tribe)
            end))
            put('conversion_percent', safe(function() return manager:GetTribeConversionPercent(tribe) end))
            put('bribe_turns_remaining', safe(function()
                return manager:GetTribeBribeTurnsRemaining(tribe, me)
            end))
            put('incite_source_player', safe(function() return manager:GetTribeInciteSourcePlayer(tribe) end))
            put('incite_target_player', safe(function() return manager:GetTribeInciteTargetPlayer(tribe) end))
        end
        put('gold', safe(function() return player:GetTreasury():GetGoldBalance() end))
        put('city_count', safe(function() return player:GetCities():GetCount() end))

        local params = nil
        if visible and plotIndex ~= nil and ops ~= nil and canCheck then
            params = {[ops.PARAM_PLOT_ONE] = plotIndex}
            local function canOffer(key, op)
                if op == nil then put('can_start.' .. key, nil); return end
                put('can_start.' .. key, safe(function()
                    return UI.CanStartPlayerOperation(me, op, params, false) == true
                end))
            end
            canOffer('hire', ops.HIRE_CLAN); canOffer('incite', ops.INCITE_CLAN)
            canOffer('ransom', ops.RANSOM_CLAN); canOffer('bribe', ops.BRIBE_CLAN)
            -- TreatWithTribePopup.lua:76 — true means "show Ransom if it is ever able".
            put('ransom_shown', safe(function()
                return UI.CanStartPlayerOperation(me, ops.RANSOM_CLAN, params, true) == true
            end))
        end
        local targetMet, targetOffered, targetExcluded, inciteCost = nil, nil, nil, nil
        if action == 'incite_clan' then
            targetMet = safe(function()
                return player:GetDiplomacy():HasMet(a.target_player) == true
            end) == true
            put('incite.target_player', a.target_player)
            put('incite.target_met', targetMet)
            targetOffered = false
            if visible and manager ~= nil and type(tribe) == 'number' and tribe >= 0 then
                local targets = safe(function() return manager:GetTribeInciteTargets(tribe, me) end)
                if type(targets) == 'table' then
                    for _, t in ipairs(targets) do if t == a.target_player then targetOffered = true end end
                end
                targetExcluded = safe(function()
                    return manager:GetTribeInciteSourcePlayer(tribe) == me
                        and manager:GetTribeInciteTargetPlayer(tribe) == a.target_player
                end) == true
                inciteCost = safe(function()
                    return manager:GetTribeInciteCost(tribe, me, a.target_player)
                end)
            end
            put('incite.target_offered', targetOffered)
            put('incite.target_excluded', targetExcluded)
            put('incite.cost', inciteCost)
        end
        if reading then return end

        check(action == 'hire_clan' or action == 'incite_clan'
            or action == 'ransom_clan' or action == 'bribe_clan', 'UNKNOWN_ACTION')
        check(inside, 'INVALID_CLAN_PLOT')
        check(plot ~= nil and plot:GetX() == x and plot:GetY() == y and plotIndex ~= nil,
            'INVALID_CLAN_PLOT')
        check(visible, 'CLAN_NOT_VISIBLE')
        check(manager ~= nil, 'BARBARIAN_CLANS_UNAVAILABLE')
        check(type(tribe) == 'number' and tribe >= 0, 'NO_CLAN_AT_LOCATION')
        check(ops ~= nil and canCheck, 'CLAN_OPERATIONS_UNAVAILABLE')
        check(safe(function() return type(UI.RequestPlayerOperation) end) == 'function',
            'OPERATION_UNAVAILABLE')

        local op = nil
        if action == 'hire_clan' then
            -- TreatWithTribePopup.lua:45: Hire is only shown with at least one city.
            check(player:GetCities():GetCount() >= 1, 'NO_CITY_FOR_HIRE')
            op = ops.HIRE_CLAN
        elseif action == 'incite_clan' then
            op = ops.INCITE_CLAN
            check(targetMet, 'INCITE_TARGET_NOT_MET')
            check(targetOffered == true, 'INCITE_TARGET_NOT_OFFERED')
            check(not targetExcluded, 'INCITE_TARGET_EXCLUDED')
            check(type(inciteCost) == 'number' and inciteCost > 0, 'INCITE_COST_UNAVAILABLE')
            check(safe(function() return player:GetTreasury():GetGoldBalance() end) >= inciteCost,
                'INSUFFICIENT_GOLD')
            check(ops.PARAM_OTHER_PLAYER ~= nil, 'OPERATION_UNAVAILABLE')
            params[ops.PARAM_OTHER_PLAYER] = a.target_player
        elseif action == 'ransom_clan' then
            op = ops.RANSOM_CLAN
            check(UI.CanStartPlayerOperation(me, ops.RANSOM_CLAN, params, true) == true,
                'RANSOM_NOT_OFFERED')
        elseif action == 'bribe_clan' then
            -- Bribe is the paired alternative: the popup hides it while Ransom shows.
            check(UI.CanStartPlayerOperation(me, ops.RANSOM_CLAN, params, true) ~= true,
                'BRIBE_REPLACED_BY_RANSOM')
            op = ops.BRIBE_CLAN
        end
        check(op ~= nil, 'OPERATION_UNAVAILABLE')
        check(UI.CanStartPlayerOperation(me, op, params, false) == true, 'CANNOT_START_CLAN_OPERATION')
        if execute then UI.RequestPlayerOperation(me, op, params) end

    elseif action == 'raid_clan' or action == 'disperse_clan' then
        -- ===== Raid / Disperse the outpost under one of our units =====
        put('economies.action', action)
        local uid = a.unit_id
        put('unit_id', uid)
        local u = nil
        if type(unit) == 'function' then u = unit(uid) end
        put('unit_found', u ~= nil)
        local ux, uy = nil, nil
        if u ~= nil then
            ux = safe(function() return u:GetX() end); uy = safe(function() return u:GetY() end)
            put('unit_x', ux); put('unit_y', uy)
            put('unit_moves', safe(function() return u:GetMovesRemaining() end))
            put('unit_type', safe(function() return GameInfo.Units[u:GetUnitType()].UnitType end))
        end
        local plot = nil
        if type(ux) == 'number' and type(uy) == 'number' then
            plot = safe(function() return Map.GetPlot(ux, uy) end)
        end
        put('plot_found', plot ~= nil)
        put('plot_improvement', safe(function()
            local i = plot:GetImprovementType()
            return i >= 0 and GameInfo.Improvements[i].ImprovementType or 'NONE'
        end))
        local camp = safe(function() return GameInfo.Improvements['IMPROVEMENT_BARBARIAN_CAMP'] end)
        put('outpost_improvement_index', camp ~= nil and camp.Index or nil)
        put('on_outpost', plot ~= nil and camp ~= nil and plot:GetImprovementType() == camp.Index)
        local commandKey = action == 'raid_clan' and 'UNITCOMMAND_TREAT_WITH_CLAN_RAID'
            or 'UNITCOMMAND_TREAT_WITH_CLAN_DISPERSE'
        local row = safe(function() return GameInfo.UnitCommands[commandKey] end)
        put('command_row', commandKey)
        put('command_available', row ~= nil and row.Hash ~= nil)
        if row ~= nil then put('command_type', row.CommandType) end
        local can = nil
        if u ~= nil and row ~= nil and row.Hash ~= nil then
            can = safe(function() return UnitManager.CanStartCommand(u, row.Hash, false, true) end)
        end
        put('can_start_command', can)
        if reading then return end

        check(action == 'raid_clan' or action == 'disperse_clan', 'UNKNOWN_ACTION')
        check(u ~= nil, 'UNIT_NOT_FOUND')
        check(row ~= nil and row.Hash ~= nil, 'CLAN_COMMAND_UNAVAILABLE')
        check(plot ~= nil and plot:GetX() == ux and plot:GetY() == uy, 'UNIT_NOT_ON_MAP')
        check(camp ~= nil and plot:GetImprovementType() == camp.Index,
            'UNIT_NOT_ON_BARBARIAN_OUTPOST')
        check(can == true, 'CANNOT_START_CLAN_COMMAND')
        if execute then UnitManager.RequestCommand(u, row.Hash) end

    else
        put('economies.action_recognized', false)
        if reading then return end
        check(false, 'UNKNOWN_ACTION')
    end
end
'''
