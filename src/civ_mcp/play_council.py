"""World Congress discussion actions, as a typed snippet for the Plus order runner.

Only the standard UI operations are used:
  * WORLD_CONGRESS_DISCUSSION_SELECTION: while the Congress is NOT in session,
    select one available emergency/competition proposal for a special session.
  * WORLD_CONGRESS_DISCUSSION_VOTE: during TURNSEG_WORLDCONGRESS_2 (the special
    session), cast the votes for one Discussion as support (+) or opposition (-).

Deliberately unsupported here: normal-session resolutions, WORLD_CONGRESS_SUBMIT_TURN,
ACTION_ENDTURN, and emergency join/reject invitations. Normal-session voting stays
with the ordinary resolution route; this module refuses to mix the two ballots.
Every call sends at most one standard player operation; it never submits the
ballot or ends the turn.

References (shipped Base/DLC scripts, read only):
  DLC/Expansion2/UI/Additions/WorldCongressPopup.lua:226-278,1739-2310
  DLC/Expansion2/Data/Expansion2_Congress.xml:46-59,76-85,108-130
"""

SPECS = {
    "request_special_session": {"discussion_type": "type", "target_id": "int"},
    "support_discussion": {
        "discussion_type": "type",
        "sender_id": "int",
        "target_id": "int",
        "votes": "int",
    },
    "oppose_discussion": {
        "discussion_type": "type",
        "sender_id": "int",
        "target_id": "int",
        "votes": "int",
    },
}

# Inserted inside the resident's `local function run()` (a is the validated order).
# The surrounding runner owns boot/turn/actor checks, preview tickets and readback.
LUA = r'''
do
    local action = a.action
    local wc = safe(function() return Game.GetWorldCongress() end)
    local in_session = nil
    if wc ~= nil then
        in_session = safe(function() return wc:IsInSession() end)
    end
    put('council.world_congress_available', wc ~= nil)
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
    put('council.action', action)

    local favor = safe(function() return player:GetFavor() end)
    put('council.favor', favor)
    local costs = nil
    if wc ~= nil then
        costs = safe(function() return wc:GetVotesandFavorCost(me) end)
    end
    local max_votes = nil
    if type(costs) == 'table' then max_votes = costs.MaxVotes end
    put('council.vote_costs_available', type(costs) == 'table')
    put('council.max_votes', max_votes)
    if type(costs) == 'table' and type(max_votes) == 'number'
        and max_votes >= 1 and max_votes == math.floor(max_votes) then
        for n = 1, max_votes do
            put('council.vote_cost.' .. tostring(n), costs[n - 1])
        end
    end

    local source_available = false
    local proposal, proposal_category = nil, nil
    local proposal_count = 0
    local pair_count = 0
    local restriction_seen, blocker = false, nil

    if action == 'request_special_session' then
        local raw = nil
        if wc ~= nil then
            raw = safe(function() return wc:GetEmergencies(me) end)
        end
        local categories = type(raw) == 'table' and raw.Proposals or nil
        source_available = type(categories) == 'table'
        put('council.candidate_source_available', source_available)
        if source_available then
            for _, category in pairs(categories) do
                if type(category) == 'table' and type(category.ProposalsOfType) == 'table' then
                    for _, candidate in pairs(category.ProposalsOfType) do
                        if type(candidate) == 'table'
                            and candidate.TypeName == a.discussion_type
                            and candidate.Target == a.target_id then
                            proposal_count = proposal_count + 1
                            if proposal_count == 1 then
                                proposal, proposal_category = candidate, category
                            end
                        end
                    end
                end
            end
        end
        put('council.candidate_count', proposal_count)
        put('council.candidate_found', proposal ~= nil)
        if proposal ~= nil then
            put('council.candidate.type_hash', proposal.Type)
            put('council.candidate.target_id', proposal.Target)
            put('council.candidate.type_name', proposal.TypeName)
            put('council.candidate.disabled', proposal.Disabled)
            put('council.candidate.proposal_blocker', proposal.ProposalBlockerType)
            put('council.candidate.favor_cost', proposal_category.FavorCost)
        end
    elseif action == 'support_discussion' or action == 'oppose_discussion' then
        local raw = nil
        if wc ~= nil then
            raw = safe(function() return wc:GetProposals(me) end)
        end
        local categories = type(raw) == 'table' and raw.Proposals or nil
        source_available = type(categories) == 'table'
        put('council.ballot_available', source_available)
        if source_available then
            for _, category in pairs(categories) do
                if type(category) == 'table' and type(category.ProposalsOfType) == 'table' then
                    for _, candidate in pairs(category.ProposalsOfType) do
                        if type(candidate) == 'table' then
                            if candidate.Sender == a.sender_id and candidate.Target == a.target_id then
                                pair_count = pair_count + 1
                            end
                            if candidate.TypeName == a.discussion_type
                                and candidate.Target == a.target_id
                                and candidate.Sender == a.sender_id then
                                proposal_count = proposal_count + 1
                                if proposal_count == 1 then proposal = candidate end
                            end
                        end
                    end
                end
            end
        end
        put('council.sender_target_proposal_count', pair_count)
        put('council.proposal_count', proposal_count)
        put('council.proposal_found', proposal ~= nil)
        if proposal ~= nil then
            restriction_seen = proposal.VotingRestriction ~= nil and proposal.VotingRestriction ~= false
            if restriction_seen then
                local key = proposal.VotingRestriction
                blocker = safe(function() return GameInfo.VotingBlockers[key] end)
            end
            put('council.proposal.type_hash', proposal.Type)
            -- OnAccept (2256-61) binds a vote by Sender + Target only. A hash is
            -- required for a new selection (2288-90), NOT for a current vote.
            put('council.proposal.type_hash_required', false)
            put('council.proposal.type_hash_available', type(proposal.Type)=='number')
            put('council.proposal.sender_id', proposal.Sender)
            put('council.proposal.target_id', proposal.Target)
            put('council.proposal.type_name', proposal.TypeName)
            put('council.proposal.disabled', proposal.Disabled)
            put('council.proposal.voting_restriction', proposal.VotingRestriction)
            if type(blocker) == 'table' then
                put('council.proposal.no_upvote', blocker.NoUpvote)
                put('council.proposal.no_downvote', blocker.NoDownvote)
            end
            put('council.requested.votes', a.votes)
            if type(costs) == 'table' then
                put('council.requested.vote_cost', costs[a.votes - 1])
            end
        end
    else
        put('council.action_recognized', false)
    end

    local ballotKey=tostring(a.boot)..':'..tostring(a.turn)..':'..me
    local budget=(__civmcp_discussion_budget or {})[ballotKey]
    if budget then put('reserved_favor',budget.spent) end
    local pair=action=='request_special_session' and a.discussion_type or tostring(a.sender_id)
    local requestKey=ballotKey..':'..tostring(pair)..':'..tostring(a.target_id)
    put('request_sent',(__civmcp_discussion_sent or {})[requestKey] or 'NOT_REQUESTED')
    if reading then return end
    if action~='request_special_session' then check(__civmcp_special_submit~=ballotKey,'ALREADY_SUBMITTED') end

    check(action == 'request_special_session' or action == 'support_discussion'
        or action == 'oppose_discussion', 'UNKNOWN_ACTION')
    check(wc ~= nil, 'WORLD_CONGRESS_UNAVAILABLE')
    check(safe(function() return GameConfiguration.IsPaused() end) ~= true, 'GAME_PAUSED')
    check(safe(function() return UI.IsGameCoreBusy() end) ~= true, 'GAME_BUSY')

    local operation, params = nil, {}
    if action == 'request_special_session' then
        -- WorldCongressPopup.lua: OnAccept, m_IsInSession == false branch.
        check(stage == 'between_sessions' and in_session == false, 'NOT_BETWEEN_SESSIONS')
        check(source_available, 'EMERGENCY_PROPOSALS_UNAVAILABLE')
        if proposal_count > 1 then check(false, 'AMBIGUOUS_PROPOSAL') end
        check(proposal_count == 1 and proposal ~= nil, 'PROPOSAL_NOT_FOUND')
        check(type(proposal.Type) == 'number' and proposal.Type == math.floor(proposal.Type),
            'INVALID_DISCUSSION_TYPE')
        check(proposal.Target == a.target_id, 'TARGET_MISMATCH')
        check(type(proposal.TypeName) == 'string', 'INVALID_DISCUSSION_TYPE')
        check(not proposal.Disabled, 'PROPOSAL_DISABLED')
        check(not proposal.ProposalBlockerType, 'PROPOSAL_BLOCKED')
        local cost = proposal_category.FavorCost
        check(type(cost) == 'number' and cost >= 0 and cost == math.floor(cost),
            'FAVOR_COST_UNAVAILABLE')
        check(type(favor) == 'number', 'FAVOR_UNAVAILABLE')
        check(favor >= cost, 'INSUFFICIENT_FAVOR')
        local ops = safe(function() return PlayerOperations end)
        check(type(ops) == 'table' and ops.WORLD_CONGRESS_DISCUSSION_SELECTION ~= nil
            and ops.PARAM_OTHER_PLAYER ~= nil and ops.PARAM_DISCUSSION_TYPE ~= nil,
            'OPERATION_UNAVAILABLE')
        operation = ops.WORLD_CONGRESS_DISCUSSION_SELECTION
        params[ops.PARAM_OTHER_PLAYER] = proposal.Target
        params[ops.PARAM_DISCUSSION_TYPE] = proposal.Type
    else
        -- WorldCongressPopup.lua: OnAccept, m_CurrentStage == 2 (special session).
        -- Never run this against the ordinary stage-1 resolution ballot.
        check(in_session == true and stage == 'special_session', 'NOT_SPECIAL_SESSION')
        check(source_available, 'DISCUSSION_BALLOT_UNAVAILABLE')
        if pair_count > 1 then check(false, 'AMBIGUOUS_PROPOSAL') end
        if proposal_count > 1 then check(false, 'AMBIGUOUS_PROPOSAL') end
        check(pair_count == 1 and proposal_count == 1 and proposal ~= nil, 'PROPOSAL_NOT_FOUND')
        check(proposal.Sender == a.sender_id and proposal.Target == a.target_id, 'PROPOSAL_MISMATCH')
        check(type(proposal.TypeName) == 'string' and proposal.TypeName == a.discussion_type,
            'DISCUSSION_TYPE_MISMATCH')
        check(not proposal.Disabled, 'PROPOSAL_DISABLED')
        if restriction_seen then
            check(type(blocker) == 'table', 'UNKNOWN_VOTING_BLOCKER')
            if action == 'support_discussion' then
                check(type(blocker.NoUpvote)=='boolean', 'UNKNOWN_VOTING_BLOCKER')
                check(not blocker.NoUpvote, 'UPVOTE_BLOCKED')
            else
                check(type(blocker.NoDownvote)=='boolean', 'UNKNOWN_VOTING_BLOCKER')
                check(not blocker.NoDownvote, 'DOWNVOTE_BLOCKED')
            end
        end
        check(a.votes >= 1, 'INVALID_VOTE_COUNT')
        check(type(max_votes) == 'number' and max_votes >= 1
            and max_votes == math.floor(max_votes), 'VOTE_LIMIT_UNAVAILABLE')
        check(a.votes <= max_votes, 'VOTES_EXCEED_MAX')
        check(type(costs) == 'table', 'VOTE_COSTS_UNAVAILABLE')
        local cost = costs[a.votes - 1]
        check(type(cost) == 'number' and cost >= 0 and cost == math.floor(cost),
            'VOTE_COST_UNAVAILABLE')
        check(type(favor) == 'number', 'FAVOR_UNAVAILABLE')
        check(favor >= cost, 'INSUFFICIENT_FAVOR')
        if budget then check(budget.spent+cost<=budget.initial,'CUMULATIVE_FAVOR_EXCEEDED') end
        local ops = safe(function() return PlayerOperations end)
        check(type(ops) == 'table' and ops.WORLD_CONGRESS_DISCUSSION_VOTE ~= nil
            and ops.PARAM_PLAYER_ONE ~= nil and ops.PARAM_PLAYER_TWO ~= nil
            and ops.PARAM_WORLD_CONGRESS_VOTES ~= nil, 'OPERATION_UNAVAILABLE')
        operation = ops.WORLD_CONGRESS_DISCUSSION_VOTE
        params[ops.PARAM_PLAYER_ONE] = proposal.Sender
        params[ops.PARAM_PLAYER_TWO] = proposal.Target
        if action == 'support_discussion' then
            params[ops.PARAM_WORLD_CONGRESS_VOTES] = a.votes
        else
            params[ops.PARAM_WORLD_CONGRESS_VOTES] = -a.votes
        end
    end

    check(not (__civmcp_discussion_sent or {})[requestKey],'ALREADY_REQUESTED')
    if execute then
        __civmcp_discussion_sent=__civmcp_discussion_sent or {}
        __civmcp_discussion_sent[requestKey]=action..':'..tostring(a.votes or 0)
        if action~='request_special_session' then
            __civmcp_discussion_type=__civmcp_discussion_type or {}
            __civmcp_discussion_type[requestKey]=proposal.TypeName
            __civmcp_discussion_budget=__civmcp_discussion_budget or {}
            budget=budget or {initial=favor,spent=0}
            budget.spent=budget.spent+costs[a.votes-1]
            __civmcp_discussion_budget[ballotKey]=budget
        end
        local sent = UI.RequestPlayerOperation(me, operation, params)
        if action~='request_special_session' and sent~=false then
            __civmcp_discussion_dispatched=__civmcp_discussion_dispatched or {}
            __civmcp_discussion_dispatched[requestKey]=true
        end
        check(sent~=false, 'OPERATION_REFUSED')
    end
end
'''
