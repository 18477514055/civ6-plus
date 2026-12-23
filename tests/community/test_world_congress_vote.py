"""Offline tests for the World Congress vote path (A05 fixes).

Pure-Python tests cover input validation/parsing.  Behavioural tests execute the
generated Lua against a mocked Civ VI InGame environment (Game / Players / World
Congress / UI / Events).  Those tests require the optional ``lupa`` Lua runtime
and are skipped when it is not installed.
"""

from __future__ import annotations

import pytest

from civ_mcp.lua import congress as wc
from civ_mcp.lua import parse_world_congress_response

try:  # optional test-only dependency (real Lua 5.3 interpreter for the mocked game API)
    from lupa import lua53
except ImportError:  # pragma: no cover
    lua53 = None  # type: ignore[assignment]

requires_lua = pytest.mark.skipif(
    lua53 is None, reason="lupa.lua53 Lua runtime not installed"
)

HASH_A = -2026419498
HASH_B = 1111382584

# cost of N total votes = costs0[N-1]; 1 vote is free.
# 4 votes = 24, 3 votes = 12 -> total 36; 57 - 36 = 21 (matches A05 57->21 example).
COSTS0 = [0, 6, 12, 24, 40, 60, 84, 112, 144, 180, 220]

LUA_PRELUDE = r"""
local S = SCENARIO
__prints = {}
function print(...)
    local n = select('#', ...)
    local parts = {}
    for i = 1, n do parts[#parts + 1] = tostring(select(i, ...)) end
    __prints[#__prints + 1] = table.concat(parts, "\t")
end
__ops = {}
__actions = {}
__lookupCalls = {}
__eventHandlers = {}

local state = S.state or {}
if state.turn == nil then state.turn = S.turn or 59 end
if state.active == nil then state.active = (S.active ~= false) end
if state.favor == nil then state.favor = S.favor or 0 end
S.state = state

Players = {}
for id, p in pairs(S.players or {}) do
    local met = {}
    for _, mid in ipairs(p.met or {}) do met[mid] = true end
    local pid = id
    Players[pid] = {
        IsHuman = function() return p.human ~= false end,
        IsAlive = function() return p.alive ~= false end,
        IsTurnActive = function() return state.active and true or false end,
        GetFavor = function() return state.favor end,
        GetDiplomacy = function()
            return { HasMet = function(_, other) return met[other] == true end }
        end,
    }
end

PlayerConfigurations = {}
for id, p in pairs(S.players or {}) do
    PlayerConfigurations[id] = {
        GetCivilizationShortDescription = function()
            return p.name or ("Player " .. tostring(id))
        end,
    }
end

Locale = {
    Lookup = function(text, ...)
        if type(text) ~= "string" then return text end
        if S.loc and S.loc[text] ~= nil then return S.loc[text] end
        return text
    end,
}

GameInfo = {
    Resolutions = function()
        local rows = S.resRows or {}
        local i = 0
        return function() i = i + 1; return rows[i] end
    end,
}

local costTbl = {}
for i, c in ipairs(S.costs0 or {}) do costTbl[i - 1] = c end
costTbl.MaxVotes = S.maxVotes or 5

local ress = {}
for i, r in ipairs(S.resolutions or {}) do
    local t = {}
    for j, v in ipairs(r.targets or {}) do t[j] = v end
    ress[i] = {
        Type = r.hash,
        TargetType = r.target_type,
        PossibleTargets = t,
        Winner = r.winner,
        ChosenThing = r.chosen,
        Name = r.name,
        Effect1Description = r.effect_a,
        Effect2Description = r.effect_b,
    }
end

local wcObj = nil
if S.hasWc ~= false then
    wcObj = {}
    function wcObj:IsInSession() return S.inSession and true or false end
    function wcObj:GetMeetingStatus() return { TurnsLeft = S.turnsLeft or 0 } end
    function wcObj:GetResolutions(pid) return ress end
    function wcObj:GetVotesandFavorCost(pid) return costTbl end
    function wcObj:GetProposals(pid)
        if S.proposals ~= nil then return S.proposals end
        return { Proposals = {} }
    end
end

Game = {
    GetLocalPlayer = function() return S.me end,
    GetCurrentGameTurn = function() return state.turn end,
    GetWorldCongress = function() return wcObj end,
}

Events = {
    WorldCongressStage1 = {
        Add = function(fn) __eventHandlers[#__eventHandlers + 1] = fn end,
        Remove = function(fn)
            for i = #__eventHandlers, 1, -1 do
                if __eventHandlers[i] == fn then table.remove(__eventHandlers, i) end
            end
        end,
    },
}

PlayerOperations = {
    PARAM_RESOLUTION_TYPE = "PARAM_RESOLUTION_TYPE",
    PARAM_WORLD_CONGRESS_VOTES = "PARAM_WORLD_CONGRESS_VOTES",
    PARAM_RESOLUTION_OPTION = "PARAM_RESOLUTION_OPTION",
    PARAM_RESOLUTION_SELECTION = "PARAM_RESOLUTION_SELECTION",
    WORLD_CONGRESS_RESOLUTION_VOTE = "VOTE",
    WORLD_CONGRESS_SUBMIT_TURN = "SUBMIT",
    WORLD_CONGRESS_DISCUSSION_VOTE = "DISCUSSION_VOTE",
}
ActionTypes = { ACTION_ENDTURN = "ACTION_ENDTURN" }

UI = {
    RequestPlayerOperation = function(player, op, params)
        if op == "VOTE" then
            __voteCalls = (__voteCalls or 0) + 1
            if S.throwOnVoteCall and __voteCalls == S.throwOnVoteCall then
                error("SIMULATED_SEND_FAILURE")
            end
        end
        __ops[#__ops + 1] = { player = player, op = op, params = params }
        if op == "VOTE" then
            if S.bumpTurnOnVote then state.turn = state.turn + 1 end
            if S.deactivateOnVote then state.active = false end
            if S.spendFavorOnVote then state.favor = state.favor - 1 end
        elseif op == "SUBMIT" then
            if S.bumpTurnOnSubmit then state.turn = state.turn + 1 end
            if S.deactivateOnSubmit then state.active = false end
        end
    end,
    RequestAction = function(action)
        __actions[#__actions + 1] = action
        if S.onEndTurn == "deactivate" then state.active = false end
    end,
}

ContextPtr = {
    LookUpControl = function(self, path)
        __lookupCalls[#__lookupCalls + 1] = path
        return nil
    end,
}
"""


def _base_scenario(**overrides):
    scenario = {
        "me": 0,
        "turn": 59,
        "state": {"turn": 59, "active": True, "favor": 57},
        "inSession": True,
        "turnsLeft": 3,
        "favor": 57,
        "maxVotes": 10,
        "costs0": list(COSTS0),
        "players": {
            0: {"name": "中国", "human": True, "alive": True, "met": [2]},
            2: {"name": "希腊", "human": False, "alive": True, "met": []},
            3: {"name": "未知国", "human": False, "alive": True, "met": []},
        },
        "loc": {
            "LOC_DISTRICT_CAMPUS_NAME": "学院",
            "LOC_DISTRICT_THEATER_NAME": "剧院",
            "LOC_RES_A": "某某决议",
            "LOC_RES_B": "另一决议",
            "LOC_EFFECT_A1": "效果甲",
            "LOC_EFFECT_A2": "效果乙",
            "LOC_EFFECT_B1": "效果丙",
            "LOC_EFFECT_B2": "效果丁",
            "LOC_PROP_DESC": "提案描述",
        },
        "resolutions": [
            {
                "hash": HASH_A,
                "target_type": "PlayerType",
                "targets": [0, 2, 3],
                "winner": 0,
                "chosen": 0,
                "name": "LOC_RES_A",
                "effect_a": "LOC_EFFECT_A1",
                "effect_b": "LOC_EFFECT_A2",
            },
            {
                "hash": HASH_B,
                "target_type": "District",
                "targets": ["LOC_DISTRICT_THEATER_NAME", "LOC_DISTRICT_CAMPUS_NAME"],
                "winner": 0,
                "chosen": "LOC_DISTRICT_CAMPUS_NAME",
                "name": "LOC_RES_B",
                "effect_a": "LOC_EFFECT_B1",
                "effect_b": "LOC_EFFECT_B2",
            },
        ],
        "proposals": {"Proposals": []},
        "resRows": [],
    }
    scenario.update(overrides)
    return scenario


EXPLICIT_VOTES = [
    {"hash": HASH_A, "option": 1, "target": 2, "votes": 4},
    {"hash": HASH_B, "option": 2, "target": "LOC_DISTRICT_CAMPUS_NAME", "votes": 3},
]

KEY = f"0:59:{HASH_A},{HASH_B}"


def _runtime(scenario):
    if lua53 is None:  # pragma: no cover
        pytest.skip("lupa.lua53 not installed")
    lua = lua53.LuaRuntime(unpack_returned_tuples=True)
    lua.globals().SCENARIO = lua.table_from(scenario, recursive=True)
    lua.execute(LUA_PRELUDE)
    return lua


def _prints(lua):
    t = lua.globals().__prints
    return [t[i] for i in range(1, len(t) + 1)]


def _ops(lua):
    t = lua.globals().__ops
    out = []
    for i in range(1, len(t) + 1):
        op = t[i]
        params = {}
        p = op.params
        for k, v in p.items():
            params[str(k)] = v
        out.append({"player": op.player, "op": op.op, "params": params})
    return out


def _actions(lua):
    t = lua.globals().__actions
    return [t[i] for i in range(1, len(t) + 1)]


def _lookup_calls(lua):
    t = lua.globals().__lookupCalls
    return [t[i] for i in range(1, len(t) + 1)]


def _handler_count(lua):
    return len(lua.globals().__eventHandlers)


def _global(lua, name):
    return lua.globals()[name]


def _fire_stage1(lua, player_id):
    lua.execute(
        f"""
        local copy = {{}}
        for _, f in ipairs(__eventHandlers) do copy[#copy + 1] = f end
        for _, f in ipairs(copy) do f({player_id}) end
        """
    )


def _vote_ops(ops):
    return [o for o in ops if o["op"] == "VOTE"]


def _submit_ops(ops):
    return [o for o in ops if o["op"] == "SUBMIT"]


def _receipt(lua):
    return _global(lua, "__civmcp_wc_receipt") or ""


# ---------------------------------------------------------------------------
# Pure-Python validation / parser tests (no Lua runtime required)
# ---------------------------------------------------------------------------


def test_explicit_ballot_python_validation(monkeypatch):
    monkeypatch.delenv("CIV_MCP_AUTO_DECISIONS", raising=False)
    with pytest.raises(ValueError, match="Explicit"):
        wc.build_register_wc_voter([])
    with pytest.raises(ValueError, match="Specify"):
        wc.build_register_wc_voter([{"hash": 7}])
    with pytest.raises(ValueError, match="option"):
        wc.build_register_wc_voter(
            [{"hash": 7, "option": 3, "target": 0, "votes": 1}]
        )
    with pytest.raises(ValueError, match="vote count"):
        wc.build_register_wc_voter(
            [{"hash": 7, "option": 1, "target": 0, "votes": 0}]
        )
    with pytest.raises(ValueError, match="Duplicate"):
        wc.build_register_wc_voter(
            [
                {"hash": 7, "option": 1, "target": 0, "votes": 1},
                {"hash": 7, "option": 2, "target": 0, "votes": 1},
            ]
        )
    with pytest.raises(ValueError, match="Ambiguous"):
        wc.build_register_wc_voter(
            [
                {
                    "hash": 7,
                    "resolution_hash": 8,
                    "option": 1,
                    "target": 0,
                    "votes": 1,
                }
            ]
        )
    with pytest.raises(ValueError, match="Ambiguous"):
        wc.build_register_wc_voter(
            [
                {
                    "hash": 7,
                    "option": 1,
                    "target": 0,
                    "target_index": 1,
                    "votes": 1,
                }
            ]
        )
    # aliases agree -> accepted; raw LOC string target survives as a Lua literal
    code = wc.build_register_wc_voter(
        [
            {
                "resolution_hash": -7,
                "option": 2,
                "target": "LOC_DISTRICT_CAMPUS_NAME",
                "num_votes": 3,
            }
        ]
    )
    assert '["-7"] = {o=2, t="LOC_DISTRICT_CAMPUS_NAME", v=3}' in code
    assert "local allowDefaults = false" in code


def test_defaults_opt_in_keeps_legacy_flag(monkeypatch):
    monkeypatch.setenv("CIV_MCP_AUTO_DECISIONS", "1")
    code = wc.build_register_wc_voter([])
    assert "local allowDefaults = true" in code
    assert "__civmcp_wc_votes = nil" in code


def test_parse_world_congress_roundtrip():
    lines = [
        "WC_STATUS|true|3|57|10|0,6,12,24,40",
        f"WC_RES|{HASH_A}|WC_RES_PLAYER|某决议|PLAYER|效果A|效果B|0|-1||0:中国~2:希腊",
        f"WC_RES|{HASH_B}|WC_RES_DISTRICT|另一决议|DISTRICT|效A|效B|1|0|学院|LOC_DISTRICT_CAMPUS_NAME:学院~LOC_DISTRICT_THEATER_NAME:剧院",
        "WC_PROP|0|中国|2|希腊|1|提案描述",
        "---END---",
    ]
    status = parse_world_congress_response(lines)
    assert status.is_in_session is True
    assert status.turns_until_next == 3
    assert status.favor == 57
    assert status.max_votes == 10
    assert status.favor_costs == [0, 6, 12, 24, 40]
    assert len(status.resolutions) == 2
    r0, r1 = status.resolutions
    assert r0.resolution_hash == HASH_A and r0.resolution_type == "WC_RES_PLAYER"
    assert r0.possible_targets == ["0:中国", "2:希腊"]
    assert r0.is_passed is False and r0.winner == -1
    assert r1.possible_targets == [
        "LOC_DISTRICT_CAMPUS_NAME:学院",
        "LOC_DISTRICT_THEATER_NAME:剧院",
    ]
    assert r1.is_passed is True and r1.chosen_thing == "学院"
    assert status.proposals[0].sender_id == 0 and status.proposals[0].target_id == 2
    assert status.proposals[0].description == "提案描述"


# ---------------------------------------------------------------------------
# Query Lua tests
# ---------------------------------------------------------------------------


@requires_lua
def test_query_local_player_zero_is_self_not_unmet():
    scenario = _base_scenario(inSession=False, turnsLeft=0)
    scenario["proposals"] = {"Proposals": []}
    lua = _runtime(scenario)
    lua.execute(wc.build_world_congress_query())
    lines = _prints(lua)
    status = parse_world_congress_response(lines)
    assert status.is_in_session is False
    assert status.turns_until_next == 0
    # Passed resolution: ChosenThing=0 is the local player -> own civ name, never Unmet.
    assert status.resolutions[0].chosen_thing == "中国"
    assert status.resolutions[0].winner == 0
    # PossibleTargets: player 0 is self; player 2 met; player 3 unmet.
    assert status.resolutions[0].possible_targets == ["0:中国", "2:希腊", "3:Unmet Player"]
    # Non-player passed target: raw LOC key resolved for display when available.
    assert status.resolutions[1].chosen_thing == "学院"
    assert "0:Unmet Player" not in status.resolutions[0].possible_targets
    assert "Unmet Player" not in lines[1].split("|")[9]  # self in the player-type row is named
    # In-session view would not mark results passed; the same self rule applies.
    assert status.favor == 57
    assert status.max_votes == 10
    assert status.favor_costs[:5] == [0, 6, 12, 24, 40]


@requires_lua
def test_query_non_player_targets_use_raw_loc_token_and_proposals_unwrap():
    scenario = _base_scenario(inSession=True)
    scenario["proposals"] = {
        "Proposals": [
            {
                "Sender": 0,
                "Target": 2,
                "Type": 1,
                "Description": "LOC_PROP_DESC",
            }
        ]
    }
    lua = _runtime(scenario)
    lua.execute(wc.build_world_congress_query())
    status = parse_world_congress_response(_prints(lua))
    assert status.is_in_session is True
    r0, r1 = status.resolutions
    # PlayerType keeps player IDs as canonical tokens; local 0 is self.
    assert r0.possible_targets == ["0:中国", "2:希腊", "3:Unmet Player"]
    # Non-player targets keep the RAW game value (LOC key), not a 0-based index.
    assert r1.possible_targets == [
        "LOC_DISTRICT_THEATER_NAME:剧院",
        "LOC_DISTRICT_CAMPUS_NAME:学院",
    ]
    assert len(status.proposals) == 1
    assert status.proposals[0].sender_name == "中国"
    assert status.proposals[0].target_name == "希腊"
    assert status.proposals[0].description == "提案描述"


@requires_lua
def test_query_non_player_chosen_raw_fallback_when_unlocalized():
    scenario = _base_scenario(inSession=False)
    scenario["loc"] = {}
    lua = _runtime(scenario)
    lua.execute(wc.build_world_congress_query())
    status = parse_world_congress_response(_prints(lua))
    # Locale.Lookup returns the key unchanged when unavailable -> keep raw visible.
    assert status.resolutions[1].chosen_thing == "LOC_DISTRICT_CAMPUS_NAME"


# ---------------------------------------------------------------------------
# Handler behaviour tests (mocked game)
# ---------------------------------------------------------------------------


@requires_lua
def test_insession_catchup_votes_exactly_once_and_resumes_active_player(monkeypatch):
    monkeypatch.delenv("CIV_MCP_AUTO_DECISIONS", raising=False)
    lua = _runtime(_base_scenario())
    lua.execute(wc.build_register_wc_voter(EXPLICIT_VOTES))

    ops = _ops(lua)
    votes = _vote_ops(ops)
    submits = _submit_ops(ops)
    assert [(v["params"]["PARAM_RESOLUTION_TYPE"],
             v["params"]["PARAM_RESOLUTION_OPTION"],
             v["params"]["PARAM_RESOLUTION_SELECTION"],
             v["params"]["PARAM_WORLD_CONGRESS_VOTES"]) for v in votes] == [
        (HASH_A, 1, 1, 4),   # PlayerType target=2 -> index 1 in [0,2,3]
        (HASH_B, 2, 1, 3),   # raw LOC target -> index 1 in [Theater, Campus]
    ]
    assert len(submits) == 1
    assert all(o["op"] == "VOTE" for o in ops[:2])
    assert _actions(lua) == ["ACTION_ENDTURN"]
    assert _lookup_calls(lua) == []  # no popup hiding
    assert _global(lua, "__civmcp_wc_submitted_key") == KEY
    assert _global(lua, "__civmcp_wc_resume_key") == KEY
    assert _global(lua, "__civmcp_wc_handler") is None
    assert _global(lua, "__civmcp_wc_votes") is None
    assert _handler_count(lua) == 0

    receipt = _receipt(lua)
    assert receipt.startswith("WC_VOTER|SUBMITTED|ballot=b1|")
    assert f"key={KEY}|turn=59|reason=OK" in receipt
    assert "cost=36|favorBefore=57|projectedFavorAfter=21" in receipt
    assert "favorAfter=" not in receipt  # only the projected estimate exists
    assert f"votes={HASH_A}:1:1:4:24;{HASH_B}:2:1:3:12" in receipt
    assert "resume=ACTION_ENDTURN_REQUESTED" in receipt
    assert any(p.startswith("OK:WC_VOTER_SUBMITTED|") for p in _prints(lua))

    # Re-registering the same session must not vote, submit or end the turn again.
    lua.execute(wc.build_register_wc_voter(EXPLICIT_VOTES))
    assert len(_ops(lua)) == 3
    assert _actions(lua) == ["ACTION_ENDTURN"]
    assert any("ERR:WC_VOTER_ALREADY_SUBMITTED" in p for p in _prints(lua))

    lua.execute('local r=Game.GetWorldCongress():GetResolutions(0); r[1],r[2]=r[2],r[1]')
    lua.execute(wc.build_register_wc_voter(EXPLICIT_VOTES))
    assert len(_ops(lua)) == 3
    assert _actions(lua) == ['ACTION_ENDTURN']


@requires_lua
def test_insession_non_active_local_human_still_votes_but_never_ends_turn(monkeypatch):
    monkeypatch.delenv("CIV_MCP_AUTO_DECISIONS", raising=False)
    scenario = _base_scenario()
    scenario["state"]["active"] = False  # blocking WC popup / not "active"
    lua = _runtime(scenario)
    lua.execute(wc.build_register_wc_voter(EXPLICIT_VOTES))

    ops = _ops(lua)
    assert len(_vote_ops(ops)) == 2
    assert len(_submit_ops(ops)) == 1
    assert _actions(lua) == []  # strictly no ACTION_ENDTURN for non-active player
    assert _global(lua, "__civmcp_wc_submitted_key") == KEY
    assert _global(lua, "__civmcp_wc_resume_key") is None
    receipt = _receipt(lua)
    assert "resume=NOT_SENT:NOT_ACTIVE_PLAYER" in receipt
    assert any(p.startswith("OK:WC_VOTER_SUBMITTED|") for p in _prints(lua))


@requires_lua
def test_resume_not_sent_when_turn_changes_during_submission(monkeypatch):
    monkeypatch.delenv("CIV_MCP_AUTO_DECISIONS", raising=False)
    scenario = _base_scenario()
    scenario["bumpTurnOnVote"] = True  # game advances while votes are being dispatched
    lua = _runtime(scenario)
    lua.execute(wc.build_register_wc_voter(EXPLICIT_VOTES))

    ops = _ops(lua)
    assert len(_vote_ops(ops)) == 2 and len(_submit_ops(ops)) == 1
    assert _actions(lua) == []
    assert "resume=NOT_SENT:TURN_CHANGED" in _receipt(lua)
    assert _global(lua, "__civmcp_wc_resume_key") is None
    assert _global(lua, "__civmcp_wc_submitted_key") == KEY


@requires_lua
def test_resume_not_sent_when_player_becomes_inactive(monkeypatch):
    monkeypatch.delenv("CIV_MCP_AUTO_DECISIONS", raising=False)
    scenario = _base_scenario()
    scenario["deactivateOnVote"] = True
    lua = _runtime(scenario)
    lua.execute(wc.build_register_wc_voter(EXPLICIT_VOTES))
    assert len(_vote_ops(_ops(lua))) == 2
    assert _actions(lua) == []
    assert "resume=NOT_SENT:NOT_ACTIVE_PLAYER" in _receipt(lua)


@requires_lua
def test_budget_insufficient_aborts_whole_ballot(monkeypatch):
    monkeypatch.delenv("CIV_MCP_AUTO_DECISIONS", raising=False)
    scenario = _base_scenario()
    scenario["state"]["favor"] = 35  # need 36
    lua = _runtime(scenario)
    lua.execute(wc.build_register_wc_voter(EXPLICIT_VOTES))

    assert _ops(lua) == []  # no partial vote, no submit
    assert _actions(lua) == []
    receipt = _receipt(lua)
    assert "WC_VOTER|ABORTED|" in receipt
    assert "reason=INSUFFICIENT_FAVOR" in receipt
    assert "needed=36" in receipt and "available=35" in receipt
    assert any(
        p.startswith("ERR:WC_VOTER_ABORTED|reason=INSUFFICIENT_FAVOR")
        for p in _prints(lua)
    )
    assert _global(lua, "__civmcp_wc_submitted_key") is None
    assert _global(lua, "__civmcp_wc_handler") is None
    assert _global(lua, "__civmcp_wc_votes") is None
    assert _handler_count(lua) == 0


@requires_lua
def test_incomplete_or_extra_ballot_never_votes(monkeypatch):
    monkeypatch.delenv("CIV_MCP_AUTO_DECISIONS", raising=False)
    # Missing one resolution entirely.
    lua = _runtime(_base_scenario())
    lua.execute(wc.build_register_wc_voter([EXPLICIT_VOTES[0]]))
    assert _ops(lua) == [] and _actions(lua) == []
    assert "reason=BALLOT_INCOMPLETE_OR_EXTRA" in _receipt(lua)

    # Extra unknown resolution keeps count == nRes but leaves a real one missing.
    lua = _runtime(_base_scenario())
    lua.execute(
        wc.build_register_wc_voter(
            [
                EXPLICIT_VOTES[0],
                {"hash": 999, "option": 1, "target": 0, "votes": 1},
            ]
        )
    )
    assert _ops(lua) == [] and _actions(lua) == []
    assert "WC_VOTER|ABORTED|" in _receipt(lua)

    # Right hashes plus an unknown extra.
    lua = _runtime(_base_scenario())
    lua.execute(
        wc.build_register_wc_voter(
            EXPLICIT_VOTES + [{"hash": 999, "option": 1, "target": 0, "votes": 1}]
        )
    )
    assert _ops(lua) == [] and _actions(lua) == []
    assert "reason=BALLOT_INCOMPLETE_OR_EXTRA" in _receipt(lua)


@requires_lua
@pytest.mark.parametrize(
    "vote_index,bad_target,resolution_override,reason",
    [
        (1, 0, None, "TARGET_NOT_FOUND"),  # legacy 0-based index misuse on non-player target
        (1, "LOC_UNKNOWN_TARGET", None, "TARGET_NOT_FOUND"),
        (0, 99, None, "TARGET_NOT_FOUND"),  # PlayerType: not in PossibleTargets
        (
            1,
            "LOC_DISTRICT_CAMPUS_NAME",
            ["LOC_DISTRICT_CAMPUS_NAME", "LOC_DISTRICT_CAMPUS_NAME"],
            "TARGET_AMBIGUOUS",
        ),
        (0, 2, [2, 2], "TARGET_AMBIGUOUS"),
    ],
)
def test_ambiguous_or_missing_target_aborts_all_votes(
    monkeypatch, vote_index, bad_target, resolution_override, reason
):
    monkeypatch.delenv("CIV_MCP_AUTO_DECISIONS", raising=False)
    scenario = _base_scenario()
    votes = [dict(v) for v in EXPLICIT_VOTES]
    votes[vote_index]["target"] = bad_target
    if resolution_override is not None:
        scenario["resolutions"][vote_index]["targets"] = resolution_override
    lua = _runtime(scenario)
    lua.execute(wc.build_register_wc_voter(votes))

    assert _ops(lua) == []  # the VALID first/other resolution is not voted either
    assert _actions(lua) == []
    assert f"reason={reason}" in _receipt(lua)
    assert _global(lua, "__civmcp_wc_submitted_key") is None


@requires_lua
def test_votes_exceed_max_or_cost_missing_aborts(monkeypatch):
    monkeypatch.delenv("CIV_MCP_AUTO_DECISIONS", raising=False)
    scenario = _base_scenario()
    scenario["maxVotes"] = 3  # ballot asks for 4 on resolution A
    lua = _runtime(scenario)
    lua.execute(wc.build_register_wc_voter(EXPLICIT_VOTES))
    assert _ops(lua) == [] and _actions(lua) == []
    assert "reason=VOTES_EXCEED_MAX" in _receipt(lua)

    scenario = _base_scenario()
    scenario["costs0"] = [0, 6, 12, None, 40, 60, 84, 112, 144, 180, 220]
    lua = _runtime(scenario)
    lua.execute(wc.build_register_wc_voter(EXPLICIT_VOTES))
    assert _ops(lua) == [] and _actions(lua) == []
    assert "reason=COST_UNAVAILABLE" in _receipt(lua)


@requires_lua
def test_no_possible_targets_or_not_in_session_refuses(monkeypatch):
    monkeypatch.delenv("CIV_MCP_AUTO_DECISIONS", raising=False)
    scenario = _base_scenario()
    scenario["resolutions"][1]["targets"] = []
    lua = _runtime(scenario)
    lua.execute(wc.build_register_wc_voter(EXPLICIT_VOTES))
    assert _ops(lua) == [] and _actions(lua) == []
    assert "reason=NO_POSSIBLE_TARGETS" in _receipt(lua)

    # Session not open at registration: just register; a stray handler call refuses.
    scenario = _base_scenario(inSession=False)
    lua = _runtime(scenario)
    lua.execute(wc.build_register_wc_voter(EXPLICIT_VOTES))
    assert _ops(lua) == [] and _actions(lua) == []
    assert _handler_count(lua) == 1
    assert any(p.startswith("OK:WC_VOTER_REGISTERED|") for p in _prints(lua))
    # Event fires while IsInSession() is still false -> refuse, do not vote/end.
    _fire_stage1(lua, 0)
    assert _ops(lua) == [] and _actions(lua) == []
    assert "reason=NOT_IN_SESSION" in _receipt(lua)
    assert _global(lua, "__civmcp_wc_handler") is None


@requires_lua
def test_event_driven_registration_votes_once_and_ignores_other_players(monkeypatch):
    monkeypatch.delenv("CIV_MCP_AUTO_DECISIONS", raising=False)
    scenario = _base_scenario(inSession=False)
    lua = _runtime(scenario)
    lua.execute(wc.build_register_wc_voter(EXPLICIT_VOTES))
    assert _ops(lua) == [] and _actions(lua) == []
    assert _handler_count(lua) == 1

    # Session starts; event fires for another player first -> ignored, handler kept.
    lua.globals().SCENARIO.inSession = True
    _fire_stage1(lua, 2)
    assert _ops(lua) == [] and _actions(lua) == []
    assert _handler_count(lua) == 1
    assert "IGNORED_OTHER_PLAYER" in "\n".join(_prints(lua))

    # Local player's event -> votes + one submit + one ACTION_ENDTURN (active, same turn).
    _fire_stage1(lua, 0)
    ops = _ops(lua)
    assert len(_vote_ops(ops)) == 2 and len(_submit_ops(ops)) == 1
    assert _actions(lua) == ["ACTION_ENDTURN"]
    assert _handler_count(lua) == 0

    # A second delivery must do nothing.
    _fire_stage1(lua, 0)
    assert len(_ops(lua)) == 3
    assert _actions(lua) == ["ACTION_ENDTURN"]


@requires_lua
def test_event_during_inflight_endturn_does_not_request_second_endturn(monkeypatch):
    monkeypatch.delenv("CIV_MCP_AUTO_DECISIONS", raising=False)
    scenario = _base_scenario(inSession=False)
    scenario["state"]["active"] = False  # an ACTION_ENDTURN is already being processed
    lua = _runtime(scenario)
    lua.execute(wc.build_register_wc_voter(EXPLICIT_VOTES))
    lua.globals().SCENARIO.inSession = True
    _fire_stage1(lua, 0)
    ops = _ops(lua)
    assert len(_vote_ops(ops)) == 2 and len(_submit_ops(ops)) == 1
    assert _actions(lua) == []
    assert "resume=NOT_SENT:NOT_ACTIVE_PLAYER" in _receipt(lua)


@requires_lua
def test_not_local_human_refuses_everything(monkeypatch):
    monkeypatch.delenv("CIV_MCP_AUTO_DECISIONS", raising=False)
    scenario = _base_scenario()
    scenario["players"][0]["human"] = False
    lua = _runtime(scenario)
    lua.execute(wc.build_register_wc_voter(EXPLICIT_VOTES))
    # In-session but local player is not human: defer, never vote/end.
    assert _ops(lua) == [] and _actions(lua) == []
    assert "IN_SESSION_NOT_LOCAL_HUMAN" in _receipt(lua)
    assert _handler_count(lua) == 1
    # Even a direct event call must refuse and clear the handler.
    _fire_stage1(lua, 0)
    assert _ops(lua) == [] and _actions(lua) == []
    assert "reason=NOT_LOCAL_HUMAN" in _receipt(lua)
    assert _global(lua, "__civmcp_wc_handler") is None


@requires_lua
def test_defaults_mode_only_when_opted_in(monkeypatch):
    monkeypatch.setenv("CIV_MCP_AUTO_DECISIONS", "1")
    lua = _runtime(_base_scenario())
    lua.execute(wc.build_register_wc_voter([]))
    ops = _ops(lua)
    votes = _vote_ops(ops)
    assert len(votes) == 2 and len(_submit_ops(ops)) == 1
    # defaults: option A, first target index 0, affordable vote counts (5 and 3)
    assert [(v["params"]["PARAM_RESOLUTION_OPTION"],
             v["params"]["PARAM_RESOLUTION_SELECTION"],
             v["params"]["PARAM_WORLD_CONGRESS_VOTES"]) for v in votes] == [
        (1, 0, 5),
        (1, 0, 3),
    ]
    # 57 - (40 + 12) = 5 (projected, not a read-back)
    assert "projectedFavorAfter=5" in _receipt(lua)
    assert "favorAfter=" not in _receipt(lua)
    assert _actions(lua) == ["ACTION_ENDTURN"]


@requires_lua
def test_direct_vote_guards(monkeypatch):
    # Not in session -> refused, no request.
    lua = _runtime(_base_scenario(inSession=False))
    lua.execute(wc.build_congress_vote(HASH_A, 1, 0, 2))
    assert _ops(lua) == []
    assert any(p.startswith("ERR:NOT_IN_SESSION") for p in _prints(lua))

    # In session: out-of-range index refused.
    lua = _runtime(_base_scenario())
    lua.execute(wc.build_congress_vote(HASH_A, 1, 3, 2))
    assert _ops(lua) == []
    assert any(p.startswith("ERR:WC_VOTE_REFUSED|reason=TARGET_OUT_OF_RANGE") for p in _prints(lua))

    # Insufficient favor refused; no partial vote.
    lua = _runtime(_base_scenario())
    lua.globals().SCENARIO.state.favor = 20
    lua.execute(wc.build_congress_vote(HASH_A, 1, 0, 4))  # 4 votes cost 24 > 20
    assert _ops(lua) == []
    assert any(p.startswith("ERR:WC_VOTE_REFUSED|reason=INSUFFICIENT_FAVOR") for p in _prints(lua))

    # Valid direct vote: exact vote count, correct 0-based selection, one request.
    lua = _runtime(_base_scenario())
    lua.execute(wc.build_congress_vote(HASH_A, 1, 1, 4))
    ops = _vote_ops(_ops(lua))
    assert len(ops) == 1
    assert ops[0]["params"] == {
        "PARAM_RESOLUTION_TYPE": HASH_A,
        "PARAM_WORLD_CONGRESS_VOTES": 4,
        "PARAM_RESOLUTION_OPTION": 1,
        "PARAM_RESOLUTION_SELECTION": 1,
    }
    assert any(p.startswith("OK:VOTED|") for p in _prints(lua))


@requires_lua
def test_direct_submit_guards_and_single_resume(monkeypatch):
    # Not in session -> nothing submitted, no end turn.
    lua = _runtime(_base_scenario(inSession=False))
    lua.execute(wc.build_congress_submit())
    assert _ops(lua) == [] and _actions(lua) == []
    assert any(p.startswith("ERR:NOT_IN_SESSION") for p in _prints(lua))

    # Active local human in session -> submit once + ACTION_ENDTURN once.
    lua = _runtime(_base_scenario())
    lua.execute(wc.build_congress_submit())
    assert len(_submit_ops(_ops(lua))) == 1
    assert _actions(lua) == ["ACTION_ENDTURN"]
    assert _lookup_calls(lua) == []
    assert "resume=ACTION_ENDTURN_REQUESTED" in _receipt(lua)

    # Calling submit again for the same session -> refused, no duplicate submit/end.
    lua.execute(wc.build_congress_submit())
    assert len(_submit_ops(_ops(lua))) == 1
    assert _actions(lua) == ["ACTION_ENDTURN"]
    assert any(p.startswith("ERR:ALREADY_SUBMITTED") for p in _prints(lua))

    # Non-active local human -> submit but never end turn.
    scenario = _base_scenario()
    scenario["state"]["active"] = False
    lua = _runtime(scenario)
    lua.execute(wc.build_congress_submit())
    assert len(_submit_ops(_ops(lua))) == 1
    assert _actions(lua) == []
    assert "resume=NOT_SENT:NOT_ACTIVE_PLAYER" in _receipt(lua)


@requires_lua
def test_send_lock_prevents_resending_prefix_after_interruption(monkeypatch):
    monkeypatch.delenv("CIV_MCP_AUTO_DECISIONS", raising=False)
    scenario = _base_scenario()
    scenario["throwOnVoteCall"] = 2  # first vote request succeeds, second raises
    lua = _runtime(scenario)
    lua.execute(wc.build_register_wc_voter(EXPLICIT_VOTES))

    # Only the first vote was dispatched; no submit, no ACTION_ENDTURN.
    ops = _ops(lua)
    assert len(_vote_ops(ops)) == 1
    assert len(_submit_ops(ops)) == 0
    assert _actions(lua) == []
    receipt = _receipt(lua)
    assert receipt.startswith("WC_VOTER|SEND_INTERRUPTED|")
    assert "sent=1|planned=2" in receipt
    # The per-key lock was claimed BEFORE the first send and is still held.
    assert _global(lua, "__civmcp_wc_send_lock") == KEY
    assert _global(lua, "__civmcp_wc_submitted_key") is None
    assert _global(lua, "__civmcp_wc_handler") is None
    assert any(p.startswith("ERR:WC_VOTER_SEND_INTERRUPTED|") for p in _prints(lua))

    # Re-registering the same ballot/session must NOT resend even the first half.
    lua.execute(wc.build_register_wc_voter(EXPLICIT_VOTES))
    assert len(_ops(lua)) == 1
    assert _actions(lua) == []
    assert any("ERR:WC_VOTER_ALREADY_SUBMITTED" in p for p in _prints(lua))
    assert "SEND_LOCK_HELD_PRIOR_ATTEMPT_UNKNOWN" in _receipt(lua)

    # A direct submit must also refuse while the lock is held (outcome unknown).
    lua.execute(wc.build_congress_submit())
    assert len(_ops(lua)) == 1
    assert _actions(lua) == []
    assert any(p.startswith("ERR:ALREADY_SUBMITTED") for p in _prints(lua))


@requires_lua
def test_stale_ballot_from_earlier_turn_never_votes_in_later_meeting(monkeypatch):
    monkeypatch.delenv("CIV_MCP_AUTO_DECISIONS", raising=False)
    scenario = _base_scenario(inSession=False)
    lua = _runtime(scenario)
    lua.execute(wc.build_register_wc_voter(EXPLICIT_VOTES))
    assert _global(lua, "__civmcp_wc_target_turn") == 59

    # The meeting actually opens two turns later; the stale ballot must abort.
    s = lua.globals().SCENARIO
    s.state.turn = 61
    s.inSession = True
    _fire_stage1(lua, 0)
    assert _ops(lua) == [] and _actions(lua) == []
    assert "reason=STALE_BALLOT_TURN_MISMATCH" in _receipt(lua)
    assert _global(lua, "__civmcp_wc_handler") is None
    assert _global(lua, "__civmcp_wc_submitted_key") is None


@requires_lua
def test_meeting_opening_later_within_same_turn_still_votes(monkeypatch):
    """A05 T59: countdown 0, no proposals yet; session opens after a trade in the same turn."""
    monkeypatch.delenv("CIV_MCP_AUTO_DECISIONS", raising=False)
    scenario = _base_scenario(inSession=False)
    scenario["turnsLeft"] = 0
    lua = _runtime(scenario)
    lua.execute(wc.build_register_wc_voter(EXPLICIT_VOTES))
    assert _ops(lua) == [] and _actions(lua) == []
    # Same turn (59), session becomes live and Stage1 fires -> normal vote.
    lua.globals().SCENARIO.inSession = True
    _fire_stage1(lua, 0)
    ops = _ops(lua)
    assert len(_vote_ops(ops)) == 2 and len(_submit_ops(ops)) == 1
    assert _actions(lua) == ["ACTION_ENDTURN"]
    assert _global(lua, "__civmcp_wc_submitted_key") == KEY
