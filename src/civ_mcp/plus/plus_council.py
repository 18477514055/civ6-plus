"""Read-only player-perspective World Congress, emergency and city-state quest panel.

All data comes from the local player's InGame UI-facing APIs:
  * Game.GetWorldCongress(): stage via turn segment, ballot proposals, out-of-session
    emergency/competition proposals, meeting countdown and vote costs.
  * Game.GetEmergencyManager():GetEmergencyInfoTable(local player): only the table
    the game itself hands to that player's tracker/popups.
  * Game.GetQuestsManager(): active quests for the local player from city-states
    it has met (the same filter used by the shipped CityStates screen).

No game mutation, no developer/omniscient APIs. Missing APIs and fields stay
null (availability flags say which blocks could be read); nothing is synthesized.
"""
from __future__ import annotations

from .plus_api import tool
from .plus_observe import _capture, _probe

TOOLS = [
    tool(
        "get_council_panel",
        "只读玩家视角议会面板：当前世界议会阶段（由回合段判定 normal_session/special_session/resolution/between_sessions，未知为 null）、"
        "会议倒计时、外交支持与投票成本；当前会议 `ballot_proposals`（GetProposals，特别会议讨论用）；"
        "会外可发起特别会议的 `available_emergency_proposals`（GetEmergencies，含紧急/援助/赛事分类与发起成本）；"
        "本地玩家可见的紧急事件进度 `emergencies`；已相遇且存活城邦给本地玩家的 `city_state_quests`。"
        "未知字段不补默认值，缺失 API 用 available=false 标明。不修改任何状态。",
        {},
    ),
]

# Shipped reference points (read during implementation):
#   DLC/Expansion2/UI/Additions/WorldCongressPopup.lua:81-88,1739-1807,1180-1355,1620-1760
#   DLC/Expansion2/UI/Additions/WorldCrisisTracker.lua:28-100
#   DLC/Expansion2/UI/Additions/WorldCrisisPopup.lua:41-85,196-205
#   DLC/Expansion2/UI/Additions/WorldCrisisSupport.lua:33-60,94-118
#   Base/Assets/UI/PartialScreens/CityStates.lua:255-274
#   Base/Assets/UI/Partials/PartialScreenHooks.lua:371-373
_QUERY = r'''
do
    local function localized(value, ...)
        if value == nil then return nil end
        return Locale.Lookup(value, ...)
    end

    local wc = safe(function() return Game.GetWorldCongress() end)
    local em = safe(function() return Game.GetEmergencyManager() end)
    put('council.world_congress_available', wc ~= nil)
    put('council.emergency_manager_available', em ~= nil)

    local in_session = nil
    if wc ~= nil then in_session = safe(function() return wc:IsInSession() end) end
    put('council.in_session', in_session)

    local segment = safe(function() return Game.GetCurrentTurnSegment() end)
    local h_normal = safe(function() return DB.MakeHash('TURNSEG_WORLDCONGRESS_1') end)
    local h_special = safe(function() return DB.MakeHash('TURNSEG_WORLDCONGRESS_2') end)
    local h_resolution = safe(function() return DB.MakeHash('TURNSEG_WORLDCONGRESS_RESOLUTION') end)
    put('council.turn_segment_hash', segment)
    local stage, segment_name = nil, nil
    if segment ~= nil and h_normal ~= nil and segment == h_normal then
        stage, segment_name = 'normal_session', 'TURNSEG_WORLDCONGRESS_1'
    elseif segment ~= nil and h_special ~= nil and segment == h_special then
        stage, segment_name = 'special_session', 'TURNSEG_WORLDCONGRESS_2'
    elseif segment ~= nil and h_resolution ~= nil and segment == h_resolution then
        stage, segment_name = 'resolution', 'TURNSEG_WORLDCONGRESS_RESOLUTION'
    elseif in_session == false then
        stage = 'between_sessions'
        if segment ~= nil then segment_name = 'OTHER' end
    end
    put('council.stage', stage)
    put('council.turn_segment_name', segment_name)

    if wc ~= nil then
        local meeting = safe(function() return wc:GetMeetingStatus() end)
        put('council.meeting.available', type(meeting) == 'table')
        if type(meeting) == 'table' then
            if type(meeting.TurnsLeft) == 'number' then put('council.meeting.turns_left', meeting.TurnsLeft) end
            if type(meeting.Percentage) == 'number' then put('council.meeting.percentage', meeting.Percentage) end
        end
    else
        put('council.meeting.available', false)
    end

    put('council.favor', safe(function() return player:GetFavor() end))
    local costs = nil
    if wc ~= nil then costs = safe(function() return wc:GetVotesandFavorCost(me) end) end
    put('council.vote_costs_available', type(costs) == 'table')
    if type(costs) == 'table' then
        local max_votes = safe(function() return costs.MaxVotes end)
        put('council.max_votes', max_votes)
        if type(max_votes) == 'number' and max_votes >= 1 and max_votes == math.floor(max_votes) then
            for n = 1, max_votes do put('council.vote_cost.' .. tostring(n), costs[n - 1]) end
        end
    end

    local function emit_groups(prefix, raw, with_cost)
        local categories = type(raw) == 'table' and raw.Proposals or nil
        local available = type(categories) == 'table'
        put(prefix .. '.available', available)
        if not available then return end
        local keys = {}
        for k in pairs(categories) do keys[#keys + 1] = k end
        table.sort(keys, function(x, y) return tostring(x) < tostring(y) end)
        local pair_counts = {}
        if not with_cost then
            for _, group in pairs(categories) do
                if type(group)=='table' and type(group.ProposalsOfType)=='table' then
                    for _, p in pairs(group.ProposalsOfType) do
                        if type(p)=='table' then
                            local pair=tostring(p.Sender)..':'..tostring(p.Target)
                            pair_counts[pair]=(pair_counts[pair] or 0)+1
                        end
                    end
                end
            end
        end
        local count = 0
        for _, k in ipairs(keys) do
            local category = categories[k]
            if type(category) == 'table' and type(category.ProposalsOfType) == 'table' then
                local def = safe(function() return GameInfo.ProposalTypes[k] end)
                local children = {}
                for _, p in pairs(category.ProposalsOfType) do
                    if type(p) == 'table' then children[#children + 1] = p end
                end
                table.sort(children, function(x, y)
                    local a1 = tostring(x.TypeName) .. '|' .. tostring(x.Target) .. '|' .. tostring(x.Sender) .. '|' .. tostring(x.Type)
                    local a2 = tostring(y.TypeName) .. '|' .. tostring(y.Target) .. '|' .. tostring(y.Sender) .. '|' .. tostring(y.Type)
                    return a1 < a2
                end)
                for _, p in ipairs(children) do
                    count = count + 1
                    local base = prefix .. '.' .. tostring(count) .. '.'
                    put(base .. 'category_key', tostring(k))
                    if type(def) == 'table' then
                        put(base .. 'proposal_type', def.ProposalType)
                        read(base .. 'proposal_type_name', function() return localized(def.Name) end)
                    end
                    local type_name = safe(function() return p.TypeName end)
                    put(base .. 'type_name', type_name)
                    put(base .. 'type_hash', safe(function() return p.Type end))
                    put(base .. 'sender_id', safe(function() return p.Sender end))
                    local target = safe(function() return p.Target end)
                    put(base .. 'target_id', target)
                    put(base .. 'disabled', safe(function() return p.Disabled end))
                    put(base .. 'name_key', safe(function() return p.Name end))
                    local leader_name = nil
                    if type(target) == 'number' and (target==me or safe(function()return player:GetDiplomacy():HasMet(target)end)) then
                        leader_name = safe(function() return PlayerConfigurations[target]:GetLeaderName() end)
                    end
                    read(base .. 'name', function() return localized(p.Name, leader_name) end)
                    read(base .. 'description', function() return localized(p.Description, leader_name) end)
                    local meta = nil
                    if type(type_name) == 'string' then
                        meta = safe(function() return GameInfo.Discussions[type_name] end)
                    end
                    if type(meta) == 'table' then
                        put(base .. 'discussion_category', meta.ProposalType)
                        put(base .. 'emergency_code', meta.EmergencyType)
                    end
                    if with_cost then
                        put(base .. 'favor_cost', safe(function() return category.FavorCost end))
                    end
                    put(base .. 'voting_restriction', safe(function() return p.VotingRestriction end))
                    local restriction = safe(function() return p.VotingRestriction end)
                    local up, down, restriction_known = false, false, true
                    if restriction ~= nil and restriction ~= false then
                        local blocker = safe(function() return GameInfo.VotingBlockers[restriction] end)
                        if type(blocker) == 'table' then
                            up, down = blocker.NoUpvote, blocker.NoDownvote
                            put(base .. 'no_upvote', up)
                            put(base .. 'no_downvote', down)
                        else
                            restriction_known = false
                        end
                    end
                    put(base .. 'type_hash_required', with_cost)
                    put(base .. 'type_mapping', type(p.Type)=='number' and 'hash_present' or
                        (type(type_name)=='string' and 'name_only' or 'missing'))
                    if not with_cost then
                        -- VotingBlockers are directional; absence of a Type hash is
                        -- independent of whether the player is invited to vote.
                        local function direction(blocked)
                            if stage~='special_session' or in_session~=true then return 'NOT_SPECIAL_SESSION' end
                            if p.Disabled then return 'PROPOSAL_DISABLED' end
                            if not restriction_known or type(blocked)~='boolean' then return 'UNKNOWN_VOTING_BLOCKER' end
                            if blocked then return 'BLOCKED' end
                            if type(type_name)~='string' or type(p.Sender)~='number' or type(target)~='number' then
                                return 'MISSING_PROPOSAL_IDENTITY'
                            end
                            if pair_counts[tostring(p.Sender)..':'..tostring(target)]~=1 then return 'AMBIGUOUS_PROPOSAL' end
                            return 'PREVIEW_REQUIRED'
                        end
                        put(base .. 'support_status', direction(up))
                        put(base .. 'oppose_status', direction(down))
                    end
                    put(base .. 'proposal_blocker', safe(function() return p.ProposalBlockerType end))
                end
            end
        end
        put(prefix .. '.count', count)
    end

    local ballot, emergencies_raw = nil, nil
    if wc ~= nil then
        ballot = safe(function() return wc:GetProposals(me) end)
        emergencies_raw = safe(function() return wc:GetEmergencies(me) end)
    end
    emit_groups('council.ballot_proposals', ballot, false)
    emit_groups('council.available_emergency_proposals', emergencies_raw, true)

    local info = nil
    if em ~= nil then info = safe(function() return em:GetEmergencyInfoTable(me) end) end
    put('council.emergencies.available', type(info) == 'table')
    if type(info) == 'table' then
        local emergency_count = 0
        for _, item in ipairs(info) do
            if type(item) == 'table' then
                emergency_count = emergency_count + 1
                local base = 'council.emergencies.' .. tostring(emergency_count) .. '.'
                local emergency_type = safe(function() return item.EmergencyType end)
                put(base .. 'emergency_type_hash', emergency_type)
                put(base .. 'target_id', safe(function() return item.TargetID end))
                if emergency_type ~= nil then
                    local alliance = safe(function() return GameInfo.EmergencyAlliances[emergency_type] end)
                    if type(alliance) == 'table' then put(base .. 'emergency_type', alliance.EmergencyType) end
                    local rule = safe(function() return GameInfo.Emergencies_XP2[emergency_type] end)
                    if type(rule) == 'table' then
                        put(base .. 'hostile', safe(function() return rule.Hostile end))
                        put(base .. 'no_target', safe(function() return rule.NoTarget end))
                    end
                end
                put(base .. 'has_begun', safe(function() return item.HasBegun end))
                put(base .. 'turns_left', safe(function() return item.TurnsLeft end))
                put(base .. 'success', safe(function() return item.bSuccess end))
                put(base .. 'name_key', safe(function() return item.NameText end))
                read(base .. 'name', function() return localized(item.NameText) end)
                put(base .. 'target_city_name', safe(function() return item.TargetCityName end))
                put(base .. 'goal_description', safe(function() return item.GoalDescription end))
                put(base .. 'short_goal_description', safe(function() return item.ShortGoalDescription end))
                put(base .. 'target_short_goal_description', safe(function() return item.TargetShortGoalDescription end))
                put(base .. 'short_description', safe(function() return item.ShortDescriptionText end))
                local members = safe(function() return item.MemberIDs end)
                if type(members) == 'table' then
                    for j, pid in ipairs(members) do
                        local mkey = base .. 'members.' .. tostring(j) .. '.'
                        put(mkey .. 'player_id', pid)
                        local scores = safe(function() return item.ScoresTables end)
                        if type(scores) == 'table' then put(mkey .. 'score', safe(function() return scores[pid] end)) end
                        local tiers = safe(function() return item.MemberTiers end)
                        if type(tiers) == 'table' then put(mkey .. 'tier', safe(function() return tiers[pid] end)) end
                    end
                end
                local function emit_goal_counts(suffix, goals)
                    if type(goals) ~= 'table' then return end
                    local total, completed = 0, 0
                    for _, goal in ipairs(goals) do
                        total = total + 1
                        if type(goal) == 'table' and goal.Completed then completed = completed + 1 end
                    end
                    put(base .. suffix .. '_total', total)
                    put(base .. suffix .. '_completed', completed)
                end
                emit_goal_counts('goals', safe(function() return item.GoalsTable end))
                emit_goal_counts('target_goals', safe(function() return item.TargetGoalsTable end))
            end
        end
        put('council.emergencies.count', emergency_count)
    end

    local qm = safe(function() return Game.GetQuestsManager() end)
    put('council.city_state_quests.available', qm ~= nil)
    if qm ~= nil then
        local minors = safe(function() return PlayerManager.GetAliveMinorIDs() end)
        put('council.city_state_quests.players_available', type(minors) == 'table')
        if type(minors) == 'table' then
            local diplo = safe(function() return player:GetDiplomacy() end)
            for _, pid in ipairs(minors) do
                local met = pid == me
                if not met and diplo ~= nil then met = safe(function() return diplo:HasMet(pid) == true end) == true end
                if met then
                    local base = 'council.city_state_quests.' .. tostring(pid) .. '.'
                    put(base .. 'city_state_id', pid)
                    read(base .. 'name', function()
                        return localized(PlayerConfigurations[pid]:GetCivilizationShortDescription())
                    end)
                    local any_true, any_unknown, seen = false, false, false
                    for quest in GameInfo.Quests() do
                        seen = true
                        local index = quest.Index
                        local active = safe(function() return qm:HasActiveQuestFromPlayer(me, pid, index) end)
                        if active == true then
                            any_true = true
                            local qbase = base .. 'active.' .. tostring(index) .. '.'
                            put(qbase .. 'quest_index', index)
                            put(qbase .. 'quest_type', quest.QuestType)
                            read(qbase .. 'name', function() return qm:GetActiveQuestName(me, pid, index) end)
                            read(qbase .. 'description', function() return qm:GetActiveQuestDescription(me, pid, index) end)
                            read(qbase .. 'reward', function() return qm:GetActiveQuestReward(me, pid, index) end)
                        elseif active ~= false then
                            any_unknown = true
                        end
                    end
                    if any_true == true then put(base .. 'has_active_quest', true)
                    elseif seen and not any_unknown then put(base .. 'has_active_quest', false) end
                end
            end
        end
    end
end
'''


def dispatch(name, args, api):
    if name != "get_council_panel" or not isinstance(args, dict) or args:
        raise ValueError("get_council_panel 不接受参数")
    return _capture(api, lambda session: {
        "source": "InGame", **_probe(api, session, _QUERY),
    })
