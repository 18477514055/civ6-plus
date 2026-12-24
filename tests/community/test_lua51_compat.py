"""Lua 5.1 (Civ6 Havok Script) compatibility gate and regression tests.

Civilization VI executes FireTuner Lua in a Lua 5.1-compatible runtime, which
rejects empty statements (e.g. ``; ;``) that Lua 5.3 accepts silently.
"""

from __future__ import annotations

import asyncio
import inspect
from unittest.mock import AsyncMock, Mock

import pytest

from civ_mcp import game_launcher, game_lifecycle, lua as lq
from civ_mcp.advisor import strategy as adv_strategy
from civ_mcp.game_state import GameState
from civ_mcp.lua import cities, congress, governance, great_people, notifications, tech


@pytest.fixture
def lua51():
    return pytest.importorskip("lupa.lua51").LuaRuntime()


def _exec_lua51(vm, code: str) -> list[str]:
    out: list[str] = []
    vm.globals().print = lambda *args: out.append("\t".join(str(a) for a in args))
    vm.execute(code)
    assert out and out[-1] == lq.SENTINEL
    return out[:-1]


@pytest.mark.parametrize(
    "assignments",
    [
        {0: "POLICY_DISCIPLINE"},
        {0: "POLICY_DISCIPLINE", 1: "POLICY_URBAN_PLANNING"},
        {
            0: "POLICY_DISCIPLINE",
            1: "POLICY_URBAN_PLANNING",
            2: "NONE",
            3: "POLICY_GOD_KING",
        },
        {0: "NONE", 1: "NONE"},
    ],
)
def test_build_set_policies_compiles_under_lua51(lua51, assignments):
    code = governance.build_set_policies(assignments)
    assert "; ;" not in code
    lua51.compile(code)


def test_multi_slot_set_policies_roundtrip_under_lua51(lua51, monkeypatch):
    lua51.execute(
        """
        slots = {[0] = -1, [1] = -1}
        slotTypes = {[0] = 1, [1] = 0}
        writes = 0
        lastClear = {}
        lastAdd = {}
        Game = {GetLocalPlayer = function() return 0 end, GetCurrentGameTurn = function() return 17 end}
        GameInfo = {
            Policies = {
                [1] = {PolicyType = "POLICY_DISCIPLINE", Index = 1, Hash = 101, GovernmentSlotType = "SLOT_MILITARY"},
                [2] = {PolicyType = "POLICY_URBAN_PLANNING", Index = 2, Hash = 102, GovernmentSlotType = "SLOT_ECONOMIC"},
            },
            Units = {},
            Yields = {},
        }
        GameInfo.Policies.POLICY_DISCIPLINE = GameInfo.Policies[1]
        GameInfo.Policies.POLICY_URBAN_PLANNING = GameInfo.Policies[2]
        local culture = {
            GetCurrentGovernment = function() return 0 end,
            GetNumPolicySlots = function() return 2 end,
            GetSlotType = function(_, s) return slotTypes[s] end,
            GetSlotPolicy = function(_, s) return slots[s] end,
            CanSlotPolicy = function() return true end,
            RequestPolicyChanges = function(_, clearList, addList)
                writes = writes + 1
                lastClear = clearList
                lastAdd = addList
                for slot, h in pairs(addList) do
                    if h == 101 then slots[slot] = 1 end
                    if h == 102 then slots[slot] = 2 end
                end
            end,
        }
        local emptyMembers = {Members = function() return function() return nil end end}
        Players = {
            [0] = {
                GetCulture = function() return culture end,
                GetTechs = function() return {GetScienceYield = function() return 5.0 end} end,
                GetUnits = function() return emptyMembers end,
                GetCities = function() return emptyMembers end,
            }
        }
        UI = {RequestPlayerOperation = function() end}
        PlayerOperations = {UNLOCK_POLICIES = 1}
        """
    )
    conn = Mock()
    conn.execute_write = AsyncMock(side_effect=lambda code: _exec_lua51(lua51, code))
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())

    receipt = asyncio.run(
        GameState(conn).set_policies(
            {0: "POLICY_DISCIPLINE", 1: "POLICY_URBAN_PLANNING"}
        )
    )
    assert receipt.startswith("POLICIES_OBSERVED|")
    assert "0:1:POLICY_DISCIPLINE|1:0:POLICY_URBAN_PLANNING" in receipt
    assert lua51.globals().writes == 1
    assert lua51.globals().lastAdd[0] == 101
    assert lua51.globals().lastAdd[1] == 102


def test_verify_production_handles_missing_gamecore_get_turns_left(lua51):
    lua51.execute(
        """
        Game = {GetLocalPlayer = function() return 0 end}
        bq_no_turns = {CurrentlyBuilding = function() return "UNIT_BUILDER" end}
        bq_with_turns = {
            CurrentlyBuilding = function() return "UNIT_BUILDER" end,
            GetTurnsLeft = function() return 10 end,
        }
        current_bq = bq_no_turns
        city = {GetID = function() return 65536 end, GetBuildQueue = function() return current_bq end}
        Players = {
            [0] = {
                GetCities = function()
                    return {Members = function() return ipairs({city}) end}
                end
            }
        }
        """
    )
    code = cities.build_verify_production(65536, "UNIT_BUILDER")
    lua51.compile(code)
    assert _exec_lua51(lua51, code) == ["CONFIRMED|queued"]

    lua51.execute("current_bq = bq_with_turns")
    assert _exec_lua51(lua51, code) == ["CONFIRMED|10 turns"]


def test_zero_arg_lua_builders_compile_under_lua51(lua51):
    compiled = 0
    for name in sorted(dir(lq)):
        if not name.startswith("build_"):
            continue
        fn = getattr(lq, name)
        if not callable(fn):
            continue
        sig = inspect.signature(fn)
        if not all(
            p.default is not inspect.Parameter.empty for p in sig.parameters.values()
        ):
            continue
        try:
            code = fn()
        except ValueError:
            # Some builders intentionally validate non-empty required inputs.
            continue
        if isinstance(code, str):
            lua51.compile(code)
            compiled += 1
    assert compiled >= 30


def test_great_person_claimant_me_can_recruit_and_reject_under_lua51(lua51, monkeypatch):
    lua51.execute(
        """
        timeline = {{Individual = 128, Class = 1, Era = 0, Cost = 60, Claimant = 0}}
        past = {}
        points = 61.96875
        eligible = true
        writes = 0
        lastOp = nil
        Game = {
            GetLocalPlayer = function() return 0 end,
            GetCurrentGameTurn = function() return 71 end,
            GetGreatPeople = function()
                return {
                    GetTimeline = function() return timeline end,
                    GetPastTimeline = function() return past end,
                    CanRecruitPerson = function(_, p, id) return eligible and p == 0 and id == 128 end,
                    CanRejectPerson = function(_, p, id) return eligible and p == 0 and id == 128 end,
                    GetRejectCost = function() return 30 end,
                    GetEarnConditionsText = function() return "" end,
                    CountPeopleReceivedByPlayer = function() return 0 end,
                    GetPatronizeCost = function() return 9999999 end,
                }
            end,
        }
        GameConfiguration = {GetValue = function() return "a" .. string.rep("0", 23) end}
        GameInfo = {
            GreatPersonClasses = {
                [1] = {MaxPlayerInstances = 0},
                GREAT_PERSON_CLASS_SCIENTIST = {Index = 1, MaxPlayerInstances = 0},
            },
            GreatPersonIndividuals = {[128] = {GreatPersonClassType = "GREAT_PERSON_CLASS_SCIENTIST"}},
            Yields = {YIELD_GOLD = {Index = 0}, YIELD_FAITH = {Index = 1}},
        }
        YieldTypes = {GOLD = 0, FAITH = 1}
        PlayerOperations = {
            PARAM_GREAT_PERSON_INDIVIDUAL_TYPE = 1,
            PARAM_YIELD_TYPE = 2,
            RECRUIT_GREAT_PERSON = 10,
            REJECT_GREAT_PERSON = 11,
            PATRONIZE_GREAT_PERSON = 12,
        }
        Players = {
            [0] = {
                GetGreatPeoplePoints = function()
                    return {
                        GetPointsTotal = function() return points end,
                        GetPointsPerTurn = function() return 3 end,
                    }
                end,
                GetReligion = function() return {GetFaithBalance = function() return 100 end} end,
                GetTreasury = function() return {GetGoldBalance = function() return 200 end} end,
            }
        }
        UI = {
            RequestPlayerOperation = function(_, op, params)
                writes = writes + 1
                lastOp = op
                if op == PlayerOperations.RECRUIT_GREAT_PERSON then
                    timeline = {}
                    past = {{Individual = 128, Claimant = 0}}
                    eligible = false
                end
            end
        }
        """
    )
    conn = Mock()
    conn.execute_write = AsyncMock(side_effect=lambda code: _exec_lua51(lua51, code))
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())

    res = asyncio.run(GameState(conn).recruit_great_person(128))
    assert "OK:GP_REQUESTED|RECRUIT|id:128" in res
    assert "RECEIVED_OBSERVED" in res
    assert lua51.globals().writes == 1

    # Also verify reject_great_person works when Claimant == me.
    lua51.execute(
        """
        timeline = {{Individual = 128, Class = 1, Era = 0, Cost = 60, Claimant = 0}}
        past = {}
        points = 61.96875
        eligible = true
        UI.RequestPlayerOperation = function(_, op, params)
            writes = writes + 1
            if op == PlayerOperations.REJECT_GREAT_PERSON then
                points = 31.96875
                eligible = false
            end
        end
        """
    )
    rej = asyncio.run(GameState(conn).reject_great_person(128))
    assert "OK:GP_REQUESTED|REJECT|id:128" in rej
    assert "PASS_OBSERVED" in rej
    assert lua51.globals().writes == 2

    # Claimed by ANOTHER player (id 1) must still be blocked as CLAIMED.
    lua51.execute(
        "timeline = {{Individual = 129, Class = 1, Era = 0, Cost = 60, Claimant = 1}}; past = {}; eligible = false"
    )
    blocked = asyncio.run(GameState(conn).recruit_great_person(129))
    assert "ERR:CANNOT_RECRUIT|CLAIMED|" in blocked
    assert lua51.globals().writes == 2


def test_set_research_passes_exclusive_insert_mode_and_compiles_lua51(lua51):
    lua51.execute(
        """
        sent = nil
        Game = {GetLocalPlayer = function() return 0 end}
        GameConfiguration = {GetValue = function() return false end}
        GameCapabilities = {HasCapability = function() return false end}
        GameInfo = {
            Technologies = function()
                local items = {{Index = 7, TechnologyType = "TECH_ASTROLOGY", Repeatable = false}}
                local i = 0
                return function() i = i + 1; return items[i] end
            end
        }
        Players = {
            [0] = {
                GetTechs = function()
                    return {
                        HasTech = function() return false end,
                        GetResearchingTech = function() return 15 end,
                        CanResearch = function() return true end,
                    }
                end
            }
        }
        PlayerOperations = {
            PARAM_TECH_TYPE = "tech",
            PARAM_INSERT_MODE = "mode",
            VALUE_EXCLUSIVE = "excl",
            RESEARCH = "RES",
        }
        UI = {RequestPlayerOperation = function(_, op, p) sent = {op = op, tech = p.tech, mode = p.mode} end}
        """
    )
    code = tech.build_set_research("TECH_ASTROLOGY")
    lua51.compile(code)
    out = _exec_lua51(lua51, code)
    assert out == ["OK:RESEARCHING|TECH_ASTROLOGY"]
    assert lua51.globals().sent.tech == 7
    assert lua51.globals().sent.mode == "excl"


def test_district_already_placed_hint_and_advisor_extra_compile_lua51(lua51):
    code = cities.build_produce_item(65536, "DISTRICT", "DISTRICT_CAMPUS", 19, 28)
    lua51.compile(code)
    assert "already_placed=" in code
    lua51.compile(adv_strategy._EXTRA)


def test_blocking_tool_map_and_wc_plurality_and_kill_game_none_stdout(monkeypatch):
    assert "review_notification" in notifications.BLOCKING_TOOL_MAP["ENDTURN_BLOCKING_GOVERNOR_IDLE"]
    assert "review_notification" in notifications.BLOCKING_TOOL_MAP["ENDTURN_BLOCKING_CONSIDER_GOVERNMENT_CHANGE"]

    parsed = congress.parse_world_congress_response(
        [
            "WC_REVIEW|8|A x4 target=LOC_DISTRICT_CAMPUS_NAME|A=11, B=0|A|LOC_DISTRICT_CITY_CENTER_NAME|+100%"
        ]
    )
    assert any("tallied per target" in line for line in parsed.review_lines)

    # is_game_running should survive None stdout and transient errors on win32
    monkeypatch.setattr(game_launcher.sys, "platform", "win32")
    monkeypatch.setattr(game_launcher, "_PROCESS_NAMES", ("CivilizationVI_DX12.exe",))
    monkeypatch.setattr(game_launcher.time, "sleep", lambda _: None)
    calls = [
        Mock(returncode=1, stdout=None),
        Mock(returncode=0, stdout="CivilizationVI_DX12.exe 28296 Console"),
    ]
    monkeypatch.setattr(game_launcher.subprocess, "run", lambda *a, **kw: calls.pop(0))
    assert game_launcher.is_game_running() is True


def test_dismiss_popup_includes_dlc_mode_popups(monkeypatch):
    monkeypatch.setattr(game_launcher, "dismiss_crash_dialogs", AsyncMock(return_value=[]))
    conn = Mock()
    seen_lua = []

    async def fake_write(code):
        seen_lua.append(code)
        if "DISMISSED|HeroesPopup" in code:
            return ["DISMISSED|HeroesPopup"]
        return []

    conn.execute_write = AsyncMock(side_effect=fake_write)
    conn.lua_states = {}
    out = asyncio.run(game_lifecycle.dismiss_popup(conn))
    assert "HeroesPopup" in out
    assert any(
        "HeroesPopup" in s and "SecretSocietyPopup" in s and "TreatWithTribePopup" in s
        for s in seen_lua
    )
