"""Offline contract tests for play_council's Lua snippets (lupa.lua53, memory only)."""
from __future__ import annotations

import pytest

from civ_mcp import play_council


_FIXTURE = r'''
records = {}
sent = 0
sent_op, sent_actor, sent_params = nil, nil, nil

state = {
    favor = 100, in_session = false, segment = 4, paused = false, busy = false,
    costs = { [0] = 0, [1] = 6, [2] = 18, MaxVotes = 3 },
    emergencies = nil, proposals = nil,
}

Game = {
    GetWorldCongress = function() return state_wc end,
    GetCurrentTurnSegment = function() return state.segment end,
}
state_wc = {}
function state_wc:IsInSession() return state.in_session end
function state_wc:GetVotesandFavorCost(id) assert(id == 0); return state.costs end
function state_wc:GetEmergencies(id) assert(id == 0); return state.emergencies end
function state_wc:GetProposals(id) assert(id == 0); return state.proposals end

local player0 = {}
function player0:GetFavor() return state.favor end
Players = { [0] = player0 }

DB = { MakeHash = function(k)
    if k == 'TURNSEG_WORLDCONGRESS_1' then return 11 end
    if k == 'TURNSEG_WORLDCONGRESS_2' then return 12 end
    if k == 'TURNSEG_WORLDCONGRESS_RESOLUTION' then return 13 end
    return 0
end }

GameConfiguration = { IsPaused = function() return state.paused end }
UI = {
    IsGameCoreBusy = function() return state.busy end,
    RequestPlayerOperation = function(actor, op, params)
        sent = sent + 1; sent_actor = actor; sent_op = op; sent_params = params
    end,
}

PlayerOperations = {
    WORLD_CONGRESS_DISCUSSION_SELECTION = 902,
    WORLD_CONGRESS_DISCUSSION_VOTE = 901,
    PARAM_OTHER_PLAYER = 'other', PARAM_DISCUSSION_TYPE = 'discussion',
    PARAM_PLAYER_ONE = 'p1', PARAM_PLAYER_TWO = 'p2', PARAM_WORLD_CONGRESS_VOTES = 'votes',
}

GameInfo = {
    VotingBlockers = {
        WC_VOTING_BLOCKER_NOT_BLOCKING = { NoUpvote = false, NoDownvote = false },
        WC_VOTING_BLOCKER_AM_TARGET_OF_HOSTILE = { NoUpvote = true, NoDownvote = false },
        WC_VOTING_BLOCKER_AM_TARGET_OF_FRIENDLY = { NoUpvote = false, NoDownvote = true },
        WC_VOTING_BLOCKER_HAVENT_MET_TARGET = { NoUpvote = true, NoDownvote = true },
    },
}
'''


def _wrap(body: str) -> str:
    return (
        "function(a, execute, reading)\n"
        "  local me = 0\n"
        "  local player = Players[0]\n"
        "  local function safe(f) local ok, v = pcall(f); if ok then return v end end\n"
        "  local function put(k, v) records[#records + 1] = tostring(k) .. '=' .. tostring(v) end\n"
        "  local function check(ok, code) if not ok then error(code, 0) end end\n"
        "  local function run()\n" + body + "\n  end\n"
        "  return run()\n"
        "end"
    )


def fresh():
    lua = pytest.importorskip("lupa.lua53").LuaRuntime()
    lua.execute(_FIXTURE)
    lua.globals()._order = lua.eval(_wrap(play_council.LUA))
    lua.execute(
        "function _call(a, execute, reading) local ok, err = pcall(_order, a, execute, reading); return ok, err end"
    )
    return lua


def call(lua, action, execute=False, reading=False, **fields):
    args = {"action": action, "boot":"a"*24, "turn":59, **fields}
    ok, err = lua.globals()._call(lua.table_from(args), execute, reading)
    return bool(ok), err


def prep_request(lua, **changes):
    fields = {"Type": 501, "TypeName": "WC_EMERGENCY_MILITARY", "Target": 2, "Sender": 0,
              "Disabled": False, "ProposalBlockerType": None, "Name": "LOC_X"}
    # Keep the default fully explicit; mutations below replace one candidate.
    updates = ",".join(f"{k}={_lua(v)}" for k, v in {**fields, **changes}.items() if v is not None)
    lua.execute(
        "state.emergencies = { Proposals = { WC_PROPOSAL_TYPE_EMERGENCY = { FavorCost = 30, "
        "ProposalsOfType = { { " + updates + " } } } } }"
    )


def prep_ballot(lua, **changes):
    fields = {"Type": 601, "TypeName": "WC_EMERGENCY_WORLD_GAMES", "Target": 2, "Sender": 1,
              "Disabled": False, "VotingRestriction": "WC_VOTING_BLOCKER_NOT_BLOCKING"}
    updates = ",".join(f"{k}={_lua(v)}" for k, v in {**fields, **changes}.items() if v is not None)
    lua.execute(
        "state.proposals = { Proposals = { WC_PROPOSAL_TYPE_COMPETITION = { "
        "ProposalsOfType = { { " + updates + " } } } } }"
    )


def _lua(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, str):
        return repr(v).replace("'", '"')
    return str(v)


def test_specs_are_closed_and_typed():
    assert play_council.SPECS == {
        "request_special_session": {"discussion_type": "type", "target_id": "int"},
        "support_discussion": {"discussion_type": "type", "sender_id": "int", "target_id": "int", "votes": "int"},
        "oppose_discussion": {"discussion_type": "type", "sender_id": "int", "target_id": "int", "votes": "int"},
    }
    for spec in play_council.SPECS.values():
        assert set(spec.values()) <= {"int", "type", "text"}
        assert not ({"boot", "turn", "action"} & set(spec))


def test_static_contract_single_operation_and_no_submit_or_end_turn():
    code = play_council.LUA
    assert isinstance(code, str) and code
    assert code.count("UI.RequestPlayerOperation") == 1
    assert code.count("if execute then") == 1
    assert code.count("if reading then return end") == 1
    assert code.index("put('council.stage'") < code.index("if reading then return end") < code.index("if execute then")
    for forbidden in ("WORLD_CONGRESS_SUBMIT_TURN", "ACTION_ENDTURN", "RequestAction", "FinishMoves",
                      "GameCore_Tuner", "GameCore.", "SetCurrentTurnSegment", "WORLD_CONGRESS_RESOLUTION_VOTE"):
        assert forbidden not in code
    # Both UI operations are chosen from the shipped PlayerOperations values.
    assert "ops.WORLD_CONGRESS_DISCUSSION_SELECTION" in code
    assert "ops.WORLD_CONGRESS_DISCUSSION_VOTE" in code


def test_request_special_session_preview_then_single_selection():
    lua = fresh()
    prep_request(lua)
    ok, err = call(lua, "request_special_session", discussion_type="WC_EMERGENCY_MILITARY", target_id=2)
    assert ok, err
    assert lua.globals().sent == 0
    # Preview already validated: proof is that the same state now executes cleanly.
    ok, err = call(lua, "request_special_session", execute=True, discussion_type="WC_EMERGENCY_MILITARY", target_id=2)
    assert ok, err
    g = lua.globals()
    assert g.sent == 1 and g.sent_actor == 0 and g.sent_op == 902
    params = g.sent_params
    assert params.other == 2 and params.discussion == 501
    records = list(g.records.values())
    assert "council.stage=between_sessions" in records
    assert "council.candidate.type_hash=501" in records
    assert "council.candidate.favor_cost=30" in records
    assert "council.favor=100" in records


@pytest.mark.parametrize("setup,action,fields,error", [
    ("state.in_session=true; state.segment=12", "request_special_session", {"discussion_type": "WC_EMERGENCY_MILITARY", "target_id": 2}, "NOT_BETWEEN_SESSIONS"),
    ("state.emergencies=nil", "request_special_session", {"discussion_type": "WC_EMERGENCY_MILITARY", "target_id": 2}, "EMERGENCY_PROPOSALS_UNAVAILABLE"),
    ("state.paused=true", "request_special_session", {"discussion_type": "WC_EMERGENCY_MILITARY", "target_id": 2}, "GAME_PAUSED"),
    ("state.busy=true", "request_special_session", {"discussion_type": "WC_EMERGENCY_MILITARY", "target_id": 2}, "GAME_BUSY"),
])
def test_request_stage_and_runtime_refusals(setup, action, fields, error):
    lua = fresh()
    prep_request(lua)
    lua.execute(setup)
    ok, err = call(lua, action, execute=True, **fields)
    assert not ok and err == error and lua.globals().sent == 0


@pytest.mark.parametrize("change,fields,error", [
    ({"Disabled": True}, {}, "PROPOSAL_DISABLED"),
    ({"ProposalBlockerType": "WC_PROPOSAL_BLOCKER_ALREADY_PROPOSED"}, {}, "PROPOSAL_BLOCKED"),
    ({"Target": 3}, {}, "PROPOSAL_NOT_FOUND"),
    ({"Type": None}, {}, "INVALID_DISCUSSION_TYPE"),
])
def test_request_candidate_refusals(change, fields, error):
    lua = fresh()
    # None means omit the field in prep_*; give an explicit separate type-name case below.
    if change == {"Type": None}:
        lua.execute(
            "state.emergencies = { Proposals = { WC_PROPOSAL_TYPE_EMERGENCY = { FavorCost = 30, "
            "ProposalsOfType = { { TypeName = 'WC_EMERGENCY_MILITARY', Target = 2, Disabled = false } } } } }"
        )
    else:
        prep_request(lua, **change)
    args = {"discussion_type": "WC_EMERGENCY_MILITARY", "target_id": 2, **fields}
    ok, err = call(lua, "request_special_session", execute=True, **args)
    assert not ok and err == error and lua.globals().sent == 0


def test_request_unknown_found_disabled_ambiguous_and_favor_cases():
    lua = fresh()
    prep_request(lua)
    ok, err = call(lua, "request_special_session", execute=True, discussion_type="WC_EMERGENCY_UNKNOWN", target_id=2)
    assert not ok and err == "PROPOSAL_NOT_FOUND" and lua.globals().sent == 0

    lua = fresh(); prep_request(lua)
    lua.execute("table.insert(state.emergencies.Proposals.WC_PROPOSAL_TYPE_EMERGENCY.ProposalsOfType, "
                "{ Type = 501, TypeName = 'WC_EMERGENCY_MILITARY', Target = 2, Disabled = false })")
    ok, err = call(lua, "request_special_session", execute=True, discussion_type="WC_EMERGENCY_MILITARY", target_id=2)
    assert not ok and err == "AMBIGUOUS_PROPOSAL" and lua.globals().sent == 0

    lua = fresh(); prep_request(lua)
    lua.execute("state.emergencies.Proposals.WC_PROPOSAL_TYPE_EMERGENCY.FavorCost = nil")
    ok, err = call(lua, "request_special_session", execute=True, discussion_type="WC_EMERGENCY_MILITARY", target_id=2)
    assert not ok and err == "FAVOR_COST_UNAVAILABLE" and lua.globals().sent == 0

    lua = fresh(); prep_request(lua)
    lua.execute("state.favor = 29")
    ok, err = call(lua, "request_special_session", execute=True, discussion_type="WC_EMERGENCY_MILITARY", target_id=2)
    assert not ok and err == "INSUFFICIENT_FAVOR" and lua.globals().sent == 0

    lua = fresh(); prep_request(lua)
    lua.execute("PlayerOperations.WORLD_CONGRESS_DISCUSSION_SELECTION = nil")
    ok, err = call(lua, "request_special_session", execute=True, discussion_type="WC_EMERGENCY_MILITARY", target_id=2)
    assert not ok and err == "OPERATION_UNAVAILABLE" and lua.globals().sent == 0


def _special(lua):
    lua.execute("state.in_session=true; state.segment=12")
    prep_ballot(lua)


@pytest.mark.parametrize("action,expected", [("support_discussion", 2), ("oppose_discussion", -2)])
def test_discussion_vote_preview_and_single_operation(action, expected):
    lua = fresh()
    _special(lua)
    fields = {"discussion_type": "WC_EMERGENCY_WORLD_GAMES", "sender_id": 1, "target_id": 2, "votes": 2}
    ok, err = call(lua, action, **fields)
    assert ok, err
    assert lua.globals().sent == 0
    ok, err = call(lua, action, execute=True, **fields)
    assert ok, err
    g = lua.globals()
    assert g.sent == 1 and g.sent_actor == 0 and g.sent_op == 901
    params = g.sent_params
    assert params.p1 == 1 and params.p2 == 2 and params.votes == expected
    records = list(g.records.values())
    assert "council.stage=special_session" in records
    assert "council.proposal.type_hash=601" in records
    assert "council.requested.vote_cost=6" in records


@pytest.mark.parametrize("setup,change,action,fields,error", [
    ("state.in_session=false; state.segment=4", {}, "support_discussion", {"votes": 2}, "NOT_SPECIAL_SESSION"),
    ("state.in_session=true; state.segment=11", {}, "support_discussion", {"votes": 2}, "NOT_SPECIAL_SESSION"),
    ("state.in_session=false; state.segment=12", {}, "support_discussion", {"votes": 2}, "NOT_SPECIAL_SESSION"),
    ("", {"Disabled": True}, "support_discussion", {"votes": 2}, "PROPOSAL_DISABLED"),
    ("", {"VotingRestriction": "UNKNOWN_BLOCKER"}, "support_discussion", {"votes": 2}, "UNKNOWN_VOTING_BLOCKER"),
    ("", {"VotingRestriction": "WC_VOTING_BLOCKER_AM_TARGET_OF_HOSTILE"}, "support_discussion", {"votes": 1}, "UPVOTE_BLOCKED"),
    ("", {"VotingRestriction": "WC_VOTING_BLOCKER_AM_TARGET_OF_FRIENDLY"}, "oppose_discussion", {"votes": 1}, "DOWNVOTE_BLOCKED"),
    ("", {}, "support_discussion", {"votes": 0}, "INVALID_VOTE_COUNT"),
    ("", {}, "support_discussion", {"votes": 4}, "VOTES_EXCEED_MAX"),
    ("state.favor=5", {}, "oppose_discussion", {"votes": 2}, "INSUFFICIENT_FAVOR"),
])
def test_vote_refusals_never_dispatch(setup, change, action, fields, error):
    lua = fresh()
    _special(lua)
    if change:
        prep_ballot(lua, **change)
    if setup:
        lua.execute(setup)
    args = {"discussion_type": "WC_EMERGENCY_WORLD_GAMES", "sender_id": 1, "target_id": 2, **fields}
    ok, err = call(lua, action, execute=True, **args)
    assert not ok and err == error and lua.globals().sent == 0


def test_vote_blocker_asymmetry_unknown_type_and_cost_limits():
    # A hostile-target restriction forbids upvotes but still permits opposition.
    lua = fresh(); _special(lua)
    prep_ballot(lua, VotingRestriction="WC_VOTING_BLOCKER_AM_TARGET_OF_HOSTILE")
    args = {"discussion_type": "WC_EMERGENCY_WORLD_GAMES", "sender_id": 1, "target_id": 2, "votes": 1}
    ok, err = call(lua, "oppose_discussion", execute=True, **args)
    assert ok, err and lua.globals().sent == 1 and lua.globals().sent_params.votes == -1

    # Wrong discussion name must not fall back to sender/target or another Type.
    lua = fresh(); _special(lua)
    ok, err = call(lua, "support_discussion", execute=True,
                   discussion_type="WC_EMERGENCY_WORLD_FAIR", sender_id=1, target_id=2, votes=1)
    assert not ok and err == "PROPOSAL_NOT_FOUND" and lua.globals().sent == 0

    # Same sender+target for two discussion types is ambiguous because the UI operation omits Type.
    lua = fresh(); _special(lua)
    lua.execute("table.insert(state.proposals.Proposals.WC_PROPOSAL_TYPE_COMPETITION.ProposalsOfType, "
                "{ Type = 602, TypeName = 'WC_EMERGENCY_WORLD_FAIR', Target = 2, Sender = 1, Disabled = false })")
    ok, err = call(lua, "support_discussion", execute=True, **args)
    assert not ok and err == "AMBIGUOUS_PROPOSAL" and lua.globals().sent == 0

    lua = fresh(); _special(lua)
    ok, err = call(lua, "support_discussion", execute=True, **args)
    assert ok, err and lua.globals().sent == 1
    lua = fresh(); _special(lua)
    lua.execute("state.costs.MaxVotes = nil")
    ok, err = call(lua, "support_discussion", execute=True, **args)
    assert not ok and err == "VOTE_LIMIT_UNAVAILABLE" and lua.globals().sent == 0

    lua = fresh(); _special(lua)
    lua.execute("state.costs[1] = nil")
    ok, err = call(lua, "support_discussion", execute=True, **{**args, "votes": 2})
    assert not ok and err == "VOTE_COST_UNAVAILABLE" and lua.globals().sent == 0

    lua = fresh(); _special(lua)
    lua.execute("state.proposals = nil")
    ok, err = call(lua, "support_discussion", execute=True, **args)
    assert not ok and err == "DISCUSSION_BALLOT_UNAVAILABLE" and lua.globals().sent == 0

    lua = fresh(); _special(lua)
    lua.execute("PlayerOperations.WORLD_CONGRESS_DISCUSSION_VOTE = nil")
    ok, err = call(lua, "support_discussion", execute=True, **args)
    assert not ok and err == "OPERATION_UNAVAILABLE" and lua.globals().sent == 0


def test_reading_returns_after_prestate_before_any_preflight_or_dispatch():
    lua = fresh()
    # Deliberately hostile state: normal session, no ballot, unknown action is not even needed.
    lua.execute("state.in_session=true; state.segment=11; state.paused=true; state.busy=true")
    ok, err = call(lua, "support_discussion", reading=True,
                   discussion_type="WC_EMERGENCY_WORLD_GAMES", sender_id=1, target_id=2, votes=2)
    assert ok, err
    g = lua.globals()
    assert g.sent == 0
    records = list(g.records.values())
    assert "council.stage=normal_session" in records
    assert "council.ballot_available=false" in records
    assert "council.action=support_discussion" in records


def test_preview_runs_preflight_and_refuses_without_dispatch():
    lua = fresh()
    _special(lua)
    lua.execute("state.favor = 0")
    ok, err = call(lua, "support_discussion", execute=False, reading=False,
                   discussion_type="WC_EMERGENCY_WORLD_GAMES", sender_id=1, target_id=2, votes=2)
    assert not ok and err == "INSUFFICIENT_FAVOR" and lua.globals().sent == 0
    # Evidence was still recorded before the refusal.
    assert "council.proposal_found=true" in list(lua.globals().records.values())


def test_unknown_action_refused_but_prestate_still_emitted():
    lua = fresh()
    ok, err = call(lua, "declare_war", execute=True)
    assert not ok and err == "UNKNOWN_ACTION" and lua.globals().sent == 0
    assert "council.action=declare_war" in list(lua.globals().records.values())
