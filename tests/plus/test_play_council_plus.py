"""Offline tests for plus_council.get_council_panel. No game, HTTP or Tuner is used."""
from __future__ import annotations

import json
from pathlib import Path
import sys
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).resolve().parents[1]
from civ_mcp.plus import luacheck_min, plus_council, plus_observe

GAME = dict(phase="PLAYER_TURN", player=0, turn=80, boot="fixture-boot")


def test_tool_schema_and_invalid_inputs_never_touch_api():
    assert [t["name"] for t in plus_council.TOOLS] == ["get_council_panel"]
    schema = plus_council.TOOLS[0]["inputSchema"]
    assert schema == {"type": "object", "properties": {}, "required": [], "additionalProperties": False}
    desc = plus_council.TOOLS[0]["description"]
    for word in ("只读", "special_session", "ballot_proposals", "available_emergency_proposals",
                 "emergencies", "city_state_quests"):
        assert word in desc
    api = Mock()
    for name, args in [("get_council_panel", {"x": 1}), ("get_council_panel", None),
                       ("get_other", {}), ("get_council_panel", [])]:
        with pytest.raises(ValueError):
            plus_council.dispatch(name, args, api)
    assert not api.mock_calls


def test_static_lua_is_read_only_and_balanced():
    code = plus_observe._BASE + plus_council._QUERY
    assert luacheck_min.check(Mock(read_text=Mock(return_value=code))) == []
    assert not any(x in plus_council._QUERY for x in (
        "RequestPlayerOperation", "RequestOperation", "RequestAction", "ACTION_ENDTURN",
        "WORLD_CONGRESS_", "RemoveAt", "SetValue", "GameCore_Tuner", "---END---", "/api/",
    ))
    for token in ("GetWorldCongress()", "GetEmergencyInfoTable(me)", "GetQuestsManager()",
                  "HasActiveQuestFromPlayer", "GetEmergencies(me)", "GetProposals(me)",
                  "GetVotesandFavorCost(me)", "GetMeetingStatus()", "GetCurrentTurnSegment()",
                  "TURNSEG_WORLDCONGRESS_1", "TURNSEG_WORLDCONGRESS_2", "DB.MakeHash",
                  "diplo:HasMet(pid)", "GameInfo.Discussions[type_name]"):
        assert token in plus_council._QUERY
    assert "GetFavor" not in plus_council._QUERY or "player:GetFavor()" in plus_council._QUERY


def test_probe_turn_mismatch_is_discarded():
    api = Mock()
    api.session.return_value = GAME
    api.lua.return_value = ["OBS|turn|number|81", "OBS|player|number|0"]
    with pytest.raises(ValueError):
        plus_council.dispatch("get_council_panel", {}, api)
    assert api.lua.call_count == 2
    assert api.lua.call_args.kwargs == {"state": "InGame"}


def test_dispatch_shapes_json_and_uses_capture(monkeypatch):
    api = Mock()
    session = {**GAME, "gameSeed": 1, "mapSeed": 2, "leader": "LEADER_X", "run": None}

    def fake_capture(api_arg, collect, run=None, expected=None):
        assert api_arg is api
        assert run is None and expected is None
        data = collect(session.copy())
        return {"game": {}, "turn": session["turn"], **data}

    monkeypatch.setattr(plus_council, "_capture", fake_capture)
    monkeypatch.setattr(plus_council, "_probe", lambda api_arg, sess, query: {"council":{"stage": "between_sessions"}})
    result = plus_council.dispatch("get_council_panel", {}, api)
    json.dumps(result, allow_nan=False)
    assert result == {"game": {}, "turn": 80, "source": "InGame", "council": {"stage": "between_sessions"}}


_FIXTURE = r'''
lines = {}
print = function(s) lines[#lines + 1] = s end
state = {
    turn = 42, favor = 100, segment = 12, in_session = true,
    costs = { [0] = 0, [1] = 6, [2] = 18, MaxVotes = 3 },
    meeting = { TurnsLeft = 2, Percentage = 80 },
    minors = { 5, 6 }, met = { [5] = true, [6] = false },
    quest_pid = 5, quest_index = 1,
}
local player0 = {}
function player0:GetFavor() return state.favor end
function player0:GetDiplomacy() return { HasMet = function(_, pid) return state.met[pid] == true end } end
Players = { [0] = player0 }
Game = {
    GetLocalPlayer = function() return 0 end,
    GetCurrentGameTurn = function() return state.turn end,
    GetCurrentTurnSegment = function() return state.segment end,
    GetWorldCongress = function() return wc end,
    GetEmergencyManager = function() return em end,
    GetQuestsManager = function() return qm end,
}
DB = { MakeHash = function(k)
    if k == 'TURNSEG_WORLDCONGRESS_1' then return 11 end
    if k == 'TURNSEG_WORLDCONGRESS_2' then return 12 end
    if k == 'TURNSEG_WORLDCONGRESS_RESOLUTION' then return 13 end
    return 0
end }

wc = {}
function wc:IsInSession() return state.in_session end
function wc:GetMeetingStatus() return state.meeting end
function wc:GetVotesandFavorCost(id) assert(id == 0); return state.costs end
function wc:GetProposals(id)
    assert(id == 0)
    return { Proposals = {
        WC_PROPOSAL_TYPE_COMPETITION = { ProposalsOfType = {
            { Type = 602, TypeName = 'WC_EMERGENCY_WORLD_FAIR', Target = 2, Sender = 1, Disabled = true,
              VotingRestriction = 'WC_VOTING_BLOCKER_NOT_BLOCKING', Name = 'LOC_NAME_FAIR', Description = 'LOC_DESC_FAIR' },
            { Type = 601, TypeName = 'WC_EMERGENCY_WORLD_GAMES', Target = 2, Sender = 1, Disabled = false,
              VotingRestriction = 'WC_VOTING_BLOCKER_NOT_BLOCKING', Name = 'LOC_NAME_GAMES', Description = 'LOC_DESC_GAMES' },
        } },
        WC_PROPOSAL_TYPE_EMERGENCY = { ProposalsOfType = {
            { Type = 501, TypeName = 'WC_EMERGENCY_MILITARY', Target = 3, Sender = 1, Disabled = false,
              VotingRestriction = 'WC_VOTING_BLOCKER_AM_TARGET_OF_HOSTILE', Name = 'LOC_NAME_MIL', Description = 'LOC_DESC_MIL',
              ProposalBlockerType = 'WC_PROPOSAL_BLOCKER_ALREADY_PROPOSED' },
        } },
    } }
end
function wc:GetEmergencies(id)
    assert(id == 0)
    return { Proposals = {
        WC_PROPOSAL_TYPE_EMERGENCY = { FavorCost = 30, ProposalsOfType = {
            { Type = 501, TypeName = 'WC_EMERGENCY_MILITARY', Target = 3, Sender = 1, Disabled = false,
              Name = 'LOC_NAME_MIL', Description = 'LOC_DESC_MIL' },
        } },
        WC_PROPOSAL_TYPE_COMPETITION = { FavorCost = 20, ProposalsOfType = {
            { Type = 601, TypeName = 'WC_EMERGENCY_WORLD_GAMES', Target = 2, Sender = 1, Disabled = false,
              Name = 'LOC_NAME_GAMES', Description = 'LOC_DESC_GAMES' },
        } },
    } }
end

em = {}
function em:GetEmergencyInfoTable(id)
    assert(id == 0)
    return {
        { EmergencyType = 701, TargetID = 3, HasBegun = true, TurnsLeft = 4, bSuccess = false,
          NameText = 'LOC_EM_NAME_MIL', TargetCityName = 'LOC_CITY_X', ShortDescriptionText = 'Short desc',
          GoalDescription = 'Goal description', ShortGoalDescription = 'Short goal', TargetShortGoalDescription = 'Target goal',
          MemberIDs = { 0, 1 }, ScoresTables = { [0] = 12, [1] = 7 }, MemberTiers = { [0] = 1, [1] = 2 },
          GoalsTable = { { Completed = true }, { Completed = false }, { Completed = false } },
          TargetGoalsTable = { { Completed = false }, { Completed = true } } },
    }
end

qm = {}
function qm:HasActiveQuestFromPlayer(id, pid, index)
    assert(id == 0)
    return pid == state.quest_pid and index == state.quest_index
end
function qm:GetActiveQuestName() return 'Send a Trade Route' end
function qm:GetActiveQuestDescription() return 'Send a trade route to Zanzibar.' end
function qm:GetActiveQuestReward() return '1 Envoy' end

local quest_rows = {
    { Index = 1, QuestType = 'QUEST_SEND_TRADE_ROUTE' },
    { Index = 2, QuestType = 'QUEST_CLEAR_BARBARIAN_CAMP' },
}
GameInfo = {
    Quests = function()
        local i = 0
        return function() i = i + 1; return quest_rows[i] end
    end,
    ProposalTypes = {
        WC_PROPOSAL_TYPE_EMERGENCY = { ProposalType = 'WC_PROPOSAL_TYPE_EMERGENCY', Name = 'LOC_PROP_EMERGENCY' },
        WC_PROPOSAL_TYPE_COMPETITION = { ProposalType = 'WC_PROPOSAL_TYPE_COMPETITION', Name = 'LOC_PROP_COMPETITION' },
    },
    Discussions = {
        WC_EMERGENCY_MILITARY = { ProposalType = 'WC_PROPOSAL_TYPE_EMERGENCY', EmergencyType = 'EMERGENCY_MILITARY' },
        WC_EMERGENCY_WORLD_GAMES = { ProposalType = 'WC_PROPOSAL_TYPE_COMPETITION', EmergencyType = 'EMERGENCY_WORLD_GAMES' },
        WC_EMERGENCY_WORLD_FAIR = { ProposalType = 'WC_PROPOSAL_TYPE_COMPETITION', EmergencyType = 'EMERGENCY_WORLDS_FAIR' },
    },
    VotingBlockers = {
        WC_VOTING_BLOCKER_NOT_BLOCKING = { NoUpvote = false, NoDownvote = false },
        WC_VOTING_BLOCKER_AM_TARGET_OF_HOSTILE = { NoUpvote = true, NoDownvote = false },
    },
    EmergencyAlliances = { [701] = { EmergencyType = 'EMERGENCY_MILITARY' } },
    Emergencies_XP2 = { [701] = { Hostile = true, NoTarget = false } },
}
PlayerConfigurations = {
    [0] = { GetLeaderName = function() return 'LOC_LEADER_ME' end, GetCivilizationShortDescription = function() return 'LOC_CIV_ME' end },
    [2] = { GetLeaderName = function() return 'LOC_LEADER_B' end, GetCivilizationShortDescription = function() return 'LOC_CIV_B' end },
    [3] = { GetLeaderName = function() return 'LOC_LEADER_C' end, GetCivilizationShortDescription = function() return 'LOC_CIV_C' end },
    [5] = { GetLeaderName = function() return 'LOC_LEADER_Z' end, GetCivilizationShortDescription = function() return 'LOC_CIV_ZANZIBAR' end },
}
local locmap = {
    LOC_NAME_MIL = 'Military Emergency', LOC_NAME_GAMES = 'World Games', LOC_NAME_FAIR = 'World Fair',
    LOC_DESC_MIL = 'Military emergency description', LOC_DESC_GAMES = 'Games description', LOC_DESC_FAIR = 'Fair description',
    LOC_PROP_EMERGENCY = 'Emergencies', LOC_PROP_COMPETITION = 'Competitions',
    LOC_EM_NAME_MIL = 'Military Emergency', LOC_CITY_X = 'City X', LOC_CIV_ZANZIBAR = 'Zanzibar',
}
Locale = { Lookup = function(value) return locmap[value] or value end }
PlayerManager = { GetAliveMinorIDs = function() return state.minors end }
'''


def run_query():
    lua = pytest.importorskip("lupa.lua53").LuaRuntime()
    lua.execute(_FIXTURE)
    lua.execute("function run_obs()\n" + plus_observe._BASE + plus_council._QUERY + "\nend")
    lua.globals().run_obs()
    lines = [str(v) for v in lua.globals().lines.values()]
    return lua, plus_observe._parse(lines)


def test_dynamic_lua_panel_player_perspective_and_unknown_fields():
    lua, row = run_query()
    assert row["turn"] == 42 and row["player"] == 0
    c = row["council"]
    assert c["world_congress_available"] is True and c["emergency_manager_available"] is True
    assert c["in_session"] is True and c["stage"] == "special_session"
    assert c["turn_segment_name"] == "TURNSEG_WORLDCONGRESS_2"
    assert c["meeting"] == {"available": True, "turns_left": 2, "percentage": 80}
    assert c["favor"] == 100 and c["vote_costs_available"] is True and c["max_votes"] == 3
    assert c["vote_cost"] == {"1": 0, "2": 6, "3": 18}

    ballot = c["ballot_proposals"]
    assert ballot["available"] is True and ballot["count"] == 3
    first = ballot["1"]
    # Categories sorted by key, children sorted by TypeName/Target/Sender/Type.
    assert first["category_key"] == "WC_PROPOSAL_TYPE_COMPETITION"
    assert first["type_name"] == "WC_EMERGENCY_WORLD_FAIR" and first["disabled"] is True
    assert first["name"] == "World Fair" and first["description"] == "Fair description"
    assert first["proposal_type"] == "WC_PROPOSAL_TYPE_COMPETITION"
    assert first["emergency_code"] == "EMERGENCY_WORLDS_FAIR"
    assert first["sender_id"] == 1 and first["target_id"] == 2 and first["type_hash"] == 602
    mil = ballot["3"]
    assert mil["type_name"] == "WC_EMERGENCY_MILITARY"
    assert mil["no_upvote"] is True and mil["no_downvote"] is False
    assert mil["proposal_blocker"] == "WC_PROPOSAL_BLOCKER_ALREADY_PROPOSED"

    avail = c["available_emergency_proposals"]
    assert avail["available"] is True and avail["count"] == 2
    assert avail["1"]["type_name"] == "WC_EMERGENCY_WORLD_GAMES" and avail["1"]["favor_cost"] == 20
    assert avail["2"]["type_name"] == "WC_EMERGENCY_MILITARY" and avail["2"]["favor_cost"] == 30

    em = c["emergencies"]
    assert em["available"] is True and em["count"] == 1
    item = em["1"]
    assert item["emergency_type_hash"] == 701 and item["emergency_type"] == "EMERGENCY_MILITARY"
    assert item["hostile"] is True and item["no_target"] is False
    assert item["target_id"] == 3 and item["has_begun"] is True and item["turns_left"] == 4
    assert item["success"] is False and item["name"] == "Military Emergency"
    assert item["goals_total"] == 3 and item["goals_completed"] == 1
    assert item["target_goals_total"] == 2 and item["target_goals_completed"] == 1
    assert item["members"]["1"] == {"player_id": 0, "score": 12, "tier": 1}
    assert item["members"]["2"] == {"player_id": 1, "score": 7, "tier": 2}
    assert "score_sources" not in item  # never guessed or synthesized

    quests = c["city_state_quests"]
    assert quests["available"] is True and quests["players_available"] is True
    assert "5" in quests and "6" not in quests  # only met city-states
    cs = quests["5"]
    assert cs["city_state_id"] == 5 and cs["name"] == "Zanzibar" and cs["has_active_quest"] is True
    assert cs["active"]["1"]["quest_type"] == "QUEST_SEND_TRADE_ROUTE"
    assert cs["active"]["1"]["name"] == "Send a Trade Route"
    assert cs["active"]["1"]["description"] == "Send a trade route to Zanzibar."
    assert cs["active"]["1"]["reward"] == "1 Envoy"
    assert "2" not in cs["active"]


def test_dynamic_lua_missing_apis_stay_explicitly_unknown_without_errors():
    lua = pytest.importorskip("lupa.lua53").LuaRuntime()
    lua.execute(
        "lines = {}; print = function(s) lines[#lines+1] = s end\n"
        "state = { turn = 7, favor = 12, segment = 99 }\n"
        "local p = { GetFavor = function() return state.favor end }\n"
        "Players = { [0] = p }\n"
        "Game = { GetLocalPlayer=function() return 0 end, GetCurrentGameTurn=function() return state.turn end,\n"
        "  GetCurrentTurnSegment=function() return state.segment end,\n"
        "  GetWorldCongress=function() return nil end, GetEmergencyManager=function() return nil end,\n"
        "  GetQuestsManager=function() return nil end }\n"
        "DB = { MakeHash = function() return 11 end }\n"
    )
    lua.execute("function run_obs()\n" + plus_observe._BASE + plus_council._QUERY + "\nend")
    lua.globals().run_obs()
    row = plus_observe._parse([str(v) for v in lua.globals().lines.values()])
    c = row["council"]
    assert c["world_congress_available"] is False and c["emergency_manager_available"] is False
    assert c["in_session"] is None and c["stage"] is None
    assert c["meeting"]["available"] is False and c["ballot_proposals"]["available"] is False
    assert c["available_emergency_proposals"]["available"] is False
    assert c["emergencies"]["available"] is False
    assert c["city_state_quests"]["available"] is False
    assert c["favor"] == 12


def test_dynamic_lua_between_sessions_and_resolution_stage():
    # between_sessions: not in session and an ordinary turn segment.
    lua, _ = run_query()
    lua.execute("state.in_session=false; state.segment=4")
    lua.execute("lines = {}")
    lua.globals().run_obs()
    c = plus_observe._parse([str(v) for v in lua.globals().lines.values()])["council"]
    assert c["stage"] == "between_sessions" and c["turn_segment_name"] == "OTHER"

    # Resolution is its own segment, distinct from both voting stages.
    lua.execute("state.segment=13; state.in_session=true; lines = {}")
    lua.globals().run_obs()
    c = plus_observe._parse([str(v) for v in lua.globals().lines.values()])["council"]
    assert c["stage"] == "resolution" and c["turn_segment_name"] == "TURNSEG_WORLDCONGRESS_RESOLUTION"
