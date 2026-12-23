"""Pending-decision orders as a typed snippet for the Plus order runner.

Only the standard UI player operations / city build-queue operations are sent:
  * Base/Assets/UI/Popups/ChooseArtifact.lua:11-45,78-89
      CHOOSE_ARTIFACT_PLAYER, PARAM_PLAYER_ONE = ActingPlayerID or TargetPlayerID.
      Types 1 (goody hut), 2 (barbarian camp), 5 (heroic relic) offer only the
      acting player; every other type offers both.
  * Base/Assets/UI/ReligionScreen.lua:116-137,446-500,838-926
      ADD_BELIEF, PARAM_BELIEF_TYPE = GameInfo.Beliefs[index].Hash,
      PARAM_INSERT_MODE = PlayerOperations.VALUE_EXCLUSIVE. The offer filter is
      the shipped PopulateAvailableBeliefs: not in some pantheon/religion,
      not IsTooManyForReligion, and never a BELIEF_CLASS_PANTHEON row.
  * Base/Assets/UI/ProductionHelper.lua:8,176-226,255-262 and
    Base/Assets/UI/Panels/ProductionPanel.lua:2885-2898,2962
      CityManager.RequestOperation(city, CityOperationTypes.BUILD, params):
        VALUE_APPEND (no placement; queue open in the shipped panel),
        VALUE_APPEND + PARAM_X/PARAM_Y (placement, StrategicView_MapPlacement.lua:26-72),
        VALUE_REMOVE_AT + PARAM_QUEUE_LOCATION (RemoveQueueItem),
        VALUE_SWAP / VALUE_MOVE_TO + PARAM_QUEUE_SOURCE_LOCATION +
        PARAM_QUEUE_DESTINATION_LOCATION (SwapQueueItem / MoveQueueItem).
      Index 0 is the item currently being produced (GetAt(0)); 1.. are queued.

Spy escape routes are deliberately NOT handled here: GetNextEscapingSpyID() can
crash natively in states without the SPY_CHOOSE_ESCAPE_ROUTE blocker, and the
runner already owns spy_escape. This module never calls it.

Each invocation emits at most one standard request inside `if execute then`.
No direct value mutation, no debug grants, no arbitrary Lua.
"""

SPECS = {
    "choose_artifact": {"player_id": "int"},
    "add_belief": {"belief": "type"},
    "queue_append": {"city_id": "int", "item": "type"},
    "queue_place": {"city_id": "int", "item": "type", "x": "int", "y": "int"},
    "queue_remove": {"city_id": "int", "index": "int"},
    "queue_move": {"city_id": "int", "from_index": "int", "to_index": "int"},
    "queue_swap": {"city_id": "int", "from_index": "int", "to_index": "int"},
}

# Inserted inside the resident's `local function run()` (a is the validated order).
# The surrounding runner owns boot/turn/actor checks, preview tickets and readback.
LUA = r'''
do
    local action = a.action
    local operation, params = nil, {}
    local ops = safe(function() return PlayerOperations end)
    local city_ops = safe(function() return CityOperationTypes end)
    local function num(v) return type(v) == 'number' and v == math.floor(v) end
    local function name_of(v)
        if v == nil then return nil end
        return safe(function() return Locale.Lookup(v) end)
    end

    -- Artifact ownership choice (ChooseArtifact.lua).
    local art_api_ok, art_pending, art_obj = nil, nil, nil
    local art_type, art_acting, art_target, art_choice = nil, nil, nil, nil
    -- Additional religion belief (ReligionScreen.lua).
    local rel, prel, rel_created, rel_earned, rel_equipped, belief_row = nil, nil, nil, nil, nil, nil
    -- City build queue (ProductionHelper.lua / ProductionPanel.lua).
    local c, q, q_size = nil, nil, nil
    local item_kind, item_row, item_hash, item_needs_placement = nil, nil, nil, nil

    if action == 'choose_artifact' then
        local ok_u, arch = pcall(function() return player:GetUnits():GetNextExtractingArchaeologist() end)
        art_api_ok = ok_u == true
        if art_api_ok then art_pending = arch ~= nil end
        put('artifact.api_ok', art_api_ok)
        put('artifact.pending', art_pending)
        if art_pending then
            put('artifact.unit_id', safe(function() return arch:GetID() end))
            put('artifact.x', safe(function() return arch:GetX() end))
            put('artifact.y', safe(function() return arch:GetY() end))
            local ok_i, idx = pcall(function() return arch:GetArchaeology():GetArtifactIndex() end)
            put('artifact.index_ok', ok_i == true)
            if ok_i then
                put('artifact.index', idx)
                local ok_o, obj = pcall(function() return Game.GetArtifactByIndex(idx) end)
                put('artifact.object_ok', ok_o == true and obj ~= nil)
                if ok_o and obj ~= nil then art_obj = obj end
            end
        end
        if art_obj ~= nil then
            art_type = safe(function() return art_obj.Type end)
            art_acting = safe(function() return art_obj.ActingPlayerID end)
            art_target = safe(function() return art_obj.TargetPlayerID end)
            put('artifact.type', art_type)
            put('artifact.acting_player', art_acting)
            put('artifact.target_player', art_target)
            put('artifact.acting_era', safe(function() return art_obj.ActingPlayerEra end))
            put('artifact.target_era', safe(function() return art_obj.TargetPlayerEra end))
            if num(art_acting) then
                put('artifact.acting_name', safe(function()
                    return name_of(PlayerConfigurations[art_acting]:GetPlayerName())
                end))
            end
            if num(art_target) then
                put('artifact.target_name', safe(function()
                    return name_of(PlayerConfigurations[art_target]:GetPlayerName())
                end))
            end
            if num(art_type) then
                -- ChooseArtifact.lua:29-45: Type 1/2/5 are the no-choice cases.
                art_choice = not (art_type == 1 or art_type == 2 or art_type == 5)
                put('artifact.choice', art_choice)
                local m = 0
                local function option(role, pid)
                    if not num(pid) then return end
                    m = m + 1
                    put('artifact.options.' .. m .. '.role', role)
                    put('artifact.options.' .. m .. '.player_id', pid)
                end
                option('acting', art_acting)
                if art_choice and art_target ~= art_acting then option('target', art_target) end
                put('artifact.option_count', m)
            end
        end

    elseif action == 'add_belief' then
        rel = safe(function() return Game.GetReligion() end)
        prel = safe(function() return player:GetReligion() end)
        put('religion.available', rel ~= nil and prel ~= nil)
        if rel ~= nil and prel ~= nil then
            rel_earned = safe(function() return prel:GetNumBeliefsEarned() end)
            rel_created = safe(function() return prel:GetReligionTypeCreated() end)
            put('religion.beliefs_earned', rel_earned)
            put('religion.religion_created', rel_created)
            if num(rel_created) and rel_created >= 0 then
                put('religion.religion_type', safe(function() return GameInfo.Religions[rel_created].ReligionType end))
            end
            local pantheon = safe(function() return prel:GetPantheon() end)
            put('religion.pantheon', pantheon)
            if num(pantheon) and pantheon >= 0 then
                put('religion.pantheon_type', safe(function() return GameInfo.Beliefs[pantheon].BeliefType end))
            end
            local list = safe(function() return rel:GetReligions() end)
            put('religion.list_available', type(list) == 'table')
            if type(list) == 'table' then
                for _, r in ipairs(list) do
                    if type(r) == 'table' and r.Founder == me then
                        if type(r.Beliefs) == 'table' then
                            rel_equipped = #r.Beliefs
                            for i, b in ipairs(r.Beliefs) do
                                local row = safe(function() return GameInfo.Beliefs[b] end)
                                if row ~= nil then put('religion.existing.' .. i, row.BeliefType) end
                            end
                        end
                        break
                    end
                end
            end
            put('religion.beliefs_equipped', rel_equipped)
            local due = nil
            if num(rel_created) and rel_created < 0 then due = false
            elseif num(rel_created) and num(rel_earned) and num(rel_equipped) then
                due = rel_earned > rel_equipped
            end
            put('religion.additional_belief_due', due)
        end
        belief_row = safe(function() return GameInfo.Beliefs[a.belief] end)
        put('belief.requested', a.belief)
        put('belief.found', belief_row ~= nil)
        if belief_row ~= nil then
            put('belief.type', safe(function() return belief_row.BeliefType end))
            put('belief.class', safe(function() return belief_row.BeliefClassType end))
            put('belief.name', safe(function() return name_of(belief_row.Name) end))
        end

    elseif action == 'queue_append' or action == 'queue_place' or action == 'queue_remove'
        or action == 'queue_move' or action == 'queue_swap' then
        c = city(a.city_id)
        put('queue.city_found', c ~= nil)
        put('queue.city_id', a.city_id)
        if c ~= nil then
            put('queue.city_name', safe(function() return name_of(c:GetName()) end))
            put('queue.owner', safe(function() return c:GetOwner() end))
            q = safe(function() return c:GetBuildQueue() end)
            put('queue.available', q ~= nil)
            if q ~= nil then
                q_size = safe(function() return q:GetSize() end)
                put('queue.size', q_size)
                if num(q_size) and q_size > 0 then
                    for i = 0, q_size - 1 do
                        local e = safe(function() return q:GetAt(i) end)
                        local k = 'queue.entries.' .. i .. '.'
                        put(k .. 'index', i)
                        if e ~= nil then
                            local kind, item = nil, nil
                            if e.UnitType ~= nil then
                                kind = 'unit'
                                item = safe(function() return GameInfo.Units[e.UnitType].UnitType end)
                            elseif e.BuildingType ~= nil then
                                kind = 'building'
                                item = safe(function() return GameInfo.Buildings[e.BuildingType].BuildingType end)
                            elseif e.DistrictType ~= nil then
                                kind = 'district'
                                item = safe(function() return GameInfo.Districts[e.DistrictType].DistrictType end)
                            elseif e.ProjectType ~= nil then
                                kind = 'project'
                                item = safe(function() return GameInfo.Projects[e.ProjectType].ProjectType end)
                            end
                            put(k .. 'kind', kind)
                            put(k .. 'item', item)
                        end
                    end
                end
            end
        end
        if action == 'queue_append' or action == 'queue_place' then
            local name = a.item
            if type(name) == 'string' then
                if string.sub(name, 1, 5) == 'UNIT_' then
                    item_kind = 'unit'
                    item_row = safe(function() return GameInfo.Units[name] end)
                elseif string.sub(name, 1, 9) == 'BUILDING_' then
                    item_kind = 'building'
                    item_row = safe(function() return GameInfo.Buildings[name] end)
                elseif string.sub(name, 1, 9) == 'DISTRICT_' then
                    item_kind = 'district'
                    item_row = safe(function() return GameInfo.Districts[name] end)
                elseif string.sub(name, 1, 8) == 'PROJECT_' then
                    item_kind = 'project'
                    item_row = safe(function() return GameInfo.Projects[name] end)
                end
            end
            put('queue.requested_item', name)
            put('queue.requested_kind', item_kind)
            put('queue.item_found', item_row ~= nil)
            if item_row ~= nil then
                item_hash = safe(function() return item_row.Hash end)
                local field = ({unit = 'UnitType', building = 'BuildingType',
                                district = 'DistrictType', project = 'ProjectType'})[item_kind]
                put('queue.item_type', safe(function() return item_row[field] end))
                put('queue.item_hash', item_hash)
                if item_kind == 'unit' or item_kind == 'project' then
                    item_needs_placement = false
                elseif q ~= nil and num(item_hash) then
                    local rp = safe(function() return item_row.RequiresPlacement end)
                    local placed = safe(function() return q:HasBeenPlaced(item_hash) end)
                    local built = false
                    if item_kind == 'building' then
                        built = safe(function() return c:GetBuildings():HasBuilding(item_row.Index) end)
                    end
                    if item_kind == 'building' and built == nil then item_needs_placement = nil
                    elseif item_kind == 'building' and built == true then item_needs_placement = false
                    elseif rp == nil or placed == nil then item_needs_placement = nil
                    elseif rp == true and placed == false then item_needs_placement = true
                    else item_needs_placement = false end
                end
                put('queue.item_needs_placement', item_needs_placement)
            end
            if action == 'queue_place' then
                put('queue.x', a.x)
                put('queue.y', a.y)
                put('queue.plot_found', safe(function()
                    local p = Map.GetPlot(a.x, a.y)
                    return p ~= nil and p:GetX() == a.x and p:GetY() == a.y
                end))
            end
        elseif action == 'queue_remove' then
            put('queue.requested_index', a.index)
        else
            put('queue.requested_from', a.from_index)
            put('queue.requested_to', a.to_index)
        end
    else
        put('decisions.action_recognized', false)
    end

    if reading then return end

    check(action == 'choose_artifact' or action == 'add_belief' or action == 'queue_append'
        or action == 'queue_place' or action == 'queue_remove' or action == 'queue_move'
        or action == 'queue_swap', 'UNKNOWN_ACTION')
    check(ops ~= nil, 'OPERATION_UNAVAILABLE')
    check(safe(function() return GameConfiguration.IsPaused() end) ~= true, 'GAME_PAUSED')
    check(safe(function() return UI.IsGameCoreBusy() end) ~= true, 'GAME_BUSY')

    if action == 'choose_artifact' then
        check(art_api_ok == true, 'ARTIFACT_API_UNAVAILABLE')
        check(art_pending == true, 'NO_PENDING_ARTIFACT')
        check(art_obj ~= nil, 'ARTIFACT_OBJECT_UNAVAILABLE')
        check(num(art_type) and num(art_acting) and num(art_target), 'ARTIFACT_STATE_UNAVAILABLE')
        check(art_choice ~= nil, 'ARTIFACT_STATE_UNAVAILABLE')
        check(a.player_id == art_acting or (art_choice == true and a.player_id == art_target),
            'NOT_AN_ARTIFACT_OWNER_OPTION')
        check(ops.CHOOSE_ARTIFACT_PLAYER ~= nil and ops.PARAM_PLAYER_ONE ~= nil, 'OPERATION_UNAVAILABLE')
        operation = ops.CHOOSE_ARTIFACT_PLAYER
        params[ops.PARAM_PLAYER_ONE] = a.player_id

    elseif action == 'add_belief' then
        check(rel ~= nil and prel ~= nil, 'RELIGION_UNAVAILABLE')
        check(num(rel_created), 'RELIGION_STATE_UNAVAILABLE')
        check(rel_created >= 0, 'NO_RELIGION_FOUNDED')
        check(num(rel_earned) and num(rel_equipped), 'BELIEF_STATE_UNAVAILABLE')
        check(rel_earned > rel_equipped, 'NO_BELIEF_DUE')
        check(belief_row ~= nil, 'UNKNOWN_BELIEF')
        check(belief_row.BeliefType == a.belief, 'UNKNOWN_BELIEF')
        check(belief_row.BeliefClassType ~= nil and belief_row.BeliefClassType ~= 'BELIEF_CLASS_PANTHEON',
            'BELIEF_NOT_OFFERED')
        local in_pantheon = safe(function() return rel:IsInSomePantheon(belief_row.Index) end)
        local in_religion = safe(function() return rel:IsInSomeReligion(belief_row.Index) end)
        local too_many = safe(function() return rel:IsTooManyForReligion(belief_row.Index, rel_created) end)
        check(in_pantheon ~= nil and in_religion ~= nil and too_many ~= nil, 'BELIEF_ELIGIBILITY_UNAVAILABLE')
        check(in_pantheon == false and in_religion == false and too_many == false, 'BELIEF_NOT_OFFERED')
        check(ops.ADD_BELIEF ~= nil and ops.PARAM_BELIEF_TYPE ~= nil and ops.PARAM_INSERT_MODE ~= nil
            and ops.VALUE_EXCLUSIVE ~= nil, 'OPERATION_UNAVAILABLE')
        operation = ops.ADD_BELIEF
        params[ops.PARAM_BELIEF_TYPE] = belief_row.Hash
        params[ops.PARAM_INSERT_MODE] = ops.VALUE_EXCLUSIVE

    else
        check(c ~= nil, 'UNKNOWN_CITY')
        check(q ~= nil, 'QUEUE_UNAVAILABLE')
        check(num(q_size), 'QUEUE_SIZE_UNAVAILABLE')
        check(city_ops ~= nil and city_ops.BUILD ~= nil and city_ops.PARAM_INSERT_MODE ~= nil,
            'OPERATION_UNAVAILABLE')
        check(CityManager ~= nil and CityManager.CanStartOperation ~= nil, 'OPERATION_UNAVAILABLE')
        local p = {}
        if action == 'queue_append' then
            check(item_row ~= nil, 'UNKNOWN_ITEM')
            check(num(item_hash), 'ITEM_HASH_UNAVAILABLE')
            check(item_needs_placement ~= nil, 'PLACEMENT_STATE_UNAVAILABLE')
            check(item_needs_placement == false, 'NEEDS_PLACEMENT')
            check(q_size - 1 < 7, 'QUEUE_FULL')
            local key = ({unit = 'PARAM_UNIT_TYPE', building = 'PARAM_BUILDING_TYPE',
                          district = 'PARAM_DISTRICT_TYPE', project = 'PARAM_PROJECT_TYPE'})[item_kind]
            check(key ~= nil and city_ops[key] ~= nil and city_ops.VALUE_APPEND ~= nil, 'OPERATION_UNAVAILABLE')
            if item_kind == 'unit' and item_row.UnitType == 'UNIT_TRADER' then
                local traders = 0
                for _, u in player:GetUnits():Members() do
                    if safe(function() return GameInfo.Units[u:GetType()].UnitType == 'UNIT_TRADER' end) == true then
                        traders = traders + 1
                    end
                end
                local cap = safe(function() return player:GetTrade():GetOutgoingRouteCapacity() end)
                check(num(cap), 'TRADER_CAP_UNAVAILABLE')
                check(traders < cap, 'TRADER_CAP_REACHED')
            end
            p[city_ops[key]] = item_hash
            p[city_ops.PARAM_INSERT_MODE] = city_ops.VALUE_APPEND
            local chk = {}
            chk[city_ops[key]] = item_hash
            check(q:CanProduce(item_hash, true) == true, 'CANNOT_PRODUCE')
            check(CityManager.CanStartOperation(c, city_ops.BUILD, chk, true) == true, 'CANNOT_PRODUCE')
        elseif action == 'queue_place' then
            check(item_row ~= nil, 'UNKNOWN_ITEM')
            check(num(item_hash), 'ITEM_HASH_UNAVAILABLE')
            check(item_kind == 'building' or item_kind == 'district', 'NOT_PLACEABLE')
            check(item_needs_placement ~= nil, 'PLACEMENT_STATE_UNAVAILABLE')
            check(item_needs_placement == true, 'PLACEMENT_NOT_REQUIRED')
            check(q_size - 1 < 7, 'QUEUE_FULL')
            local key = item_kind == 'building' and 'PARAM_BUILDING_TYPE' or 'PARAM_DISTRICT_TYPE'
            check(city_ops[key] ~= nil and city_ops.PARAM_X ~= nil and city_ops.PARAM_Y ~= nil
                and city_ops.VALUE_APPEND ~= nil, 'OPERATION_UNAVAILABLE')
            local plot = safe(function() return Map.GetPlot(a.x, a.y) end)
            check(plot ~= nil and plot:GetX() == a.x and plot:GetY() == a.y, 'INVALID_PLOT')
            p[city_ops[key]] = item_hash
            p[city_ops.PARAM_X] = a.x
            p[city_ops.PARAM_Y] = a.y
            p[city_ops.PARAM_INSERT_MODE] = city_ops.VALUE_APPEND
            local chk = {}
            chk[city_ops[key]] = item_hash
            chk[city_ops.PARAM_X] = a.x
            chk[city_ops.PARAM_Y] = a.y
            check(CityManager.CanStartOperation(c, city_ops.BUILD, chk, true) == true, 'CANNOT_PLACE')
        elseif action == 'queue_remove' then
            check(a.index < q_size, 'INDEX_OUT_OF_RANGE')
            check(q:GetAt(a.index) ~= nil, 'INDEX_OUT_OF_RANGE')
            check(city_ops.VALUE_REMOVE_AT ~= nil and city_ops.PARAM_QUEUE_LOCATION ~= nil,
                'OPERATION_UNAVAILABLE')
            p[city_ops.PARAM_INSERT_MODE] = city_ops.VALUE_REMOVE_AT
            p[city_ops.PARAM_QUEUE_LOCATION] = a.index
        elseif action == 'queue_swap' then
            check(a.from_index < q_size and a.to_index < q_size, 'INDEX_OUT_OF_RANGE')
            check(q:GetAt(a.from_index) ~= nil and q:GetAt(a.to_index) ~= nil, 'INDEX_OUT_OF_RANGE')
            check(a.from_index ~= a.to_index, 'SAME_INDEX')
            check(city_ops.VALUE_SWAP ~= nil and city_ops.PARAM_QUEUE_SOURCE_LOCATION ~= nil
                and city_ops.PARAM_QUEUE_DESTINATION_LOCATION ~= nil, 'OPERATION_UNAVAILABLE')
            p[city_ops.PARAM_INSERT_MODE] = city_ops.VALUE_SWAP
            p[city_ops.PARAM_QUEUE_SOURCE_LOCATION] = a.from_index
            p[city_ops.PARAM_QUEUE_DESTINATION_LOCATION] = a.to_index
        else
            check(a.from_index < q_size and a.to_index < q_size, 'INDEX_OUT_OF_RANGE')
            check(q:GetAt(a.from_index) ~= nil and q:GetAt(a.to_index) ~= nil, 'INDEX_OUT_OF_RANGE')
            check(a.from_index ~= a.to_index, 'SAME_INDEX')
            check(city_ops.VALUE_MOVE_TO ~= nil and city_ops.PARAM_QUEUE_SOURCE_LOCATION ~= nil
                and city_ops.PARAM_QUEUE_DESTINATION_LOCATION ~= nil, 'OPERATION_UNAVAILABLE')
            p[city_ops.PARAM_INSERT_MODE] = city_ops.VALUE_MOVE_TO
            p[city_ops.PARAM_QUEUE_SOURCE_LOCATION] = a.from_index
            p[city_ops.PARAM_QUEUE_DESTINATION_LOCATION] = a.to_index
        end
        operation = 'build'
        params = p
    end

    if execute then
        if operation == 'build' then
            CityManager.RequestOperation(c, city_ops.BUILD, params)
        else
            UI.RequestPlayerOperation(me, operation, params)
        end
    end
end
'''
